#!/usr/bin/env python3
"""The run state of harvest, for the Automation agent.

    state.py [--home DIR] claim                    pending.json -> processing.json, printed
    state.py [--home DIR] release <generated_at>   deletes the processing.json that claim printed with this
                                                   generated_at; exit 1 when another claim replaced it
    state.py [--home DIR] ack-stop                 the owner has been told about stop.json
    state.py [--home DIR] unreported-stop          exit 0 when stop.json is not reported yet
    state.py [--home DIR] show
"""
import json
import os
import sys

import harvest
import state_writer

USAGE = __doc__.split("\n\n", 1)[1]


def claim(state):
    with state_writer.locked(state) as writer:
        try:
            writer.claim_pending()
        except FileNotFoundError:
            print("nothing pending", file=sys.stderr)
            return 1
        with open(state.processing, encoding="utf-8") as f:
            events = f.read()
    sys.stdout.write(events)
    return 0


def release(state, generated_at):
    """An agent that works for over an hour counts as dead, and its events go to the next one. When it ends after all,
    processing.json is not its own."""
    with state_writer.locked(state) as writer:
        processing = harvest.read_json(state.processing)
        if processing and processing.get("generated_at") != generated_at:
            print("processing.json holds the events of another claim; nothing was deleted", file=sys.stderr)
            return 1
        writer.write_processing(None)
    return 0


def ack_stop(state):
    with state_writer.locked(state) as writer:
        stop = harvest.read_json(state.stop)
        if not stop:
            print("no stop to acknowledge")
            return 0
        writer.write_stop(dict(stop, reported=True))
    print(f"acknowledged: {stop.get('message')}")
    return 0


def main(argv):
    try:
        return run_command(argv)
    except state_writer.LockBusy as e:
        print(f"nothing was changed: {e}", file=sys.stderr)
        return 1


def run_command(argv):
    home, rest = harvest.home_arg(argv)
    state = harvest.State(harvest.resolve_state_dir(home))
    if rest == ["claim"]:
        return claim(state)
    if rest[:1] == ["release"] and len(rest) == 2:
        return release(state, rest[1])
    if rest == ["ack-stop"]:
        return ack_stop(state)
    if rest == ["unreported-stop"]:
        stop = harvest.read_json(state.stop)
        return 0 if stop and not stop.get("reported") else 1
    if rest == ["show"]:
        print(json.dumps({name: harvest.read_json(getattr(state, name.replace("-", "_")))
                          for name in ("pending", "processing", "stop", "last-run")}, ensure_ascii=False, indent=2))
        return 0
    return harvest.usage_exit(USAGE)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
