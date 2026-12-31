"""What the fake gh and the fake orca of these tests share: one JSON file, $FAKE_WORLD, with all that GitHub and Orca know.

    {"prs": {"o/r#41": {the GraphQL fields of the PR, and "checks": [context nodes]}}, "items": {"1": {"item", "events"}},
     "calls": [argv], "die": {"at": "orca set", "when": "before" | "after"}, "fail": {"orca set": "why"}, "push": "<sha>",
     "wait_meanwhile": "<words>"}

`die` kills the process that called, before or after the call took effect, once. `push` is a commit that lands right after
GitHub answered a read of one PR, and `wait_meanwhile` is what the owner then writes on item 1.
"""
import contextlib
import fcntl
import json
import os
import signal

PATH = os.environ.get("FAKE_WORLD", "")


@contextlib.contextmanager
def world(path=PATH):
    with open(f"{path}.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with open(path, encoding="utf-8") as f:
            w = json.load(f)
        yield w
        with open(path, "w", encoding="utf-8") as f:
            json.dump(w, f, ensure_ascii=False)


def called(argv, what, act):
    """Runs act(world), with the death or failure that the test asked for at this call. Returns what act returns."""
    with world() as w:
        w["calls"].append(argv)
        die = w.get("die") if (w.get("die") or {}).get("at") == what else None
        if die:
            w["die"] = None
        failure = (w.get("fail") or {}).get(what)
        done = act(w) if not failure and (die or {}).get("when") != "before" else None
    if die:
        os.kill(os.getppid(), signal.SIGKILL)
        os._exit(1)
    if failure:
        raise SystemExit(failure)
    return done
