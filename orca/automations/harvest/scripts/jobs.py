#!/usr/bin/env python3
"""The work of harvest for the factory, which says when each job starts (orca/lib/station_jobs.py).

    jobs.py [--home DIR] scan [--look]   does what a run of precheck.py does, also its writes to the tracker, and prints
                                         every job there is now, but leaves the events in untold.json and writes no
                                         pending.json. The events of a drift go once a scan that read everything does not find it.
                                         --look writes nothing, and nothing to the tracker either
    jobs.py [--home DIR] take <id>...    writes the pending.json that precheck.py would write for these jobs alone; exit 3
                                         and no change when one of them cannot start any more

The jobs: settle, the events of one case, which is what one Orca item is about; tell, a stop. The agent does the work
itself and starts no worker. It does one batch at a time, so nothing else can start while one is at work.
"""
import contextlib
import dataclasses
import os
import re
import sys

import detection
import drift_events
import harvest
import reading
import state_writer
import station_jobs
from station_jobs import ASKING, READY, RUNNING, Job

STATION = "harvest"
SETTLE = "settle"
SETTLE_PRIORITY = 2
MAX_AGENTS = 1
AT_WORK = "an agent of harvest is at work"
NOT_ANSWERED = "the owner has not said whether harvest may set the ticket's status"


@dataclasses.dataclass
class Case:
    job: Job
    keys: list   # of its events


def ticket_repositories(cfg, decisions, observed, seen, events):
    """{ticket: the repository of its job}, the first in the config with an issue or PR that was linked to the ticket when
    seen.json was saved: a link that changes while an agent works moves its job only with the next scan. A ticket with no
    link, as when that change took its last one, has the repository of the items of its events, or None when the config
    names none of theirs. One with neither is left out."""
    saved_at = (seen or {}).get("saved_at", "")
    linked = {key.lower(): link["ticket"] for key, link in (decisions.get("links") or {}).items() if link["at"] <= saved_at}
    linked.update({key.lower(): link["ticket"] for key, link in (observed.get("links") or {}).items()})
    by_link, by_event = {}, {}
    for key, ticket in linked.items():
        repo = cfg.repo(key.rpartition("#")[0])
        if ticket and repo:
            by_link.setdefault(ticket, []).append(repo)
    for ev in events:
        for item in ev.get("items") or (ev.get("drift") or {}).get("items") or []:
            by_event.setdefault(drift_events.case_ticket(drift_key(ev)), []).append(
                cfg.repo(item["key"].rpartition("#")[0]))
    return {ticket: next((r for r in cfg.repositories if r in repos), None)
            for ticket, repos in {**by_event, **by_link}.items()}


def case_of(cfg, link, drift, observed, of_ticket):
    """(the id, the subject) of the case that the drift with this key is about, whose Orca item has this link, or None for
    a repository that the config does not name. of_ticket is what ticket_repositories returns. A ticket that is an issue is
    the case of that issue."""
    ticket = drift_events.case_ticket(drift)
    key = harvest.parse_item_ref(ticket or link)
    repo = cfg.repo(key.rpartition("#")[0]) if key else of_ticket.get(ticket, cfg.repositories[0])
    if repo is None:
        return None
    subject = {"repository": repo.name}
    if not key:
        return f"{STATION}.{SETTLE}/{repo.name}/ticket-{ticket}", dict(subject, ticket=ticket)
    number = int(key.rpartition("#")[2])
    kind = "pr" if re.search(r"/pull/\d+", link) else "issue"
    subject[kind] = number
    if kind == "pr":
        subject["sha"] = ((observed.get("items") or {}).get(key) or {}).get("head_sha") or None
    return f"{STATION}.{SETTLE}/{repo.name}/{kind}-{number}", subject


def link_of(ev):
    if "subject" in ev:
        return ev["subject"]
    ticket = ev.get("ticket") or {}
    if ev["kind"] in drift_events.TICKET_SUBJECT_KINDS:
        return ticket.get("url") or ticket.get("id", "")
    return ev["items"][0]["url"] if ev["items"] else ""


def drift_key(ev):
    """The key of the drift that the event is about: for a hook's event, the one its run is for, or its first write."""
    if "subject" not in ev:
        return ev["key"]
    return ev["writes"][0]["key"] if "writes" in ev else ev["drift"]["key"] if "drift" in ev else ev["drift_key"]


def open_cases(cfg, state, events, since, seen, observed):
    """Every Case there is: those of the events, and those with only a question that the owner has not answered. since is
    when each event was found, by its key."""
    cases, batch = {}, detection.at_hand(state)
    in_hand = {e["key"] for e in (batch or {}).get("events", [])}
    of_ticket = ticket_repositories(cfg, harvest.read_json(state.decisions) or {}, observed, seen, events)

    def put(case, state, at, reason=None, keys=()):
        if case is None:
            return
        jid, subject = case
        cases.setdefault(jid, Case(Job(jid, SETTLE, subject, state, at, SETTLE_PRIORITY, reason=reason), []))
        c = cases[jid]
        c.keys += keys
        c.job = dataclasses.replace(c.job, state=RUNNING if RUNNING in (state, c.job.state) else c.job.state,
                                    since=min(at, c.job.since))

    for ev in events:
        put(case_of(cfg, link_of(ev), drift_key(ev), observed, of_ticket), RUNNING if ev["key"] in in_hand else READY,
            since[ev["key"]], keys=[ev["key"]])
    with_events = set(cases)
    for key, drift in unanswered(state, seen, observed):
        case = case_of(cfg, drift["subject"], key, observed, of_ticket)
        if case and case[0] not in with_events:
            put(case, ASKING, drift["fix"]["since"] or seen["saved_at"], NOT_ANSWERED)
    if batch is not None:
        for c in cases.values():
            c.job = station_jobs.hold([c.job], AT_WORK)[0]
    return list(cases.values())


def unanswered(state, seen, observed):
    """[(key, its entry in seen.json)] of the status drifts that the owner was asked about and has not answered. An answer
    that harvest found outdated was followed by a new question."""
    answers = (harvest.read_json(state.decisions) or {}).get("fixes") or {}
    for key, drift in sorted(((seen or {}).get("drifts") or {}).items()):
        if not (drift.get("fix") or {}).get("asked") or key in (observed.get("writes") or {}):
            continue
        answer = answers.get(key) or {}
        if (answer.get("occurrence") != drift["occurrence"]
                or (observed.get("outdated") or {}).get(key) == answer.get("at")):
            yield key, drift


def told(state, *batches):
    """(the events of these batches and of untold.json, when each was found)."""
    since, events = {}, []
    for path in batches:
        batch = harvest.read_json(path) or {}
        since.update({e["key"]: batch["generated_at"] for e in batch.get("events", []) if e["key"] not in since})
        events = detection.told_again(events, batch.get("events", []))
    untold = harvest.read_json(state.untold) or {"events": [], "since": {}}
    return detection.told_again(events, untold["events"]), {**untold["since"], **since}


def saved_cases(cfg, state):
    events, since = told(state, state.processing, state.pending)
    return open_cases(cfg, state, events, since, harvest.read_json(state.seen), harvest.read_json(state.observed) or {})


def put_untold(writer, events, since):
    writer.write_untold({"events": events, "since": {e["key"]: since[e["key"]] for e in events}} if events else None)


def still_true(events, result):
    """The events of earlier runs without those of a drift that this run found gone. A run that did not read everything
    finds none gone, and what a hook is told does not end with its drift."""
    if not result.found["complete"]:
        return events
    there = {d.key for d in result.drifts}
    return [e for e in events if e["key"] in there or e["kind"] in ("hook_due", "hook_outdated")]


def read(home, cfg, state, look):
    mode = detection.DRY_RUN if look else detection.LIVE
    seen = harvest.read_json(state.seen)
    detection.check_mode(state, seen, detection.LIVE)
    with contextlib.nullcontext() if look else state_writer.locked(state):
        is_busy, stale = detection.waiting(state)
    if is_busy:
        return saved_cases(cfg, state)
    result = detection.detect(home, cfg, state, mode, seen, stale, waiting=stale)
    fresh = result.events
    if look:
        if seen is None:
            return []
        events, since = told(state, state.processing, state.pending)
        since = {**{e["key"]: result.now for e in fresh}, **since}
        return open_cases(cfg, state, detection.told_again(still_true(events, result), fresh), since, result.new_seen,
                          result.new_observed)
    with state_writer.locked(state) as writer:
        writer.write_last_run(result.last_run)
        if seen is None:
            detection.save_baseline(state, writer, result)
            return []
        # an agent may have begun, or gone on after an hour, since this run looked: its batch stays as it is
        agent_works = detection.at_hand(state) is not None
        events, since = told(state) if agent_works else told(state, state.processing, state.pending)
        events = detection.told_again(still_true(events, result), fresh)
        since = {**{e["key"]: result.now for e in fresh}, **since}
        detection.save(state, writer, result, events, lambda events: put_untold(writer, events, since))
        if not events:
            put_untold(writer, [], since)
        if not agent_works:  # what is left of these two is in untold.json now
            writer.write_pending(None)
            writer.write_processing(None)
        return saved_cases(cfg, state)


def scan(home, look):
    mode = detection.DRY_RUN if look else detection.LIVE
    try:
        return MAX_AGENTS, detection.recorded(
            home, None, mode, lambda cfg, state: [c.job for c in read(home, cfg, state, look)])
    except reading.Stop as e:
        cfg, state = settings(home)
        jobs = [stop_job(cfg, state, detection.stop_entry(state, e))]
        if cfg and e.kind != "internal":  # which may be a state file that cannot be read
            jobs += station_jobs.hold([c.job for c in saved_cases(cfg, state)], f"harvest stopped: {e.message}")
        return MAX_AGENTS, jobs


def settings(home):
    """(the config, or None when it cannot be read; the State it names, or the default one)."""
    try:
        cfg = harvest.load_config(home)
    except harvest.ConfigError:
        return None, harvest.State(os.path.join(home, harvest.DEFAULT_STATE_DIR))
    return cfg, harvest.State(cfg.state_dir)


def stop_job(cfg, state, stop):
    waits = detection.age(state.pending)
    return station_jobs.stop_job(STATION, stop, cfg and cfg.repositories[0].name,
                                 waits is not None and waits < detection.BUSY_PENDING_SECONDS)


def take(home, ids):
    """pending.json with the events of these jobs. Those of the two batches it replaces are in untold.json before that, and
    those that it has leave untold.json after, so a run that dies in between may tell one twice."""
    cfg, state = settings(home)
    if station_jobs.stop_id(STATION) in ids:
        return take_stop(cfg, state, ids)
    if cfg is None:
        raise station_jobs.Refused("the config cannot be read")
    with state_writer.locked(state) as writer:
        if harvest.read_json(state.stop):
            raise station_jobs.Refused("harvest stopped meanwhile")
        cases, (events, since) = saved_cases(cfg, state), told(state, state.processing, state.pending)
        station_jobs.check_ready([c.job for c in cases], ids)
        chosen = {key for c in cases if c.job.id in ids for key in c.keys}
        last_run = harvest.read_json(state.last_run) or {}
        put_untold(writer, events, since)
        writer.write_pending({"generated_at": harvest.now_iso(), "events": [e for e in events if e["key"] in chosen],
                              "stats": {k: last_run.get(k, 0) for k in detection.STATS}})
        put_untold(writer, [e for e in events if e["key"] not in chosen], since)
        writer.write_processing(None)


def take_stop(cfg, state, ids):
    """An agent tells the owner of stop.json when there is no pending.json, so one that no agent claimed goes away, and
    untold.json keeps its events."""
    with state_writer.locked(state) as writer:
        stop = harvest.read_json(state.stop)
        station_jobs.check_ready([stop_job(cfg, state, stop)] if stop else [], ids)
        put_untold(writer, *told(state, state.pending))
        writer.write_pending(None)
        writer.write_stop(dict(stop, taken_at=harvest.now_iso()))


def main(argv):
    try:
        return station_jobs.main(argv, __doc__.split("\n\n")[1], harvest.home_arg, scan, take)
    except state_writer.LockBusy as e:
        print(f"busy: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
