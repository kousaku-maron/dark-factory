"""Writes the URL of an item the owner linked into its ticket's body (tracker.append_links), once a link.
Python standard library only.
"""
import harvest
import reading


def owner_links(cfg, decisions, observed):
    """{item key: ticket id} of the owner's links (ledger.py link, or a hook's result) not yet settled in that ticket's
    body, when tracker.append_links is on. An AI link is left out: the owner has not confirmed it."""
    if not cfg.append_links:
        return {}
    done = observed.get("appended") or {}
    out = {}
    for key, d in (decisions.get("links") or {}).items():
        tid = harvest.normalize_ticket_id(d.get("ticket") or "") if d.get("by") == "owner" else ""
        if tid and (done.get(key) or {}).get("ticket") != tid:
            out[key] = tid
    return out


def append_plan(decisions, observed, items, tickets, unwritten):
    """({ticket id: [(item key, URL)]} to append, observed.json's `appended`): the owner links in `unwritten` whose
    ticket is listed and lacks the item's URL, and {item key: {"ticket", "at"}} of the owner links settled: written
    into the ticket's body by a run (run adds those), or found there already. Each link is settled once per ticket, so
    a person who removes the URL later is not overruled; a link the owner moves to another ticket is written there.
    A record is kept while the owner's link to that ticket is."""
    owner = {k: harvest.normalize_ticket_id(d.get("ticket") or "") for k, d in (decisions.get("links") or {}).items()
             if d.get("by") == "owner"}
    appended = {k: v for k, v in (observed.get("appended") or {}).items() if owner.get(k) == v.get("ticket")}
    by_key = {k.lower(): it for k, it in items.items()}
    appends = {}
    for key, tid in sorted(unwritten.items()):
        t, it = tickets.get(tid), by_key.get(key.lower())
        if not (t and t.listed and it):
            continue
        if key.lower() in harvest.github_keys(t.urls):
            appended[key] = {"ticket": tid, "at": harvest.now_iso()}
        else:
            appends.setdefault(tid, []).append((key, it.url))
    return appends, dict(sorted(appended.items()))


def apply_appends(reader, appends, observed):
    """Appends each ticket's URLs to its body (the adapter's append) and records the links in observed.json's
    `appended`, and the tickets in `reread_tickets`, whose bodies the next run reads again. Returns the
    {(ticket id, lowercased item key)} written. A failed append is a note, recorded nowhere: the next run reads the body and
    appends what is still missing."""
    written = set()
    for tid, pairs in sorted(appends.items()):
        try:
            reader.adapter("append", {"id": tid, "urls": [url for _, url in pairs]})
        except reading.Stop as e:
            reader.note(f"appending {', '.join(k for k, _ in pairs)} to ticket {tid} failed: {e.message}")
            continue
        at = harvest.now_iso()
        for key, _ in pairs:
            observed["appended"][key] = {"ticket": tid, "at": at}
            written.add((tid, key.lower()))
    observed["appended"] = dict(sorted(observed["appended"].items()))
    observed["reread_tickets"] = sorted({tid for tid, _ in written})
    return written
