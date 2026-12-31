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
import json
import os
import sys

import detection
import harvest
import normalized
import reading
import state_writer
from detection import DRY_RUN, LIVE, SHADOW


def run(home, cfg, state, mode):
    """Returns 0 or 1, or raises Stop."""
    seen = harvest.read_json(state.seen)
    detection.check_mode(state, seen, mode)
    if mode == LIVE:
        with state_writer.locked(state):
            is_busy, told = detection.waiting(state)
        if is_busy:
            print("busy: a run is in progress or about to start")
            return 1
    else:
        told = detection.events_in(state.pending) + detection.events_in(state.untold)
    result = detection.detect(home, cfg, state, mode, seen, told)
    if mode == DRY_RUN:
        return print_dry_run(result)

    with state_writer.locked(state) as writer:
        writer.write_last_run(result.last_run)
        # an agent may have claimed, started a hook, or finished since this run looked
        agent_works, stale = detection.waiting(state) if mode == LIVE else (False, [])
        if mode == LIVE and seen is None and not agent_works:
            writer.write_processing(None)  # a baseline tells nothing again
        if mode == SHADOW and (seen is not None or result.found["complete"]):
            links = result.found["links"]
            writer.write_snapshot(normalized.text(links, result.drifts, result.last_run))
            detection.save(state, writer, result)
            print(f"shadow: {len(links)} links, {len(result.drifts)} drifts, {len(result.events)} events "
                  f"-> {state.snapshot}")
            return 1
        if seen is None:
            detection.save_baseline(state, writer, result)
            return 1

        events = detection.told_again(stale, result.events)
        detection.save(state, writer, result, events, lambda told: writer.write_pending(
            {"generated_at": result.now, "events": told, "stats": result.stats}))
        if not events:
            writer.write_pending(None)
        writer.write_untold(None)  # its events are in pending.json now
        if not agent_works:
            writer.write_processing(None)  # and so are these
    if not events:
        print("nothing to do")
        return 1
    if agent_works:
        print(f"busy: an agent began while this run read; {len(events)} events wait in {state.pending} for a later run")
        return 1
    print(f"pending: {len(events)} events -> {state.pending}")
    return 0


def print_dry_run(result):
    for d in result.drifts:
        print(f"drift {'new ' if d in result.new else 'seen'} {d.key}")
    for ev in result.events:
        kind = ev["kind"]
        print(f"hook {kind.split('_', 1)[1]} {ev['run']}" if kind in ("hook_due", "hook_outdated")
              else f"event {ev['action']} {ev['key']}")
    for key, fix in sorted(result.fixes.items()):
        if fix.write:
            print(f"write {key} -> {fix.set_to!r} ({fix.cause})")
    for tid, pairs in sorted(result.appends.items()):
        print(f"append {tid} {' '.join(url for _, url in pairs)}")
    print("stats " + json.dumps(result.last_run))
    return 0 if result.events else 1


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
        return detection.recorded(home, config, mode, lambda cfg, state: run(home, cfg, state, mode))
    except reading.Stop as e:
        return e.code
    except state_writer.LockBusy as e:  # as a run that died here: the next one settles what this one sent
        print(f"busy: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
