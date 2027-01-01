"""Reads the tickets of a precheck run through the tracker adapter, after checking its account and its schema. Writes
nothing. Python standard library only.
"""
import dataclasses
import re

import harvest
import model
import reading

LIST_SECONDS = 120  # for reading the scope view; the rest of the Automation's 300 s is GitHub and the run
UNREAD_SCOPE_KINDS = ("ticket_missing", "merged_without_ticket")  # an unread ticket could make these false


def check_account(cfg, accounts):
    where = f"CODEX_HOME={cfg.codex_home}" if cfg.codex_home else "the tracker adapter"
    if not accounts:
        raise reading.Stop("account", f"no tracker account in {where}; connect Notion to Codex")
    if not cfg.link_name:
        return
    named = [a for a in accounts if str(a.get("name", "")).lower() == cfg.link_name.lower()]
    if not named:
        found = ", ".join(str(a.get("name")) for a in accounts)
        raise reading.Stop("account", f"no account named {cfg.link_name!r} in {where} (found: {found})")
    workspace = named[0].get("workspace")
    if cfg.workspace_name and workspace != cfg.workspace_name:
        raise reading.Stop("account",
                           f"account {cfg.link_name!r} is in workspace {workspace!r}, not {cfg.workspace_name!r}")


NO_EDITED_PROPERTY = ("the data source has no last edited time property; add one (type: Last edited time, it can "
                      "stay hidden in the view). harvest reads a ticket's body only when that time changes, and does "
                      "nothing until the property is there")


def check_schema(cfg, schema):
    """Raises Stop("schema") unless every configured property and status exists and the data source has a
    last_edited_time property; returns the URL regex."""
    props = schema.get("properties") or {}
    if "last_edited_time" not in props.values():
        raise reading.Stop("schema", NO_EDITED_PROPERTY)
    problems = []
    wanted = [("title_property", cfg.title_property, "title"), ("status_property", cfg.status_property, "status")]
    wanted += [("url_properties", name, "url") for name in cfg.url_properties]
    for key, name, want in wanted:
        got = props.get(name)
        if got is None:
            problems.append(f"tracker.{key} {name!r} is not a property (has: {', '.join(sorted(props))})")
        elif got != want:
            problems.append(f"tracker.{key} {name!r} is a {got} property, not {want}")
    options = schema.get("status_options") or []
    if options:
        named = [("status_map", s) for rule in cfg.status_map.values() for s in rule.allowed]
        named += [("untracked_statuses", s) for s in cfg.untracked_statuses]
        named += [(f"ignored_setters.{i.label}.statuses", s) for i in cfg.ignored_setters for s in i.statuses]
        problems += [f"{where}: {s!r} is not a status of the data source" for where, s in named if s not in options]
    if problems:
        raise reading.Stop("schema", "; ".join(problems))
    try:
        return re.compile(schema.get("url_pattern") or r"(?!)")
    except re.error as e:
        raise reading.Stop("adapter", f"schema: url_pattern is not a regex: {e}") from None


def ticket_from(entry, listed):
    return model.Ticket(id=harvest.normalize_ticket_id(entry["id"]), url=entry.get("url", ""),
                        title=entry.get("title", ""), status=entry.get("status", ""),
                        urls=tuple(entry.get("urls") or ()), updated_at=entry.get("updated_at", ""), listed=listed,
                        in_data_source=entry.get("in_data_source", True), missing=bool(entry.get("missing")))


def body_fresh(cached, ticket):
    """A cached body is current while the ticket's updated_at, its last edit to the millisecond, is unchanged."""
    return bool(cached) and cached.get("updated_at") == ticket.updated_at


def list_tickets(reader, cfg, observed, reread):
    """({id: Ticket} of the tickets read from the scope view, with the GitHub URLs of their bodies when they are
    cached and current (not for the ids in `reread`, whose cached body is not trusted), whether the whole view was
    read within LIST_SECONDS)."""
    bodies = observed.get("bodies") or {}
    tickets = {}
    listed = reader.adapter("list", {"view_url": cfg.view_url, "seconds": LIST_SECONDS})
    complete = listed.get("complete", True)
    if not complete:
        reader.note(f"the scope view was read for {LIST_SECONDS} s: {len(listed.get('tickets') or [])} tickets "
                    f"read, the rest were not; {' and '.join(UNREAD_SCOPE_KINDS)} are not reported this run")
    for entry in listed.get("tickets") or []:
        t = ticket_from(entry, listed=True)
        cached = bodies.get(t.id)
        if t.id not in reread and body_fresh(cached, t):
            t = dataclasses.replace(t, urls=tuple(dict.fromkeys(t.urls + tuple(cached["urls"]))))
        tickets[t.id] = t
    return tickets, complete


def get_tickets(reader, tickets, ids):
    ids = sorted({harvest.normalize_ticket_id(i) for i in ids if i} - set(tickets))
    if ids:
        for entry in reader.adapter("get", {"ids": ids}).get("tickets") or []:
            t = ticket_from(entry, listed=False)
            tickets[t.id] = t


def read_status_again(reader, tickets, ids):
    """Gives each of these tickets the status it has now. One that `get` no longer finds keeps the status it had."""
    now = {}
    get_tickets(reader, now, ids)
    tickets.update({tid: dataclasses.replace(tickets[tid], status=t.status) for tid, t in now.items() if not t.missing})
