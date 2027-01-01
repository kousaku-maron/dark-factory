#!/usr/bin/env python3
"""Finds work without running a model: new tasks on the owner's tickets (or, with source: github in
the config, new issues of the repository), labels to give, bundles to route or start, and PRs that landed or closed.
Writes <state>/state.json and <state>/pending.json.

    precheck.py [--home DIR] [--agent ID]   detect changes and write pending.json when there is work
    precheck.py [--home DIR] --baseline     record every ticket there now, with its issues, as never to be worked
                                            (source: notion only; one that reads GitHub starts with every open issue)

A queued bundle with a free slot wakes an agent only when this machine has room for one more worker
(machine_gate.py, which writes in a folder of its own under /tmp). When only the turn of another worker is in the way,
it wakes one too, and `state.py next` waits for that turn.

Exit codes: 0 wrote pending.json (or recorded the baseline); 1 nothing to do or busy; 2 usage;
10 config, 11 account, 12 schema, 13 adapter, connector, or gh, 14 no baseline yet, 15 Jev enabled with no
API key, 16 the data source has no last_edited_time property. A stop (10 and up) is printed as
`stopped (<code> <kind>): <message>` and written to <state>/stop.json.
"""
import copy
import sys

import aerosmith
import machine_gate
import notion_source
import routing
import state_files
import state_writer
import survey
import work_ledger
from stops import Stop


def baseline(home, cfg, state, saved, edited, now):
    ledger = copy.deepcopy(saved) or work_ledger.empty_ledger(cfg.source)
    count = notion_source.record_baseline(home, cfg, ledger, edited, now)
    with state_writer.locked(state) as writer:
        if survey.overtaken(state, saved):
            return 1
        writer.write_ledger(ledger)
    print(f"baseline: recorded {count} tickets; only tickets and issues that appear from now on are worked")
    return 0


def run(home, cfg, state, take_baseline=False, agent=None):
    """Returns 0 or 1, or raises Stop."""
    if take_baseline:
        if cfg.source == aerosmith.GITHUB:
            raise Stop("config", "source: github takes no baseline; run `precheck.py` without --baseline")
        edited = notion_source.check_connection(home, cfg)
    else:
        setup = survey.check_setup(home, cfg, agent)
    with state_writer.locked(state):
        if take_baseline:
            saved = work_ledger.read_ledger(state)
            if saved is not None:
                survey.check_source(cfg, saved)
        else:
            saved = survey.saved_ledger(cfg, state)
        is_busy = survey.busy(state)
    if is_busy:
        print("busy: a run is in progress or about to start")
        return 1
    now = state_files.now_iso()
    if take_baseline:
        return baseline(home, cfg, state, saved, edited, now)
    # What is found here goes to an agent at once, so nothing of it rests on an earlier read.
    ledger, changed, events, given_up = survey.survey(home, cfg, setup, saved, now, anew=True)

    triage, idle = survey.triage_view(ledger), survey.idle_view(ledger)
    route = [p["goal"] for p in routing.route_plans(cfg, ledger) if p["to"] not in routing.QUIET_ROUTES]
    running = len(work_ledger.bundles(ledger, (work_ledger.RUNNING,)))
    queued = len(work_ledger.bundles(ledger, (work_ledger.QUEUED,)))
    startable = min(len(routing.startable_bundles(ledger)), max(0, cfg.max_parallel_workers - running))
    if startable:
        gate = machine_gate.ask_for_worker(machine_gate.RESERVE, cfg.state_dir, idle=not running)
        if not (gate.start or gate.soon):  # state.py next waits until it is its turn
            print(f"{queued} queued bundles stay in the queue: {gate}")
            startable = 0
    with state_writer.locked(state) as writer:
        if survey.overtaken(state, saved):
            return 1
        changed = survey.untold(state, ledger, "changed") + changed
        events = survey.untold(state, ledger, "events") + events
        survey.keep_untold(ledger, [], [], now)  # pending.json has them now
        wakes = bool(triage or route or changed or events or idle or startable)
        writer.write_ledger(ledger)
        writer.write_pending(survey.batch(cfg, ledger, now, setup.worker_launch, triage=triage, route=route,
                                          changed=changed, events=events, idle=idle, startable=startable)
                             if wakes else None)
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


def main(argv):
    home, rest = aerosmith.home_arg(argv)
    agent, rest = aerosmith.agent_arg(rest)
    take_baseline = rest == ["--baseline"]
    if rest and not take_baseline:
        return aerosmith.usage_exit("usage: precheck.py [--home DIR] [--baseline] [--agent ID]")
    try:
        return survey.recorded(home, lambda cfg, state: run(home, cfg, state, take_baseline, agent=agent))
    except Stop as e:
        return e.code
    except state_writer.LockBusy as e:
        print(f"busy: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
