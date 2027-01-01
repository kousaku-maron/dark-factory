"""What the agent is told about a drift in pending.json. No I/O. Python standard library only."""
import re

import harvest

BODY_CHARS = 4000  # body copied into an event the agent judges (ai_try)


def drift_view(found, drift):
    """What an event says about a drift: its ticket, its items, the links that tie them, and the drift's detail."""
    items, tickets = found["items"], found["tickets"]
    view = {"key": drift.key, "kind": drift.kind, "field": drift.field}
    if drift.ticket and drift.ticket in tickets:
        view["ticket"] = tickets[drift.ticket].summary()
    elif drift.ticket:
        view["ticket"] = {"id": drift.ticket}
    view["items"] = [items[k].summary(found["pr_states"].get(k)) for k in drift.items if k in items]
    for k in drift.items:
        link = found["links"].get(k)
        # a PR that closes several issues counts for each one, and its link is to one of them
        if link and (drift.kind not in TICKET_SUBJECT_KINDS or link.ticket == drift.ticket):
            view.setdefault("links", {})[k] = {"ticket": link.ticket, "by": link.by, "route": link.route}
    view.update({name: list(v) if isinstance(v, tuple) else v for name, v in drift.detail})
    return view


# Kinds whose case is about a ticket: their Orca item links the ticket. Every other kind's links its first item.
# Each with what model.detect writes after the kind in the drift's key. A tracker may put any character in an id.
TICKET_SUBJECT_KINDS = {
    "issue_missing": r"(?P<ticket>.+)",
    "ticket_gone": r"[^:]+:(?P<ticket>.+)",
    "status_mismatch": rf"(?P<ticket>.+?):(?:{'|'.join(harvest.TICKET_STATES)}):.*",
    "all_prs_closed": r"(?P<ticket>.+):[0-9a-f]+",
    "pr_link_missing": r"(?P<ticket>.+):[^:]+",
}


def case_ticket(key):
    """The id of the ticket that the case of the drift with this key is about, or None when it is about an item."""
    kind, _, rest = key.partition(":")
    return re.fullmatch(TICKET_SUBJECT_KINDS[kind], rest)["ticket"] if kind in TICKET_SUBJECT_KINDS else None


def subject(found, drift):
    """The link of the drift's case, which its Orca item links (skills/harvest/SKILL.md), or "" when unknown."""
    if drift.kind in TICKET_SUBJECT_KINDS:
        ticket = found["tickets"].get(drift.ticket)
        return ticket.url if ticket else ""
    item = found["items"].get(drift.items[0]) if drift.items else None
    return item.url if item else ""


def tried(events):
    """{item key: the hash of its body} of the items these events ask the agent to look for a ticket for (ai_try)."""
    return {item["key"]: item["body_hash"] for ev in events for item in ev.get("items", ()) if "body_hash" in item}


def event(cfg, found, drift, ai_tried, fix=None):
    ev = drift_view(found, drift)
    ev["action"] = cfg.actions[drift.kind]
    if fix:
        ev["action"] = harvest.ASK if (fix.mode == harvest.ASK or fix.outdated) and not fix.not_fixed else harvest.NOTIFY
        ev["cause"] = fix.cause
        if fix.detail:
            ev["cause_detail"] = fix.detail
        if fix.not_fixed:
            ev["not_fixed"] = fix.not_fixed
        if fix.outdated:
            ev["answer_outdated"] = fix.outdated
    offered = [dict({"name": h.name, "option": h.option}, **({"ask_hint": h.ask_hint} if h.ask_hint else {}))
               for h in cfg.hooks.values()
               if h.when == harvest.ANSWER and drift.kind in h.kinds]
    if offered and ev["action"] != harvest.AI_ONLY:
        ev["hooks"] = offered
    if drift.kind in harvest.AI_KINDS:
        key = drift.items[0]
        it = found["items"][key]
        if ai_tried.get(key) != it.body_hash:
            ev["ai_try"] = True
            ev["items"][0].update(body=found["bodies"].get(key, "")[:BODY_CHARS], body_hash=it.body_hash)
    ev["reason"] = "new"
    return ev
