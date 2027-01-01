"""The world that the stand-ins for gh, orca, and the stations share: one JSON file, changed under a lock."""
import contextlib
import fcntl
import json
import os
import signal
import subprocess
import sys


@contextlib.contextmanager
def changing(path):
    with open(path + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with open(path) as file:
            world = json.load(file)
        yield world
        with open(path + ".new", "w") as file:
            json.dump(world, file, ensure_ascii=False)
        os.replace(path + ".new", path)


def add_event(world, item, actor, text, **data):
    events = world["items"][str(item)]["events"]
    events.append({"id": f"e{len(events) + 1}", "kind": "commented", "actor": {"kind": actor}, "data": {"text": text, **data}})


def close_item(world, item, actor):
    entry = world["items"][str(item)]
    entry["events"].append({"id": f"e{len(entry['events']) + 1}", "kind": "status", "actor": {"kind": actor},
                            "data": {"from": entry["item"]["status"], "to": "done"}})
    entry["item"].update(status="done", closedAt=1)


def answered(path, call, act):
    """What act(world) returns for this call. A hook of the world whose words are all in the call happens once, after it."""
    with changing(path) as world:
        world["calls"].append(call)
        said = act(world)
        hook = next((h for h in world["hooks"] if all(word in call for word in h["at"])), None)
        if hook:
            world["hooks"].remove(hook)
            if "owner_says" in hook:
                add_event(world, 1, "owner", hook["owner_says"])
            if "owner_closes" in hook:
                close_item(world, hook["owner_closes"], "owner")
            if "changes" in hook:
                kind, number, fields = hook["changes"]
                next(x for x in world["github"]["repository"][kind] if x["number"] == number).update(fields)
    if hook and "runs" in hook:
        subprocess.run(hook["runs"], check=True)
    if hook and hook.get("kill"):
        os.kill(os.getppid(), signal.SIGKILL)
        sys.exit(1)
    return said
