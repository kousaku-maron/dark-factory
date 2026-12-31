#!/usr/bin/env python3
"""A fake `gh` for the tests, first on PATH: the GraphQL reads of github.py, and the merge of a PR."""
import json
import re
import sys

import fake_world

MERGEABLE = ("CLEAN", "UNSTABLE", "HAS_HOOKS")


def read(w, query):
    data = {}
    for alias, owner, name, after in re.findall(
            r'(r\d+): repository\(owner: "([^"]+)", name: "([^"]+)"\) \{ pullRequests\(states: OPEN, first: \d+(?:, after: "(\d+)")?\)',
            query):
        prs = [pr for key, pr in w["prs"].items() if key.startswith(f"{owner}/{name}#") and pr["state"] == "OPEN"]
        start, size = int(after or 0), w.get("page", 50)
        data[alias] = {"pullRequests": {"nodes": prs[start:start + size], "pageInfo": {
            "hasNextPage": start + size < len(prs), "endCursor": str(start + size)}}}
    if data:
        return data
    owner, name = re.search(r'repository\(owner: "([^"]+)", name: "([^"]+)"\)', query).groups()
    if "object(oid:" in query:
        sha, number = re.search(r'oid: "(\w+)"', query)[1], re.search(r"isRequired\(pullRequestNumber: (\d+)\)", query)[1]
        pr = w["prs"][f"{owner}/{name}#{number}"]
        assert pr["headRefOid"] == sha
        return {"repository": {"object": {"statusCheckRollup": {"contexts": {
            "nodes": pr["checks"], "pageInfo": {"hasNextPage": False, "endCursor": None}}}}}}
    pr = w["prs"][f"{owner}/{name}#{re.search(r'pullRequest.number: (\d+)', query)[1]}"]
    if pr.get("computing"):  # GitHub answers the next reads once somebody asked
        pr["computing"] -= 1
        return {"repository": {"pullRequest": dict(pr, mergeable="UNKNOWN", mergeStateStatus="UNKNOWN")}}
    answer = {"repository": {"pullRequest": dict(pr)}}
    pr["headRefOid"] = w.pop("push", pr["headRefOid"])
    if "wait_meanwhile" in w:
        events = w["items"]["1"]["events"]
        events.append({"id": f"e{len(events) + 1}", "kind": "commented", "actor": {"kind": "owner"},
                       "data": {"text": w.pop("wait_meanwhile")}})
    return answer


def merge(w, path, fields):
    pr = w["prs"][re.fullmatch(r"repos/(.+)/pulls/(\d+)/merge", path).expand(r"\1#\2")]
    if fields["sha"] != pr["headRefOid"]:
        return "gh: Head branch was modified. Review and try the merge again. (HTTP 409)"
    if pr["state"] != "OPEN" or pr["mergeStateStatus"] not in MERGEABLE:
        return "gh: Pull Request is not mergeable (HTTP 405)"
    pr["state"] = "MERGED"
    w["merged"].append([pr["number"], fields["sha"], fields["merge_method"]])
    return "gh: the connection was closed" if w.pop("lose_answer", None) else None


def main(argv):
    if argv[:3] == ["api", "graphql", "-f"]:
        print(json.dumps({"data": fake_world.called(argv, "gh read", lambda w: read(w, argv[3].removeprefix("query=")))}))
        return 0
    if argv[:3] == ["api", "--method", "PUT"]:
        fields = dict(field.split("=", 1) for field in argv[5::2])
        refused = fake_world.called(argv, "gh merge", lambda w: merge(w, argv[3], fields))
        print(refused or "{}", file=sys.stderr if refused else sys.stdout)
        return 1 if refused else 0
    raise SystemExit(f"fake gh: unsupported {argv}")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
