"""What the commands of state.py share: how they print, and how they find the task and the bundle an argument names. Python
standard library only.
"""
import json
import sys


def emit(data):
    print(json.dumps(data, ensure_ascii=False))
    return 0


def fail(message):
    print(message, file=sys.stderr)
    return 1


def task_of(ledger, raw):
    """(id, task) or raises SystemExit."""
    for key in (raw, raw.lower()):
        if key in ledger["tasks"]:
            return key, ledger["tasks"][key]
    raise SystemExit(fail(f"{raw} is not a task (state.py show lists them)"))


def bundle_of(ledger, bid, *states):
    b = ledger["bundles"].get(bid)
    if b is None:
        raise SystemExit(fail(f"{bid} is not a bundle"))
    if states and b["state"] not in states:
        raise SystemExit(fail(f"{bid} is {b['state']}, not {' or '.join(states)}"))
    return b
