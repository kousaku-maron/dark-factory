"""Reads the tickets from Notion into the ledger it is given: those of the configured assignee, or, without one, of
everybody. Writes no file.

Detection reads the whole list of these tickets every run, with each ticket's last_edited_time column.
Only a ticket that is new, or whose edit time differs from the one recorded, has its body read; an edit time
that equals the one recorded right after aerosmith's own append is skipped. A body is judged changed by its
fingerprint (the body without aerosmith's own sections, and the URL properties), so a status or assignee edit
starts nothing. Each issue URL of the configured repository in the body or the URL properties that is not a
task yet becomes an unlabeled task (its id is OWNER/REPO#N); a new ticket also gets one task for its body.

With jev.enabled, a new ticket's body task goes to Jev for a label; a label whose action is skip records the
task as skipped. When Jev fails or times out, that task and the rest of the run's stay unlabeled for the agent.
"""
import adapter_runner
import aerosmith  # noqa: F401  (puts orca/lib on sys.path)
import github
import notion_tickets
import state_files
import work_ledger
from notion_codex import normalize_id
from stops import Stop

REQUIRED_TYPES = (("title_property", "title"), ("status_property", "status"), ("assignee_property", "person"))


def adapter(home, cfg, op, payload=None):
    try:
        return adapter_runner.run_adapter(home, cfg, op, payload)
    except adapter_runner.AdapterError as e:
        raise Stop("account" if e.kind == "account" else "adapter", f"{op}: {e.message}") from None


def check_account(cfg, accounts):
    where = f"CODEX_HOME={cfg.codex_home}" if cfg.codex_home else "Codex's default CODEX_HOME"
    if not accounts:
        raise Stop("account", f"Codex has no Notion link; log in to Codex with {where} and connect Notion")
    named = [a for a in accounts if str(a.get("name", "")).lower() == cfg.link_name.lower()]
    if not named:
        found = ", ".join(str(a.get("name")) for a in accounts)
        raise Stop("account", f"no Notion link named {cfg.link_name!r} in {where} (found: {found})")
    workspace = named[0].get("workspace")
    if cfg.workspace_name and workspace != cfg.workspace_name:
        raise Stop("account", f"Notion link {cfg.link_name!r} is in workspace {workspace!r}, "
                              f"not {cfg.workspace_name!r}")


def check_schema(cfg, properties):
    """The name of the data source's last_edited_time property, or raises Stop."""
    problems = []
    for key, want in REQUIRED_TYPES:
        name = getattr(cfg, key)
        if not name:
            continue  # the assignee, which is optional
        got = properties.get(name)
        if got is None:
            problems.append(f"notion.{key} {name!r} is not a property of the data source "
                            f"(has: {', '.join(sorted(properties))})")
        elif got != want:
            problems.append(f"notion.{key} {name!r} is a {got} property, not {want}")
    for name in notion_tickets.filter_properties(cfg):
        if name not in properties:
            problems.append(f"notion.include/exclude {name!r} is not a property of the data source")
    for name in cfg.url_properties:
        if name not in properties:
            problems.append(f"notion.url_properties {name!r} is not a property of the data source")
    if problems:
        raise Stop("schema", "; ".join(problems))
    edited = next((name for name, kind in sorted(properties.items()) if kind == "last_edited_time"), None)
    if not edited:
        raise Stop("edited_column", "the data source has no last_edited_time property; add a \"Last edited time\" "
                                    "property to it (it may stay hidden in every view), and the bot starts on its own")
    return edited


def check_connection(home, cfg):
    """The name of the data source's last_edited_time property, or raises Stop."""
    check_account(cfg, adapter(home, cfg, "accounts").get("accounts", []))
    return check_schema(cfg, adapter(home, cfg, "schema").get("properties", {}))


def read_tickets(home, cfg, edited):
    """(every ticket the query gives, those of them that is_wanted keeps). edited names the last_edited_time property."""
    queried = [notion_tickets.Ticket.from_dict(t)
               for t in adapter(home, cfg, "query", {"edited_property": edited}).get("tickets", [])]
    return queried, [t for t in queried if notion_tickets.is_wanted(cfg, t)]


def is_assigned(cfg, ticket):
    return cfg.assignee_user_id.replace("-", "") in {a.replace("-", "") for a in ticket.assignees}


def needs_body(ledger, ticket):
    """Whether the ticket is new, or was edited since the time recorded and not only by aerosmith's own append."""
    record = ledger["tickets"].get(ticket.id)
    if record is None:
        return True
    if ticket.edited_at and ticket.edited_at == record.get("edited_at"):
        return False
    own = [w.get("at") for w in record.get("own_writes", [])]
    return not (ticket.edited_at and own and ticket.edited_at == own[-1])


def absorb(cfg, ledger, ticket, body, origin, now):
    """Records the ticket as read now; returns the ids of the tasks it gained. A ticket seen for the first time
    gets a body task and a task per issue; one seen before gains a task per issue not yet a task anywhere.
    Issues are read from the whole body, so a person's line below aerosmith's own section still counts; the
    fingerprint, which leaves those sections out, records the body as a person last left it. At the baseline,
    every task it adds is recorded as baseline. Pure: changes only `ledger`."""
    record = ledger["tickets"].get(ticket.id)
    headings = [w["heading"] for w in (record or {}).get("own_writes", [])]
    fp = notion_tickets.fingerprint(body, headings, ticket.urls)
    view = {"url": ticket.url, "title": ticket.title, "status": ticket.status, "assignees": list(ticket.assignees),
            "edited_at": ticket.edited_at}
    if record is not None:
        record.update(edited_at=ticket.edited_at)
    refs = github.issue_keys([body] + list(ticket.urls), cfg.repository)
    added = []
    state = work_ledger.BASELINE if origin == work_ledger.BASELINE else work_ledger.UNLABELED
    if record is None:
        record = ledger["tickets"][ticket.id] = dict(view, origin=origin, own_writes=[], item=None)
        work_ledger.add_task(ledger, work_ledger.body_task_id(ticket.id), ticket.id, work_ledger.BODY, ticket.url,
                             ticket.title, state, now)
        added.append(work_ledger.body_task_id(ticket.id))
    for key, url in sorted(refs.items()):
        if key not in ledger["tasks"]:
            work_ledger.add_task(ledger, key, ticket.id, work_ledger.ISSUE, url, key, state, now)
            added.append(key)
    record.update(fingerprint=fp, refs=sorted(refs))
    return added


def read_changed(home, cfg, ledger, tickets, origin, now):
    """Reads the bodies of the tickets that need it and absorbs them; returns ({ticket id: body}, new task ids). The
    baseline reads every body: needs_body skips an issue added before aerosmith's own append, and the ticket's next edit
    would start it."""
    ids = [t.id for t in tickets if origin == work_ledger.BASELINE or needs_body(ledger, t)]
    bodies = adapter(home, cfg, "bodies", {"ids": ids}).get("bodies", {}) if ids else {}
    added = []
    for t in tickets:
        if t.id in ids:
            added += absorb(cfg, ledger, t, bodies.get(t.id, ""), origin, now)
        elif t.id in ledger["tickets"]:
            ledger["tickets"][t.id]["edited_at"] = t.edited_at
    return bodies, added


def changed_tickets(cfg, ledger, now_seen, fetched):
    """Status, assignee, or membership changes of tickets with an open bundle, as `changed` entries; updates the
    ticket records so each change is told once. Pure but for `ledger`."""
    current = {t.id: (t, True) for t in now_seen}
    for entry in fetched:
        tid = normalize_id(entry["id"]) or entry["id"]
        current[tid] = None if entry.get("missing") else (notion_tickets.Ticket.from_dict(entry),
                                                          entry.get("in_data_source", True))
    out = []
    for tid in sorted({t for _, b in work_ledger.bundles(ledger, work_ledger.OPEN_BUNDLE_STATES)
                       for t in b["tickets"]}):
        record = ledger["tickets"][tid]
        before = {"status": record.get("status", ""), "assignees": sorted(record.get("assignees", []))}
        now = current.get(tid)
        reasons, ticket = [], None
        if now is None or not now[1]:
            if not record.get("gone"):
                reasons.append("missing" if now is None else "left the data source")
            record["gone"] = True
            ticket = now[0] if now else None
        else:
            ticket = now[0]
            record["gone"] = False
            if cfg.assignee_user_id:
                assignee = cfg.assignee_user_id.replace("-", "")
                was_assigned = assignee in {a.replace("-", "") for a in before["assignees"]}
                if was_assigned and not is_assigned(cfg, ticket):
                    reasons.append("assignee removed")
                elif list(ticket.assignees) != before["assignees"]:
                    reasons.append("assignees changed")
            if ticket.status != before["status"]:
                reasons.append(f"status is now {ticket.status}" if ticket.status in cfg.exclude_statuses
                               else "status changed")
            record.update(status=ticket.status, assignees=list(ticket.assignees), title=ticket.title)
        if reasons:
            out.append({"id": tid, "ticket": ticket.to_dict() if ticket else None, "before": before,
                        "bundles": [bid for bid, _ in work_ledger.bundles(ledger, work_ledger.OPEN_BUNDLE_STATES, tid)],
                        "reason": ", ".join(reasons)})
    return out


def record_baseline(home, cfg, ledger, edited, now):
    """Records what the wanted tickets hold now and the ledger lacks, a ticket or an issue, as baseline; returns how many
    tickets it added."""
    _, wanted = read_tickets(home, cfg, edited)
    known = len(ledger["tickets"])
    read_changed(home, cfg, ledger, wanted, work_ledger.BASELINE, now)
    return len(ledger["tickets"]) - known


def take_in(home, cfg, ledger, edited, now):
    """Takes a fresh read of Notion into the ledger; returns ({ticket id: body}, new task ids, `changed` entries)."""
    queried, wanted = read_tickets(home, cfg, edited)
    bodies, added = read_changed(home, cfg, ledger, wanted, "new", now)
    wanted_ids = {t.id for t in wanted}
    for tid, record in ledger["tickets"].items():
        record["active"] = tid in wanted_ids
    seen = {t.id for t in queried}
    gone = sorted({t for _, b in work_ledger.bundles(ledger, work_ledger.OPEN_BUNDLE_STATES) for t in b["tickets"]}
                  - seen)
    fetched = adapter(home, cfg, "get", {"ids": gone}).get("tickets", []) if gone else []
    return bodies, added, changed_tickets(cfg, ledger, queried, fetched)


def read_jev_key(cfg):
    """Jev's API key, or None when Jev is not enabled. Raises Stop when there is no key."""
    if not cfg.jev.enabled:
        return None
    import jev  # slow to load, and only a bot with jev.enabled uses it
    try:
        return jev.read_key(cfg.jev.api_key_file)
    except jev.MissingKey as e:
        raise Stop("jev_key", str(e)) from None


def label_body_tasks(home, cfg, key, ledger, added, bodies):
    """Asks Jev for the label of each new body task; from Jev's first error or timeout on, leaves the rest
    unlabeled, so one outage costs one timeout per run."""
    if not cfg.jev.enabled:
        return
    import jev
    for tid in [t for t in added if ledger["tasks"][t]["kind"] == work_ledger.BODY]:
        task = ledger["tasks"][tid]
        try:
            name = jev.classify(cfg, key, task["title"], bodies.get(task["ticket"], ""))
        except jev.JevError as e:
            print(f"jev: {e}; the agent labels the body tasks left")
            return
        lab = cfg.label(name)
        work_ledger.give_label(task, tid, lab, state_files.now_iso())
        print(f"labeled: {tid} {lab.name}")
