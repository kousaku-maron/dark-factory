#!/usr/bin/env python3
"""Maps tracker tickets to GitHub issues and PRs, finds drift, and writes <state>/pending.json. No model.

    precheck.py [--home DIR] [--dry-run [--config FILE] | --shadow]

A live run also fixes status drift: it writes status_map[<ticket state>].set_to to the ticket when fix_status
says auto for the drift's cause, or when the owner answered fix (ledger.py fix). Each drift is written at most once.
It tells the agent once about each hook run the owner answered (ledger.py answer): hook_due to run its skill, or
hook_outdated when the drift went away first. A run that writes also tells hook_due once for each after_write hook,
with the writes of that run whose kinds it names. A new drift of a detect hook's kinds is told as hook_due for that
hook in place of the drift; the drift is told once more only if the hook ended ok and the drift is still there.
With tracker.append_links, a live run writes each owner link whose URL a listed ticket lacks into that ticket's
body, once (append_plan).
The first run after a hook run is done reads again the bodies of the tickets in its drift or writes (hook_rechecks),
and the first run after an append the bodies of the tickets it appended to.
With no tracker section in the config, a run reads only GitHub, never calls the tracker adapter, and finds only
issue_left_open (findings.plan_without_tracker).
--dry-run computes everything, prints one line per drift, per event, per answered hook run, and per write it would
make, and writes nothing. --config FILE dry-runs another config (such as the production one) in this home.
--shadow runs beside another bot: it keeps its own state, writes <state>/snapshot.jsonl (normalized.py),
never writes pending.json or stop.json, and never exits 0. A shadow and a live run refuse each other's state.
The first run records every drift there is as already reported and wakes nobody.

Exit codes: 0 wrote pending.json (with --dry-run: there are events); 1 nothing to do, busy, baseline
recorded, or a shadow run; 2 usage; 10 config or a repository; 11 gh auth; 12 gh or GitHub; 13 tracker account;
14 tracker schema; 15 adapter; 16 anything else, such as a corrupt state file. A stop (10 and up) is printed as `stopped (<code> <kind>): <message>`
and written to <state>/stop.json.
"""
import contextlib
import json
import os
import sys
import time
import uuid

import drift_events
import findings
import harvest
import hook_runs
import normalized
import reading
import state_writer
import status_fixes
import tracker_reads
import url_appends

BUSY_PROCESSING_SECONDS = 60 * 60
BUSY_PENDING_SECONDS = 15 * 60
LIVE, DRY_RUN, SHADOW = "live", "dry-run", "shadow"  # run modes


def age(path):
    try:
        return time.time() - os.path.getmtime(path)
    except FileNotFoundError:
        return None


def waiting(state):
    """(busy, events): busy while an agent works on processing.json or is about to claim pending.json, and the events
    told earlier that no agent works on, to be told again: those of a processing.json that nobody touched for an hour,
    whose agent died, and those of pending.json."""
    pending = (harvest.read_json(state.pending) or {}).get("events", [])
    processing = age(state.processing)
    if processing is None:
        waits = age(state.pending)
        return waits is not None and waits < BUSY_PENDING_SECONDS, pending
    if processing < BUSY_PROCESSING_SECONDS:
        return True, pending
    return False, (harvest.read_json(state.processing) or {}).get("events", []) + pending


def check_mode(state, seen, mode):
    """A shadow trial and a live run never share a state dir."""
    if mode == DRY_RUN or seen is None or bool(seen.get("shadow")) == (mode == SHADOW):
        return
    if mode == SHADOW:
        raise reading.Stop("config", f"{state.dir} holds the state of live runs; give --shadow its own state_dir")
    raise reading.Stop("config", f"{state.dir} holds the state of --shadow runs; give live runs their own state_dir")


def run(home, cfg, state, mode):
    """Returns 0 or 1, or raises Stop."""
    seen = harvest.read_json(state.seen)
    check_mode(state, seen, mode)
    if mode == LIVE:
        with state_writer.locked(state):
            is_busy, told = waiting(state)
        if is_busy:
            print("busy: a run is in progress or about to start")
            return 1
    else:
        told = (harvest.read_json(state.pending) or {}).get("events", [])
    started = time.time()
    reader = reading.Reader(home, cfg)
    if cfg.has_tracker:
        tracker_reads.check_account(cfg, reader.adapter("accounts").get("accounts") or [])
        reader.id_pattern = tracker_reads.check_schema(cfg, reader.adapter("schema"))
    decisions = harvest.read_json(state.decisions) or {}
    observed = harvest.read_json(state.observed) or {}
    today = harvest.today()
    now = harvest.now_iso()
    read_at = status_fixes.stamp()  # before the tracker is read: the next run reads the version history from here

    found = findings.plan(reader, cfg, decisions, observed, today) if cfg.has_tracker \
        else findings.plan_without_tracker(reader, cfg, today)
    read_by = status_fixes.stamp()  # after the tracker is read, and before its version history is
    drifts = found["drifts"]
    new_observed = found["observed"]
    history = status_fixes.History(reader, read_at)
    owner = status_fixes.Owner(reader)
    observed, uncertain = status_fixes.settle(observed, found, owner, history, read_by)
    observed, back = status_fixes.came_back((seen or {}).get("drifts") or {}, observed, decisions, found)
    reverted = status_fixes.undone(observed, found) | uncertain | back
    observed = dict(observed, writes={k: v for k, v in (observed.get("writes") or {}).items() if k not in reverted})
    previous = {k: v for k, v in ((seen or {}).get("drifts") or {}).items() if k not in reverted}
    previous = hook_runs.adopt_told_detects(cfg, previous, (seen or {}).get("saved_at", ""), told, decisions)
    # a drift is new when it was not there, or was there under ignore and is now reported
    new = [d for d in drifts if d.key not in previous
           or (previous[d.key].get("action") == harvest.IGNORE and cfg.actions[d.kind] != harvest.IGNORE)]
    new_keys = {d.key for d in new}
    fixes = status_fixes.plan_fixes(cfg, found, new_keys, observed, decisions, previous, owner, history, read_by) \
        if seen is not None and mode != SHADOW else {}
    records = status_fixes.apply_fixes(reader, fixes, read_at, status_fixes.journal_to(state)) \
        if mode == LIVE else {}
    new = [d for d in drifts if d.key in new_keys or (d.key in fixes and fixes[d.key].reasked)]
    new_keys = {d.key for d in new}
    appends = found["appends"] if seen is not None and mode != SHADOW else {}
    appended = url_appends.apply_appends(reader, appends, new_observed) if mode == LIVE else set()
    if appended:
        # a drift this run's append settled tells no one and runs no detect hook, and stays out of seen.json, so a
        # later run that still finds the URL missing tells it as new
        drifts = found["drifts"] = [d for d in drifts if not (d.kind == "pr_link_missing"
                                                              and (d.ticket, d.items[0].lower()) in appended)]
        new = [d for d in new if d in drifts]
        new_keys = {d.key for d in new}
    events = []
    for d in drifts:
        fix = fixes.get(d.key)
        if fix and (fix.done or fix.deferred or fix.mode == harvest.IGNORE or (fix.write and not fix.not_fixed)):
            continue  # written, an ignored setter's, or to decide again next run: nothing for the owner now
        if hook_runs.detect_hooks(cfg, found, d):
            continue  # its detect hooks run in place of telling the owner (detect_events)
        if seen is not None and ((d.key in new_keys and cfg.actions[d.kind] != harvest.IGNORE)
                                 or (fix and (fix.not_fixed or fix.outdated))):
            events.append(drift_events.event(cfg, found, d, new_observed, fix))
            if fix and events[-1]["action"] == harvest.ASK:
                fix.asked, fix.since = True, read_by
    new_observed["statuses"] = status_fixes.next_statuses(found, observed.get("statuses") or {}, records, read_at)
    new_observed["outdated"] = status_fixes.told_outdated(fixes, observed, decisions)
    new_seen = {"baseline_at": (seen or {}).get("baseline_at") or now, "saved_at": read_at,
                "drifts": {d.key: dict({"occurrence": occurrence(previous, new_keys, d.key),
                                          "action": cfg.actions[d.kind], "subject": drift_events.subject(found, d)},
                                         **({"fix": fixes[d.key].context()} if d.key in fixes else {}))
                           for d in drifts if not (d.key in fixes and fixes[d.key].deferred)}}
    if not found["complete"]:  # an unread ticket hides findings this run cannot judge; keep them so none wakes again
        previous = status_fixes.mark_gone(previous, found, fixes, read_at)
        new_seen["drifts"] = dict(previous, **new_seen["drifts"])
    # a write is kept while its drift is, including one an incomplete run could not read
    kept = set(new_seen["drifts"]) | {d.key for d in drifts}
    new_observed["writes"] = {k: v for k, v in sorted(dict(observed.get("writes") or {}, **records).items())
                              if k in kept}
    # settle left the pending writes whose ticket this run did not read: a later run may, unless the whole view was
    # read and the ticket is not in it
    if observed["pending"] and not found["complete"]:
        new_observed["pending"] = observed["pending"]
    if seen is not None and mode != SHADOW:
        if cfg.has_tracker:
            tracker_reads.get_tickets(reader, found["tickets"], hook_runs.written_tickets(decisions, observed))
        occurrences = {k: v["occurrence"] for k, v in new_seen["drifts"].items()}
        hooks, new_observed["hooks"] = hook_runs.hook_events(cfg, decisions, observed, found, occurrences)
        detected, new_observed["detect"] = hook_runs.detect_events(cfg, found, new_keys, occurrences, decisions,
                                                                   observed, new_observed, read_at)
        hooks += detected
    else:
        hooks, new_observed["hooks"], new_observed["detect"] = [], {}, {}
    hooks += hook_runs.after_write_events(cfg, found, fixes, records, read_at)
    if mode == SHADOW:
        new_seen["shadow"] = True
    stats = {"github_calls": reader.github_calls, "github_points": reader.github_points,
             "tracker_calls": reader.tracker_calls}
    last_run = dict(stats, at=now, seconds=round(time.time() - started, 1), items=len(found["items"]),
                    tickets=len(found["tickets"]), drifts=len(drifts), events=len(events) + len(hooks),
                    notes=reader.notes, writes=records)

    if mode == DRY_RUN:
        for d in drifts:
            print(f"drift {'new ' if d in new else 'seen'} {d.key}")
        for ev in events:
            print(f"event {ev['action']} {ev['key']}")
        for ev in hooks:
            print(f"hook {ev['kind'].split('_', 1)[1]} {ev['run']}")
        for key, fix in sorted(fixes.items()):
            if fix.write:
                print(f"write {key} -> {fix.set_to!r} ({fix.cause})")
        for tid, pairs in sorted(appends.items()):
            print(f"append {tid} {' '.join(url for _, url in pairs)}")
        print("stats " + json.dumps(last_run))
        return 0 if events or hooks else 1

    with state_writer.locked(state) as writer:
        writer.write_last_run(last_run)
        # an agent may have claimed, started a hook, or finished since this run looked
        agent_works, stale = waiting(state) if mode == LIVE else (False, [])
        if mode == LIVE and seen is None and not agent_works:
            writer.write_processing(None)  # a baseline tells nothing again
        if seen is None and not found["complete"]:
            print("baseline not recorded: the scope view was not read in full; the next run tries again")
            return 1
        if mode == SHADOW:
            writer.write_snapshot(normalized.text(found["links"], drifts, last_run))
            save(writer, new_seen, new_observed)
            print(f"shadow: {len(found['links'])} links, {len(drifts)} drifts, {len(events)} events "
                  f"-> {state.snapshot}")
            return 1
        if seen is None:
            save(writer, new_seen, new_observed)
            counts = {}
            for d in drifts:
                counts[d.kind] = counts.get(d.kind, 0) + 1
            detail = ", ".join(f"{k} {n}" for k, n in sorted(counts.items())) or "none"
            print(f"baseline: recorded {len(drifts)} drifts as reported ({detail}); only new ones wake the agent")
            return 1

        events += hooks
        fresh = {e["key"] for e in events}
        events = [e for e in {e["key"]: e for e in stale}.values() if e["key"] not in fresh] + events
        if events:
            # before pending.json, seen.json drops the drifts this run found gone and still leaves out the new ones: a
            # run that dies after pending.json then tells a drift that comes back, and one that dies before it tells
            # the new ones again. One that came back stays with its mark, so the next run takes it for new too. Its
            # saved_at is this run's, since it holds this run's view of the drifts gone (adopt_told_detects)
            writer.write_seen(dict(seen, saved_at=read_at,
                                   drifts=dict({k: v for k, v in previous.items() if k in new_seen["drifts"]},
                                               **{k: seen["drifts"][k] for k in back})))
            writer.write_pending({"generated_at": now, "events": events, "stats": stats})
        # after pending.json: a crash in between repeats events, never loses them
        save(writer, new_seen, new_observed)
        if not events:
            writer.write_pending(None)
        if not agent_works:
            writer.write_processing(None)  # its events are in pending.json now
    if not events:
        print("nothing to do")
        return 1
    if agent_works:
        print(f"busy: an agent began while this run read; {len(events)} events wait in {state.pending} for a later run")
        return 1
    print(f"pending: {len(events)} events -> {state.pending}")
    return 0


def occurrence(previous, new_keys, key):
    """The drift's occurrence in seen.json: the one it has, or a new one for a new drift. A drift reported again after
    actions ignore is a new occurrence, so an answer the owner gave before it was ignored does not answer the new ask."""
    if key in new_keys:
        return uuid.uuid4().hex
    return (previous.get(key) or {}).get("occurrence") or uuid.uuid4().hex


def save(writer, seen, observed):
    """seen.json before observed.json. A run that dies in between leaves the drift it reported in seen with the
    statuses of the run before, so the next run neither reports it again nor decides its cause from a status that
    already shows the drift."""
    writer.write_seen(seen)
    writer.write_observed(observed)


def record_stop(state, stop):
    with state_writer.locked(state) as writer:
        previous = harvest.read_json(state.stop) or {}
        same = previous.get("code") == stop.code and previous.get("message") == stop.message
        writer.write_stop({"code": stop.code, "kind": stop.kind, "message": stop.message,
                           "since": previous["since"] if same else harvest.now_iso(),
                           "reported": bool(previous.get("reported")) if same else False})


def main(argv):
    home, rest = harvest.home_arg(argv)
    config = None
    if rest[:1] == ["--dry-run"] and rest[1:2] == ["--config"] and len(rest) == 3:
        rest, config = rest[:1], os.path.abspath(rest[2])  # only a dry run: ledger.py reads config/automations/harvest.yaml
    modes = {(): LIVE, ("--dry-run",): DRY_RUN, ("--shadow",): SHADOW}
    mode = modes.get(tuple(rest))
    if mode is None:
        return harvest.usage_exit("usage: precheck.py [--home DIR] [--dry-run [--config FILE] | --shadow]")
    try:
        with contextlib.ExitStack() as run_lock:
            return run_and_record(home, config, mode, run_lock)
    except state_writer.LockBusy as e:  # as a run that died here: the next one settles what this one sent
        print(f"busy: {e}")
        return 1


def run_and_record(home, config, mode, run_lock):
    """The exit code of the run, which holds precheck.lock on run_lock. A Stop of a live run is in stop.json, which goes
    away with the next one that has none."""
    state = harvest.State(os.path.join(home, harvest.DEFAULT_STATE_DIR))
    try:
        try:
            cfg = harvest.load_config(home, config)
        except harvest.ConfigError as e:
            raise reading.Stop("config", str(e)) from None
        state = harvest.State(cfg.state_dir)
        if mode != DRY_RUN:
            try:
                run_lock.enter_context(state_writer.one_precheck(state))
            except state_writer.LockBusy:
                print("busy: another precheck run holds the state lock")
                return 1
        try:
            code = run(home, cfg, state, mode)
        except (reading.Stop, state_writer.LockBusy):
            raise
        except Exception as e:  # a corrupt state file or a malformed adapter answer: tell the owner
            import traceback  # slow to load, and only an error needs it
            traceback.print_exc()
            raise reading.Stop("internal", f"{type(e).__name__}: {e}") from None
    except reading.Stop as e:
        line = f"stopped ({e.code} {e.kind}): {e.message}"
        print(line)
        print(line, file=sys.stderr)
        if mode == LIVE:
            record_stop(state, e)
        return e.code
    if mode == LIVE:
        try:
            with state_writer.locked(state) as writer:
                writer.write_stop(None)
        except state_writer.LockBusy as e:  # the events are saved, and must wake the agent
            print(f"stop.json stays as it is: {e}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
