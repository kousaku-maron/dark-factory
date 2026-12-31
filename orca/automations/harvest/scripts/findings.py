"""What a precheck run finds: it reads the tracker and GitHub, ties items to tickets, and lists the drifts
(model.detect). Writes nothing. Python standard library only.
"""
import dataclasses

import github_reads
import harvest
import hook_runs
import model
import tracker_reads
import url_appends


def could_drift(cfg, item, pr_states):
    """An unlinked in-scope item that would be ticket_missing or merged_without_ticket."""
    state = pr_states.get(item.key)
    return item.in_scope and ((not item.is_pr and item.state == "OPEN") or state in (model.OPEN, model.DRAFT)
                              or (state == model.LANDED and (item.merged_at or "")[:10] >= (cfg.ask_from or "")))


def unread_links(observed, tickets, links):
    """{item key: its link in observed.json} of the URL links to a ticket this run did not read, from a run that read
    the view in part. They stand until a run reads that ticket: without its URLs, an item goes to another ticket that
    names it too, or to none."""
    return {k: v for k, v in (observed.get("links") or {}).items()
            if v["ticket"] not in tickets and (k not in links or links[k].by == model.URL)}


def read_bodies(reader, tickets, body_cache, ids):
    """Reads the bodies of these tickets and adds the URLs in them to the tickets and to body_cache."""
    read = reader.adapter("body", {"ids": ids}).get("bodies") or {}
    for tid in ids:
        urls = tuple((read.get(tid) or {}).get("urls") or ())
        t = tickets[tid]
        body_cache[tid] = {"updated_at": t.updated_at, "urls": list(urls)}
        tickets[tid] = dataclasses.replace(t, urls=tuple(dict.fromkeys(t.urls + urls)))


def read_github(reader, cfg, decisions, observed, tickets, today, waiting):
    """({key: Item}, {key: body}, {PR key: its state}) of the issues and PRs this run reads."""
    items, bodies = github_reads.read_universe(reader, cfg, decisions, observed, tickets, today, waiting)
    parents = github_reads.read_parents(reader, cfg, items)
    return items, bodies, {k: model.pr_state(cfg, it, parents) for k, it in items.items() if it.is_pr}


def claimed_still(items, named, claimed):
    """The tickets of `claimed` (detection.tickets_of) that the items of the conflict still point to, as model.resolve_links
    goes from item to item: itself, what it closes or what closes it, and what else closes the issue a PR closes. A ticket
    that only has the item's URL is left to the view: once it is out of there, the conflict is settled.
    named: {item key lowercased: the tickets it names}."""
    index = {k.lower(): it for k, it in items.items()}
    out = set()
    for key, ids in claimed.items():
        it = index.get(key.lower())
        if it:
            others = [c for ref in it.closes if ref.lower() in index for c in index[ref.lower()].closers]
            for k in (it.key, *it.closes, *it.closers, *others):
                out |= ids & named.get(k.lower(), set())
    return out


def plan(reader, cfg, decisions, observed, today, waiting, waiting_tickets):
    """Reads GitHub and the tracker and returns what the run found. Only reads; writes nothing. waiting: see
    github_reads.read_waiting. waiting_tickets: see detection.tickets_of."""
    reread, reread_runs = hook_runs.hook_rechecks(decisions, observed)
    reread |= set(observed.get("reread_tickets") or ())
    tickets, complete = tracker_reads.list_tickets(reader, cfg, observed, reread)
    items, bodies, pr_states = read_github(reader, cfg, decisions, observed, tickets, today, waiting)

    decided = decisions.get("links", {})
    found_cache = dict(observed.get("find") or {})
    found = {k: v["ids"] for k, v in found_cache.items() if v.get("ids")}
    named = {k.lower(): set(it.ticket_ids) for k, it in items.items()}  # tickets each item names now
    for key, ids in [(k, [d["ticket"]]) for k, d in decided.items() if d.get("ticket")] + list(found.items()):
        named.setdefault(key.lower(), set()).update(ids)
    gone, claimed = waiting_tickets
    # tickets `list` left out that a waiting event needs, or that an item needs, or the item that closes it or that it closes
    wanted = gone | claimed_still(items, named, claimed)
    for it in items.values():
        if it.in_scope or not it.terminal:
            for k in (it.key,) + it.closes + it.closers:
                wanted |= named.get(k.lower(), set())
    tracker_reads.get_tickets(reader, tickets, wanted)

    links, conflicts = model.resolve_links(items, tickets, decided, found)
    ask = [it for k, it in sorted(items.items()) if k not in links and could_drift(cfg, it, pr_states)
           and (found_cache.get(k) or {}).get("date") != today]
    if ask:
        result = reader.adapter("find_by_url", {"urls": [it.url for it in ask]}).get("ids") or {}
        for it in ask:
            ids = [harvest.normalize_ticket_id(i) for i in result.get(it.url) or []]
            found_cache[it.key] = {"date": today, "ids": ids}
            if ids:
                found[it.key] = ids
        tracker_reads.get_tickets(reader, tickets, {i for ids in found.values() for i in ids})
        links, conflicts = model.resolve_links(items, tickets, decided, found)

    unwritten = url_appends.owner_links(cfg, decisions, observed)
    body_cache = dict(observed.get("bodies") or {})
    stale = sorted(tid for tid, t in tickets.items() if t.listed and (tid in reread or (
        (model.needs_body(cfg, items, pr_states, links, tid) or tid in unwritten.values())
        and not tracker_reads.body_fresh(body_cache.get(tid), t))))
    if stale:
        read_bodies(reader, tickets, body_cache, stale)
        links, conflicts = model.resolve_links(items, tickets, decided, found)

    if not complete:
        # a ticket read now would get an item of an unread one: whose it is decides the state of the ticket read
        rivals = sorted({v["ticket"] for k, v in unread_links(observed, tickets, links).items() if k in links})
        if rivals:
            tracker_reads.get_tickets(reader, tickets, rivals)
            read_bodies(reader, tickets, body_cache, rivals)
            links, conflicts = model.resolve_links(items, tickets, decided, found)

    appends, appended = url_appends.append_plan(decisions, observed, items, tickets, unwritten)
    unread = {} if complete else unread_links(observed, tickets, links)
    drifts = model.detect(cfg, items, pr_states, tickets, links, conflicts)
    there = {d.key for d in drifts}
    if not complete:  # an unread ticket may link these items
        # got by id: the view may hold them past the part read, so their drifts are not told, but mark_gone needs them
        there |= {d.key for d in model.detect(cfg, items, pr_states, {
            tid: dataclasses.replace(t, listed=True) for tid, t in tickets.items()}, links, conflicts)}
        drifts = [d for d in drifts if d.kind not in tracker_reads.UNREAD_SCOPE_KINDS]
    waits = {k.lower() for k in waiting}
    kept = {k: it for k, it in items.items()
            if it.in_scope or (links.get(k) and links[k].ticket) or k in unread or k.lower() in waits}
    new_observed = {
        "links": dict({k: {"ticket": link.ticket, "route": link.route} for k, link in sorted(links.items())
                       if link.by == model.URL}, **unread),
        "items": {k: it.to_dict() for k, it in sorted(kept.items())},
        "find": {k: v for k, v in sorted(found_cache.items()) if k in kept},
        "bodies": {tid: v for tid, v in sorted(body_cache.items()) if tid in tickets and tickets[tid].listed},
        "reread": sorted((set(observed.get("reread") or ()) | reread_runs) & set(decisions.get("hooks") or {})),
        "appended": appended,
    }
    return {"items": items, "bodies": bodies, "pr_states": pr_states, "tickets": tickets, "links": links,
            "drifts": drifts, "observed": new_observed, "complete": complete, "appends": appends,
            "there": there}


def plan_without_tracker(reader, cfg, today, waiting):
    """What plan returns, for a config with no tracker: GitHub alone, whose only drift is issue_left_open."""
    items, bodies, pr_states = read_github(reader, cfg, decisions={}, observed={}, tickets={}, today=today,
                                           waiting=waiting)
    drifts = sorted(model.issues_left_open(cfg, items, pr_states, {}), key=lambda d: d.key)
    observed = {"links": {}, "items": {}, "find": {}, "bodies": {}, "reread": [], "appended": {}}
    return {"items": items, "bodies": bodies, "pr_states": pr_states, "tickets": {}, "links": {},
            "drifts": drifts, "observed": observed, "complete": True, "appends": {}, "there": {d.key for d in drifts}}
