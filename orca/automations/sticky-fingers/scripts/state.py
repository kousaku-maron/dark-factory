#!/usr/bin/env python3
"""The jobs that the agent of sticky-fingers was given.

    state.py [--home DIR] claim                    pending.json -> processing.json, printed; exit 1 without a pending.json,
                                                   and while another agent holds processing.json
    state.py [--home DIR] release <generated_at>   deletes the processing.json that claim printed with this generated_at;
                                                   exit 1 when it belongs to another claim by now
    state.py [--home DIR] ack-stop <since> <item>  the owner has been told about the stop.json with this since, on the Orca
                                                   item with this number; exit 1 when it is about another stop by now
    state.py [--home DIR] unreported-stop          exit 0 when stop.json is not reported yet
    state.py [--home DIR] remind                   tells the owner again of stop.json, on the same Orca item, when they
                                                   were told a day ago or more
    state.py [--home DIR] show
"""
import json
import os
import sys

import state_writer
import sticky_fingers
from sticky_fingers import read_json

import reminders

USAGE = __doc__.split("\n\n", 1)[1]


def claim(state):
    with state_writer.locked(state) as writer:
        if not os.path.exists(state.pending):
            return "nothing is pending"
        if os.path.exists(state.processing):
            return "processing.json holds the jobs of another claim; nothing was claimed"
        writer.claim_pending()
        print(json.dumps(read_json(state.processing), ensure_ascii=False, indent=2))


def release(state, generated_at):
    """An agent that works for over an hour counts as dead, and its jobs may go to the next one."""
    with state_writer.locked(state) as writer:
        if (read_json(state.processing) or {}).get("generated_at", generated_at) != generated_at:
            return "processing.json holds the jobs of another claim; nothing was deleted"
        writer.write_processing(None)


def ack_stop(state, since, item):
    with state_writer.locked(state) as writer:
        stop = read_json(state.stop)
        if stop and stop["since"] != since:
            return f"stop.json is about another stop, since {stop['since']}: {stop['message']}; nothing was acknowledged"
        if stop:
            writer.write_stop(dict(stop, reported=True, told=reminders.told_on(item)))


def main(argv):
    home, rest = sticky_fingers.home_arg(argv)
    state = sticky_fingers.State(home)
    try:
        if rest == ["claim"]:
            wrong = claim(state)
        elif rest[:1] == ["release"] and len(rest) == 2:
            wrong = release(state, rest[1])
        elif rest[:1] == ["ack-stop"] and len(rest) == 3 and rest[2].isdigit():
            wrong = ack_stop(state, *rest[1:])
        elif rest == ["unreported-stop"]:
            return 0 if (read_json(state.stop) or {}).get("reported") is False else 1
        elif rest == ["remind"]:
            return reminders.Reminders(state, state_writer.locked, ("stop",)).send()
        elif rest == ["show"]:
            print(json.dumps({name: read_json(getattr(state, name)) for name in ("ledger", "pending", "processing", "stop")},
                             ensure_ascii=False, indent=2))
            return 0
        else:
            print(USAGE, file=sys.stderr)
            return 2
    except state_writer.LockBusy as e:
        wrong = f"nothing was changed: {e}"
    if wrong:
        print(wrong, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
