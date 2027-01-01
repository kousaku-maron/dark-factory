#!/usr/bin/env python3
"""A fake `orca` for the tests, first on PATH: `orca orchestration worker-show --dispatch <id> --json`, and the items of
orca/lib/tests/fake_items.py.

$FAKE_ORCA names a JSON file {"<dispatch>": {"state", "stage", "liveness"}}. An id it lacks was never known. Without the
file, Orca is not running. Each call is appended to <file>.log. A call while someone holds $FAKE_ORCA_LOCK fails: an agent
or a worker waits for that lock.
"""
import fcntl
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "..", "lib", "tests"))
import fake_items  # noqa: E402


def main(argv):
    if argv[:2] == ["bot", "item"]:
        return fake_items.answer(argv)
    path = os.environ["FAKE_ORCA"]
    with open(f"{path}.log", "a", encoding="utf-8") as f:
        f.write(json.dumps(argv) + "\n")
    with open(os.environ["FAKE_ORCA_LOCK"], "a", encoding="utf-8") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("fake orca: called while state.lock is held", file=sys.stderr)
            return 3
    if argv[:3] != ["orchestration", "worker-show", "--dispatch"] or argv[4:] != ["--json"]:
        print(f"fake orca: unsupported {argv}", file=sys.stderr)
        return 2
    if not os.path.exists(path):
        print("Orca is not running", file=sys.stderr)
        return 1
    with open(path, encoding="utf-8") as f:
        worker = json.load(f).get(argv[3])
    if worker is None:
        print(json.dumps({"ok": False, "error": {"code": "dispatch_not_found"}}))
        return 1
    print(json.dumps({"ok": True, "result": {"dispatchId": argv[3], **worker}}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
