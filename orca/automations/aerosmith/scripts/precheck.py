#!/usr/bin/env python3
"""Finds work without running a model: new tasks on the owner's tickets, labels to give, bundles to route or
start, and PRs that landed or closed. Writes <state>/state.json and <state>/pending.json.

    precheck.py [--home DIR] [--agent ID]   detect changes and write pending.json when there is work
    precheck.py [--home DIR] --baseline     record every ticket there now, with its issues, as never to be worked

Detection reads the whole list of the owner's tickets every run, with each ticket's last_edited_time column.
Only a ticket that is new, or whose edit time differs from the one recorded, has its body read; an edit time
that equals the one recorded right after aerosmith's own append is skipped. A body is judged changed by its
fingerprint (the body without aerosmith's own sections, and the URL properties), so a status or assignee edit
starts nothing. Each issue URL of the configured repository in the body or the URL properties that is not a
task yet becomes an unlabeled task (its id is OWNER/REPO#N); a new ticket also gets one task for its body.

With jev.enabled, a new ticket's body task goes to Jev for a label; a label whose action is skip records the
task as skipped. When Jev fails or times out, that task and the rest of the run's stay unlabeled for the agent.

A queued bundle with a free slot wakes an agent only when the memory of this machine has room for one more worker
(machine_gate.py, which writes in a folder of its own under /tmp). When only the turn of another worker is in the way,
it wakes one too, and `state.py next` waits for that turn.

Exit codes: 0 wrote pending.json (or recorded the baseline); 1 nothing to do or busy; 2 usage;
10 config, 11 account, 12 schema, 13 adapter, connector, or gh, 14 no baseline yet, 15 Jev enabled with no
API key, 16 the data source has no last_edited_time property. A stop (10 and up) is printed as
`stopped (<code> <kind>): <message>` and written to <state>/stop.json.
"""
import copy
import datetime
import os
import sys
import time

import adapter_runner
import aerosmith
import github
import jev
import machine_gate
import notion_tickets
import routing
import state_files
import state_writer
import work_ledger
import worker_runs
from notion_codex import normalize_id  # aerosmith puts orca/lib on sys.path

BUSY_PROCESSING_SECONDS = 60 * 60
BUSY_PENDING_SECONDS = 15 * 60

STOP_CODES = {"config": 10, "account": 11, "schema": 12, "baseline": 14, "jev_key": 15, "edited_column": 16}
ADAPTER_CODE = 13
REQUIRED_TYPES = (("title_property", "title"), ("status_property", "status"), ("assignee_property", "person"))
PR_CLOSED_REASON = "the PR was closed without merging"


class Stop(Exception):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind
        self.code = STOP_CODES.get(kind, ADAPTER_CODE)
        self.message = message


def adapter(home, cfg, op, payload=None):
    try:
        return adapter_runner.run_adapter(home, cfg, op, payload)
    except adapter_runner.AdapterError as e:
        raise Stop("account" if e.kind == "account" else "adapter", f"{op}: {e.message}") from None


def gh(args):
    try:
        return github.gh_json(args)
    except github.GhError as e:
        raise Stop("github", str(e)) from None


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
    every task is recorded as baseline. Pure: changes only `ledger`."""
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
    """Reads the bodies of the tickets that need it and absorbs them; returns ({ticket id: body}, new task ids)."""
    ids = [t.id for t in tickets if needs_body(ledger, t)]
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
            was_assigned = cfg.assignee_user_id.replace("-", "") in {a.replace("-", "") for a in before["assignees"]}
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


def check_issues(cfg, ledger):
    """Closes the unworked issue tasks whose issue is closed, and gathers the candidate goal PRs of those that
    have no goal yet."""
    for tid, task in sorted(ledger["tasks"].items()):
        if task["kind"] != work_ledger.ISSUE or task["state"] not in (work_ledger.UNLABELED, work_ledger.OPEN):
            continue
        needs_goal = not task.get("goal")
        fields = "state,body,comments,closedByPullRequestsReferences" if needs_goal else "state"
        view = gh(["issue", "view", task["ref"], "--json", fields])
        if view.get("state") != "OPEN":
            task.update(state=work_ledger.CLOSED, reason="the issue is closed")
        elif needs_goal:
            try:
                task["candidates"] = github.issue_candidates(ledger, cfg.repository, int(tid.rsplit("#", 1)[1]),
                                                             view)
            except github.GhError as e:
                raise Stop("github", str(e)) from None


def refresh_targets(cfg, ledger):
    """Reads again the goal PR of every goal with open tasks or a queued join_target bundle, so route sees it as it
    is now. A queued join_target bundle whose goal PR merged meanwhile opens a new PR on the branch it landed on
    instead; one whose goal PR closed stops, and its tasks open again for the owner to name another goal."""
    queued = work_ledger.bundles(ledger, (work_ledger.QUEUED,))
    numbers = sorted(({work_ledger.goal_pr(t["goal"]["key"]) for t in ledger["tasks"].values()
                       if t["state"] == work_ledger.OPEN and t.get("goal")}
                      | {work_ledger.goal_pr(b["goal"]) for _, b in queued if b["mode"] == work_ledger.JOIN_TARGET})
                     - {None})
    if not numbers:
        return
    try:
        me = github.gh_user()
        for n in numbers:
            told = ledger["targets"].get(str(n), {}).get("told_closed")
            ledger["targets"][str(n)] = dict(github.read_target(cfg.repository, n, me), told_closed=told)
    except github.GhError as e:
        raise Stop("github", str(e)) from None
    for _, b in queued:
        target = ledger["targets"].get(str(work_ledger.goal_pr(b["goal"])), {})
        if b["mode"] != work_ledger.JOIN_TARGET or target.get("state") not in ("merged", "closed"):
            continue
        if target["state"] == "merged":
            b.update(mode=work_ledger.NEW_PR, pr=None, base=target.get("landing"))
            continue
        work_ledger.uncount_unstarted(ledger, b)
        for tid in b["tasks"]:
            if ledger["tasks"][tid]["state"] == work_ledger.BUNDLED:
                ledger["tasks"][tid].update(state=work_ledger.OPEN, bundle=None)
        b.update(state=work_ledger.BUNDLE_STOPPED, reason="the goal PR closed without merging before work started")


def bundle_event(ledger, kind, bid, b, **extra):
    lead = work_ledger.lead_ticket(b)
    return dict({"id": f"{kind}:{bid}", "kind": kind, "bundle": bid, "ticket": lead, "tickets": list(b["tickets"]),
                 "pr": (b.get("pr") or {}).get("url"), "item": ledger["tickets"][lead].get("item"),
                 "tasks": list(b["tasks"])}, **extra)


def check_prs(cfg, ledger):
    """Records the state of each open bundle's PR, and moves a bundle whose PR is open and whose worker is done
    forward when the PR merged or closed; returns the events the owner is told of: a PR closed without merging,
    and, once per PR, a PR a bundle's PR had to merge before that merged first."""
    events = []
    for bid, b in work_ledger.bundles(ledger, (work_ledger.PR_OPEN, work_ledger.RUNNING)):
        if not (b.get("pr") or {}).get("url"):
            continue
        state = github.pr_state(gh(["pr", "view", b["pr"]["url"], "--json", "state,isDraft,reviewDecision"]))
        b["pr"]["state"] = state
        if b["state"] == work_ledger.PR_OPEN and state in ("merged", "closed"):
            b["state"] = work_ledger.PR_MERGED if state == "merged" else work_ledger.PR_CLOSED
            for tid in b["tasks"]:
                task = ledger["tasks"][tid]
                if task["state"] == work_ledger.IN_PR:
                    task.update(state=work_ledger.MERGED) if state == "merged" else task.update(
                        state=work_ledger.STOPPED, reason=PR_CLOSED_REASON)
            if state == "closed":
                events.append(bundle_event(ledger, "pr_closed", bid, b))
        if state == "merged":
            continue
        for n in [n for n in b["before"] if n not in b.get("order_told", [])]:
            url = github.pr_url(cfg.repository, n)
            if github.pr_state(gh(["pr", "view", url, "--json", "state,isDraft,reviewDecision"])) == "merged":
                b["order_told"] = b.get("order_told", []) + [n]
                event = bundle_event(ledger, "order_broken", bid, b, before=url)
                events.append(dict(event, id=f"order_broken:{bid}:{n}"))
    return events


def closed_targets(ledger):
    """Once per goal PR, the goals whose PR closed without merging while tasks of theirs wait to be bundled."""
    events = []
    for n, target in sorted(ledger["targets"].items()):
        goal = work_ledger.pr_goal(n)
        tasks = sorted(t for t, task in ledger["tasks"].items()
                       if task["state"] == work_ledger.OPEN and (task.get("goal") or {}).get("key") == goal)
        if target["state"] != "closed" or target.get("told_closed") or not tasks:
            continue
        target["told_closed"] = True
        tickets = sorted({ledger["tasks"][t]["ticket"] for t in tasks})
        events.append({"id": f"target_closed:{goal}", "kind": "target_closed", "goal": goal, "pr": target["url"],
                       "ticket": tickets[0], "tickets": tickets, "item": ledger["tickets"][tickets[0]].get("item"),
                       "tasks": tasks})
    return events


def worker_record(bid, b):
    """The bundle as worker_runs reads a record. Its run names one start among all bundles, whose own runs count 1, 2, ..."""
    return dict(b, run=f"{bid}/{b['run']}")


def check_workers(ledger, now):
    """Asks Orca about the workers, and gives up the run of each running bundle whose worker is gone, or that got none in
    worker_runs.START_LIMIT. A worker Orca says nothing clear about counts as alive, because a second one would do the same
    work. Returns (an event for each bundle with tasks that stopped at the limit of tries, a line for each run)."""
    now, events, given_up = datetime.datetime.fromisoformat(now), [], []
    running = work_ledger.bundles(ledger, (work_ledger.RUNNING,))
    answers = worker_runs.ask_orca([worker_record(bid, b) for bid, b in running], now)
    for bid, b in running:
        record, why = worker_runs.check(worker_record(bid, b), answers, now, no_answer_limit=None)
        b.update(record, run=b["run"])
        if why is None:
            continue
        run, dispatch = b["run"], b["dispatch"]
        given_up.append(f"given up: run {run} of {bid}: {why}")
        stopped = work_ledger.give_up_run(ledger, bid, why)
        if stopped:
            tickets = sorted({ledger["tasks"][t]["ticket"] for t in stopped})
            events.append(bundle_event(ledger, "worker_lost", bid, b, id=f"worker_lost:{bid}:{run}", tasks=stopped,
                                       ticket=tickets[0], tickets=tickets,
                                       item=ledger["tickets"][tickets[0]].get("item"), dispatch=dispatch, why=why))
    return events, given_up


def age(path):
    try:
        return time.time() - os.path.getmtime(path)
    except FileNotFoundError:
        return None


def busy(state):
    """True while a run holds processing.json or is about to claim pending.json. The agent of an older processing.json is
    dead, and `untold` tells its changes and events again."""
    processing = age(state.processing)
    if processing is not None:
        return processing < BUSY_PROCESSING_SECONDS
    pending = age(state.pending)
    return pending is not None and pending < BUSY_PENDING_SECONDS


def overtaken(state, saved):
    """Whether an agent or another precheck went on from the ledger `saved` while this run read Notion and GitHub. What
    this run found is then about an old ledger. It is dropped as a whole, and a later run finds it again."""
    if not busy(state) and work_ledger.read_ledger(state) == saved:
        return False
    print("busy: the state changed while this run read; a later run reads again")
    return True


def label_body_tasks(home, cfg, key, ledger, added, bodies):
    """Asks Jev for the label of each new body task; from Jev's first error or timeout on, leaves the rest
    unlabeled, so one outage costs one timeout per run."""
    if not cfg.jev.enabled:
        return
    for tid in [t for t in added if ledger["tasks"][t]["kind"] == work_ledger.BODY]:
        task = ledger["tasks"][tid]
        try:
            name = jev.classify(cfg, key, task["title"], bodies.get(task["ticket"], ""))
        except jev.JevError as e:
            print(f"jev: {e}; the agent labels the body tasks left")
            return
        lab = cfg.label(name)
        task.update(label=lab.name, action=lab.action,
                    state=work_ledger.SKIPPED if lab.action == aerosmith.SKIP else work_ledger.OPEN)
        print(f"labeled: {tid} {lab.name}")


def needs(task):
    """What the agent still owes a task before it can be bundled: a label, a goal, or both."""
    out = ["label"] if task["state"] == work_ledger.UNLABELED else []
    if (task["kind"] == work_ledger.ISSUE and task["state"] in (work_ledger.UNLABELED, work_ledger.OPEN)
            and not task.get("goal") and not task.get("goal_question")):
        out.append("target")
    return out


def triage_view(ledger):
    """[{ticket, tasks}] of the tickets that have tasks needing a label or a goal. An issue task carries the
    candidate goal PRs the precheck found, and the worker's reason when it sent the task back."""
    out = {}
    for tid, task in sorted(ledger["tasks"].items()):
        owed = needs(task)
        if owed and ledger["tickets"][task["ticket"]].get("active"):
            entry = {"id": tid, "kind": task["kind"], "ref": task["ref"], "title": task["title"], "needs": owed}
            if task["kind"] == work_ledger.ISSUE:
                entry.update(candidates=task.get("candidates") or [], retarget=task.get("retarget"))
            out.setdefault(task["ticket"], []).append(entry)
    return [{"ticket": dict(ledger["tickets"][t], id=t), "tasks": tasks} for t, tasks in sorted(out.items())]


def idle_view(ledger):
    """[{ticket, item, tasks}] of the tasks that stopped because no worker touched them, until the owner was asked."""
    out = {}
    for tid, task in sorted(ledger["tasks"].items()):
        if work_ledger.stopped_idle(task) and not task["idle_told"]:
            out.setdefault(task["ticket"], []).append(tid)
    return [{"ticket": t, "item": ledger["tickets"][t].get("item"), "tasks": tasks} for t, tasks in sorted(out.items())]


def untold(state, key, fresh):
    """The changed or events entries for the next agent, oldest first: those in processing.json that a dead agent did not
    acknowledge, those of the pending.json this run replaces that no run claimed, and this run's new ones. A ticket that
    changed again has an entry for each change, because a new one does not hold the reason of the one before. A precheck
    that died after it wrote pending.json left the dead agent's entries in both files, and they are told once."""
    dead = [e for e in (state_files.read_json(state.processing) or {}).get(key, []) if not e.get("told")]
    unclaimed = (state_files.read_json(state.pending) or {}).get(key, [])
    return [e for e in dead if e not in unclaimed] + unclaimed + fresh


def baseline(home, cfg, state, saved, wanted, now):
    ledger = copy.deepcopy(saved) or work_ledger.empty_ledger()
    new = [t for t in wanted if t.id not in ledger["tickets"]]
    read_changed(home, cfg, ledger, new, work_ledger.BASELINE, now)
    with state_writer.locked(state) as writer:
        if overtaken(state, saved):
            return 1
        writer.write_ledger(ledger)
    print(f"baseline: recorded {len(new)} tickets; only tickets and issues that appear from now on are worked")
    return 0


def run(home, cfg, state, take_baseline=False, agent=None):
    """Returns 0 or 1, or raises Stop."""
    worker_launch = {}
    if not take_baseline:
        try:
            worker_launch = aerosmith.resolve_worker_launch(cfg, home, agent=agent)
        except aerosmith.ConfigError as e:
            raise Stop("config", str(e)) from None
    key = None
    if cfg.jev.enabled and not take_baseline:
        try:
            key = jev.read_key(cfg.jev.api_key_file)
        except jev.MissingKey as e:
            raise Stop("jev_key", str(e)) from None
    check_account(cfg, adapter(home, cfg, "accounts").get("accounts", []))
    edited = check_schema(cfg, adapter(home, cfg, "schema").get("properties", {}))
    with state_writer.locked(state):
        saved = work_ledger.read_ledger(state)
        if saved is None and not take_baseline:
            raise Stop("baseline", "no baseline yet; run `precheck.py --home <bot home> --baseline` first, so the "
                                   "tickets already assigned are not all picked at once")
        is_busy = busy(state)
    if is_busy:
        print("busy: a run is in progress or about to start")
        return 1
    now = state_files.now_iso()
    queried = [notion_tickets.Ticket.from_dict(t)
               for t in adapter(home, cfg, "query", {"edited_property": edited}).get("tickets", [])]
    wanted = [t for t in queried if notion_tickets.is_wanted(cfg, t)]
    if take_baseline:
        return baseline(home, cfg, state, saved, wanted, now)
    ledger = copy.deepcopy(saved)
    bodies, added = read_changed(home, cfg, ledger, wanted, "new", now)
    wanted_ids = {t.id for t in wanted}
    for tid, record in ledger["tickets"].items():
        record["active"] = tid in wanted_ids
    seen = {t.id for t in queried}
    gone = sorted({t for _, b in work_ledger.bundles(ledger, work_ledger.OPEN_BUNDLE_STATES) for t in b["tickets"]}
                  - seen)
    fetched = adapter(home, cfg, "get", {"ids": gone}).get("tickets", []) if gone else []
    changed = changed_tickets(cfg, ledger, queried, fetched)
    lost, given_up = check_workers(ledger, now)  # before the reads of GitHub, which settle the tasks and PRs it leaves
    check_issues(cfg, ledger)
    refresh_targets(cfg, ledger)
    events = lost + check_prs(cfg, ledger) + closed_targets(ledger)
    label_body_tasks(home, cfg, key, ledger, added, bodies)

    triage, idle = triage_view(ledger), idle_view(ledger)
    route = [p["goal"] for p in routing.route_plans(cfg, ledger) if p["to"] not in routing.QUIET_ROUTES]
    running = len(work_ledger.bundles(ledger, (work_ledger.RUNNING,)))
    queued = len(work_ledger.bundles(ledger, (work_ledger.QUEUED,)))
    startable = min(queued, max(0, cfg.max_parallel_workers - running))
    if startable:
        gate = machine_gate.ask_for_worker(machine_gate.RESERVE, cfg.state_dir, idle=not running)
        if not (gate.start or gate.soon):  # state.py next waits until it is its turn
            print(f"{queued} queued bundles stay in the queue: {gate}")
            startable = 0
    labels = [{"name": lab.name, "description": lab.description, "action": lab.action} for lab in cfg.labels]
    with state_writer.locked(state) as writer:
        if overtaken(state, saved):
            return 1
        changed = untold(state, "changed", changed)
        events = untold(state, "events", events)
        wakes = bool(triage or route or changed or events or idle or startable)
        writer.write_ledger(ledger)
        writer.write_pending({
            "generated_at": now, "triage": triage, "route": route, "changed": changed, "events": events,
            "idle": idle, "labels": labels,
            "workers": {"running": running, "queued": queued, "max": cfg.max_parallel_workers, "startable": startable},
            **worker_launch} if wakes else None)
        writer.write_processing(None)  # after pending.json, which has its changes and events now
    for line in given_up:
        print(line)
    if not wakes:
        print("nothing to do")
        return 1
    print(f"pending: {sum(len(t['tasks']) for t in triage)} tasks to triage, {len(route)} goals to route, "
          f"{len(changed)} changed, {len(events)} events, {len(idle)} tickets with idle tasks, "
          f"{startable} bundles to start -> {state.pending}")
    return 0


def record_stop(state, stop):
    """The since names the stop, so it is exact enough that no two stops share it. A stop for the same reason as the one
    there is that stop, and keeps its since."""
    with state_writer.locked(state) as writer:
        previous = state_files.read_json(state.stop) or {}
        same = previous.get("code") == stop.code and previous.get("message") == stop.message
        writer.write_stop({"code": stop.code, "kind": stop.kind, "message": stop.message,
                           "since": previous["since"] if same else state_files.now_iso("microseconds"),
                           "reported": bool(previous.get("reported")) if same else False})


def stopped_since(state):
    try:
        return (state_files.read_json(state.stop) or {}).get("since")
    except ValueError:  # no JSON, which a good run clears too
        return None


def main(argv):
    try:
        return run_and_record(argv)
    except state_writer.LockBusy as e:
        print(f"busy: {e}")
        return 1


def run_and_record(argv):
    """The exit code of the run. Its Stop is in stop.json, which goes away with the next run that has none, unless
    another precheck stopped for another reason after that run started. When the stop there at the start came back
    meanwhile, it goes away too, and is told again when a later run stops for it."""
    home, rest = aerosmith.home_arg(argv)
    agent, rest = aerosmith.agent_arg(rest)
    take_baseline = rest == ["--baseline"]
    if rest and not take_baseline:
        return aerosmith.usage_exit("usage: precheck.py [--home DIR] [--baseline] [--agent ID]")
    state = state_files.State(os.path.join(home, aerosmith.DEFAULT_STATE_DIR))
    try:
        try:
            cfg = aerosmith.load_config(home)
        except aerosmith.ConfigError as e:
            raise Stop("config", str(e)) from None
        state = state_files.State(cfg.state_dir)
        over = stopped_since(state)
        code = run(home, cfg, state, take_baseline, agent=agent)
    except Stop as e:
        line = f"stopped ({e.code} {e.kind}): {e.message}"
        print(line)
        print(line, file=sys.stderr)
        record_stop(state, e)
        return e.code
    try:
        with state_writer.locked(state) as writer:
            if stopped_since(state) == over:
                writer.write_stop(None)
    except state_writer.LockBusy as e:  # pending.json is saved, and must wake the agent
        print(f"stop.json stays as it is: {e}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
