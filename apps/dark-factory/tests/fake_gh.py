#!/usr/bin/env python3
"""A stand-in for gh that answers as the real one does after --jq."""
import json
import os
import re
import sys

import fake_world

REPOSITORY = "OWNER/my-app"
PAGE = 2


class Error(Exception):
    pass


def paged(nodes, argv):
    start = next((int(a[len("after="):]) for a in argv if a.startswith("after=")), 0)
    more = start + PAGE < len(nodes)
    return {"page": {"more": more, "cursor": str(start + PAGE) if more else None}, "nodes": nodes[start:start + PAGE]}


def graphql(world, argv):
    query = next(a for a in argv if a.startswith("query="))
    pulls = {n: {k: v for k, v in p.items() if k != "checks"} for n, p in world["pulls"].items()}
    if "pullRequests(states: OPEN" in query:
        return json.dumps(paged([p for p in pulls.values() if p["state"] == "OPEN"], argv))
    if "pullRequest(number:" in query:
        return json.dumps(pulls[next(a for a in argv if a.startswith("number="))[len("number="):]])
    sha = re.search(r'object\(oid: "(\w+)"\)', query)[1]
    checks = next(p["checks"] for p in world["pulls"].values() if p["sha"] == sha)
    return json.dumps(paged(checks, argv)) if checks else "null"


def rest(world, argv):
    method, path = argv[argv.index("--method") + 1], argv[argv.index("--method") + 2]
    if path == f"repos/{REPOSITORY}":
        return REPOSITORY
    kind, number, *_ = path[len(f"repos/{REPOSITORY}/"):].replace("actions/runs", "runs").split("/")
    if method == "GET":
        return world["issues"][number]
    world["writes"].append(" ".join([method, path, *(a for a in argv if "=" in a)]))
    if kind == "runs":
        for pull in world["pulls"].values():
            for check in pull["checks"]:
                if check["suite"]["run"]["id"] == int(number):
                    check.update(status="QUEUED", conclusion=None)
    elif kind == "pulls":
        world["pulls"][number]["state"] = "CLOSED"
    else:
        world["issues"][number] = "closed"
    return "{}"


def act(world, argv):
    for failure in world["gh_fails"]:
        if all(word in " ".join(argv) for word in failure["at"]):
            raise Error(failure["says"])
    return graphql(world, argv) if argv[:2] == ["api", "graphql"] else rest(world, argv)


def main(argv):
    try:
        print(fake_world.answered(os.environ["WORLD"], "gh " + " ".join(argv), lambda world: act(world, argv)))
    except Error as e:
        sys.exit(f"gh: {e}")


if __name__ == "__main__":
    main(sys.argv[1:])
