"""A stand-in for the jobs.py of a station, which answers what the world says."""
import json
import os
import sys

import fake_world

NAME = os.path.basename(os.path.dirname(os.path.abspath(__file__)))


def act(world, command, args):
    station = world["stations"][NAME]
    if station.get("broken"):
        return None
    if command == "retry":
        found = [s for s in station["stuck"] if s["id"] == args[0]]
        if not found:
            return ""
        station["stuck"].remove(found[0])
        world["writes"].append(f"{NAME} retry {args[0]}")
        return "retried"
    return json.dumps({k: station[k] for k in ("max_workers", "jobs", "stuck") if k in station})


said = fake_world.answered(os.environ["WORLD"], f"{NAME} {' '.join(sys.argv[3:])}", lambda world: act(world, sys.argv[3], sys.argv[4:]))
if said is None:
    sys.exit("the state is broken")
if not said:
    sys.exit(3)
print(said)
