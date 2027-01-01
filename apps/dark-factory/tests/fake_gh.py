#!/usr/bin/env python3
"""A stand-in for gh that answers as the real one does after --jq. What it says of workflows and of the list of issues is as
GitHub says it, and goes through the filter of the call."""
import json
import os
import re
import subprocess
import sys
import urllib.parse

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


def filtered(argv, *pages):
    """What gh prints of these pages. Without --paginate it asks for one."""
    assert len(pages) == 1 or "--paginate" in argv, argv
    return "".join(subprocess.run(["jq", "-r", "-c", argv[argv.index("--jq") + 1]], input=json.dumps(page), capture_output=True,
                                  text=True, check=True).stdout for page in pages).strip()


def halves(key, rows):
    """Two pages, so that a call that reads only the first one shows."""
    return [{key: rows[:1]}, {key: rows[1:]}]


def actions(world, path, argv):
    given = dict(a.split("=", 1) for a in argv if re.match(r"(branch|per_page|status)=", a))
    workflows = world["workflows"]
    if path == "workflows":
        return filtered(argv, *halves("workflows", workflows))
    kind, number, *rest_of = path.split("/")
    if kind == "workflows":
        runs = next(w["runs"] for w in workflows if w["id"] == int(number))
        runs = sorted((r for r in runs if r["head_branch"] == given["branch"]), key=lambda r: -r["id"])
        runs = [r for r in runs if given.get("status") in (None, r["status"], r["conclusion"])]
        return filtered(argv, {"workflow_runs": runs[:int(given["per_page"])]})
    run = next((r for w in workflows for r in w["runs"] if r["id"] == int(number)), None)
    if not run:
        raise Error("Not Found (HTTP 404)")
    return filtered(argv, *halves("jobs", run["jobs"])) if rest_of else filtered(argv, run)


def rest(world, argv):
    url = next(a for a in argv if a.startswith("repos/") or a == "user")
    method, path = argv[argv.index("--method") + 1], urllib.parse.urlsplit(url).path
    if path == "user":
        return filtered(argv, {"login": "owner"})
    if path == f"repos/{REPOSITORY}":
        return filtered(argv, {"full_name": REPOSITORY, "default_branch": "main", "has_issues": world["has_issues"]})
    if method == "GET" and path.startswith(f"repos/{REPOSITORY}/actions/"):
        return actions(world, path[len(f"repos/{REPOSITORY}/actions/"):], argv)
    if path == f"repos/{REPOSITORY}/issues":
        if method == "GET":
            asked = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
            size, page = int(asked["per_page"]), int(asked["page"])
            changed = [i for i in world["open_issues"] if i["updated_at"] >= asked["since"]]
            return filtered(argv, changed[size * (page - 1):size * page])
        given = dict(a.split("=", 1) for a in argv if re.match(r"(title|body|assignees\[\])=", a))
        world["writes"].append(f"POST {path} title={given['title']} assignees[]={given['assignees[]']}")
        world["open_issues"].append({"user": {"type": "User"}, "author_association": "OWNER", "body": given["body"], "updated_at": "9999"})
        return "{}"
    kind, number, *_ = path[len(f"repos/{REPOSITORY}/"):].replace("actions/runs", "runs").split("/")
    if method == "GET":
        return world["issues"][number]
    world["writes"].append(" ".join([method, path, *(a for a in argv if "=" in a)]))
    if kind == "runs":
        for run in (r for w in world["workflows"] for r in w["runs"] if r["id"] == int(number)):
            run.update(status="queued", conclusion=None)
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
    # What reads GitHub for the stations asks at any time, and no test here is about it. test-github-read.sh tests it.
    if any("rateLimit" in a for a in argv):
        about = [{"viewer": "owner", "default_branch": "main", "visibility": "PRIVATE"}] if "viewer {" in " ".join(argv) else []
        return print(json.dumps({"cost": 1, "page": {"more": False}, "nodes": about}))
    try:
        print(fake_world.answered(os.environ["WORLD"], "gh " + " ".join(argv), lambda world: act(world, argv)))
    except Error as e:
        sys.exit(f"gh: {e}")


if __name__ == "__main__":
    main(sys.argv[1:])
