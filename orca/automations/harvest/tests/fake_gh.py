#!/usr/bin/env python3
"""A fake `gh` for the tests: answers `gh api graphql -f query=... [-f alias=search]` from a JSON fixture.

    FAKE_GH_FIXTURE=fixture.json FAKE_GH_LOG=calls.jsonl gh api graphql -f query=...

The fixture holds "repos" (repositories that exist), "items" (Issue and PullRequest nodes in GraphQL shape),
"hidden" (item keys no search returns), "cost" (rateLimit cost per call), "issue_count" (the issueCount every
search reports, instead of its real count), "no_end_cursor" (true: pages give no endCursor), and "fail" ({"exit", "stdout"?, "stderr"?}, returned for every call).
A search honors repo:, is:issue/is:pr, and is:open/is:closed only, and pages by `first` and `after`.
For github_adapter.py, "viewer" is the login gh is logged in with (default alice), an issue may hold "updatedAt", "comments"
({"viewerDidAuthor", "body"}), and "events", its timeline ({"__typename", "createdAt", "stateReason"?, "actor"}), of which a
query gets those from its `since` on. "then_items" takes the place of "items" once a search for issues is answered, as when
something happens on GitHub between two reads of one run. A mutation changes nothing in the fixture; a test that wants the issue closed says so.
Each call is appended to the log as {"searches", "afters", "numbers", "parents"}, a mutation as {"mutation", "input"}.
"""
import datetime
import json
import os
import re
import sys

REPO_FIELD = re.compile(r'(\w+): repository\(owner: ("[^"]*"), name: ("[^"]*")\) \{ (\w+)(?:\(([^)]*)\))?')


def issue_node(node, query):
    """An issue with what every one has, and the events of its timeline since the time the query names."""
    if node is None or node["__typename"] != "Issue":
        return node
    since = re.search(r'timelineItems\(last: \d+, since: "([^"]+)"', query)
    events = [e for e in node.get("events", ()) if since and when(e["createdAt"]) >= when(since.group(1))]
    return {"updatedAt": "", **node, "id": key(node), "timelineItems": {"nodes": events},
            "comments": {"nodes": node.get("comments", [])}}


def when(stamp):
    return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def key(node):
    return f"{node['repository']['nameWithOwner']}#{node['number']}"


def matches(node, q):
    kind = "PullRequest" if "is:pr" in q else "Issue"
    want_open = "is:open" in q if re.search("is:(open|closed)", q) else None
    return (node["repository"]["nameWithOwner"] in re.findall(r"repo:(\S+)", q) and node["__typename"] == kind
            and (want_open is None or (node["state"] == "OPEN") == want_open))


def main(argv):
    with open(os.environ["FAKE_GH_FIXTURE"], encoding="utf-8") as f:
        fx = json.load(f)
    fields = dict(argv[i + 1].split("=", 1) for i in range(len(argv) - 1) if argv[i] == "-f")
    query = fields.pop("query", "")
    if query.startswith("mutation"):
        sent = json.loads(re.sub(r"(\w+):", r'"\1":', re.search(r"input: (\{[^}]*\})", query).group(1))
                          .replace("$id", json.dumps(fields.get("id"))).replace("$body", json.dumps(fields.get("body")))
                          .replace("COMPLETED", '"COMPLETED"').replace("NOT_PLANNED", '"NOT_PLANNED"'))
        with open(os.environ["FAKE_GH_LOG"], "a", encoding="utf-8") as f:
            f.write(json.dumps({"mutation": re.search(r"\{ (\w+)", query).group(1), "input": sent}) + "\n")
        refused = fx.get("fail_mutation")
        print(json.dumps({"errors": [{"message": refused}]} if refused else {"data": {"done": True}}))
        return 1 if refused else 0
    numbers, parents = [], []
    data, errors = {}, []
    for alias, owner, name, what, args in REPO_FIELD.findall(query):
        repo = f"{json.loads(owner)}/{json.loads(name)}"
        if repo not in fx.get("repos", []):
            data[alias] = None
            errors.append({"type": "NOT_FOUND", "path": [alias], "message": f"Could not resolve to a Repository {repo}"})
        elif what == "nameWithOwner":
            data[alias] = {"nameWithOwner": repo}
        elif what == "issueOrPullRequest":
            n = int(re.search(r"number: (\d+)", args).group(1))
            numbers.append(f"{repo}#{n}")
            node = next((i for i in fx.get("items", []) if key(i) == f"{repo}#{n}"), None)
            data[alias] = {"issueOrPullRequest": issue_node(node, query)}
            if node is None:
                errors.append({"type": "NOT_FOUND", "path": [alias, "issueOrPullRequest"], "message": "not found"})
        elif what == "issues":
            since = when(json.loads(re.search(r'since: ("[^"]*")', query).group(1)))
            nodes = [issue_node(i, query) for i in fx.get("items", []) if i["__typename"] == "Issue"
                     and i["repository"]["nameWithOwner"] == repo]
            data[alias] = {"issues": {"pageInfo": {"hasNextPage": False},
                                      "nodes": [i for i in nodes if not i["updatedAt"] or when(i["updatedAt"]) >= since]}}
        elif what == "pullRequests":
            head = json.loads(re.search(r'headRefName: ("[^"]*")', args).group(1))
            parents.append(f"{repo}:{head}")
            data[alias] = {"pullRequests": {"nodes": [
                i for i in fx.get("items", []) if i["__typename"] == "PullRequest"
                and i["repository"]["nameWithOwner"] == repo and i.get("headRefName") == head]}}
    searches, afters = [], []
    for alias, var, first, after in re.findall(r"(\w+): search\(query: \$(\w+), type: ISSUE, first: (\d+)"
                                               r"(?:, after: \$(\w+))?\)", query):
        q = fields[var]
        searches.append(q)
        start = int(fields[after]) if after else 0
        afters.append(start)
        nodes = [issue_node(n, query) for n in fx.get("items", []) if matches(n, q) and key(n) not in fx.get("hidden", [])]
        end = start + int(first)
        data[alias] = {"issueCount": fx.get("issue_count", len(nodes)), "nodes": nodes[start:end],
                       "pageInfo": {"hasNextPage": end < len(nodes),
                                    "endCursor": None if fx.get("no_end_cursor") else str(end)}}
    if "viewer" in query:
        data["viewer"] = {"login": fx.get("viewer", "alice")}
    if "rateLimit" in query:
        data["rateLimit"] = {"cost": fx.get("cost", 1)}
    with open(os.environ["FAKE_GH_LOG"], "a", encoding="utf-8") as f:
        f.write(json.dumps({"searches": searches, "afters": afters, "numbers": numbers, "parents": parents}) + "\n")
    if argv[:2] != ["api", "graphql"]:
        print(f"fake gh: unsupported {argv}", file=sys.stderr)
        return 1
    fail = fx.get("fail")
    if fail:
        sys.stdout.write(fail.get("stdout", ""))
        sys.stderr.write(fail.get("stderr", ""))
        return fail["exit"]
    print(json.dumps({"data": data, **({"errors": errors} if errors else {})}))
    if errors:
        print("gh: GraphQL error", file=sys.stderr)
        return 1
    if "then_items" in fx and any("is:issue" in q for q in searches):
        fx["items"] = fx.pop("then_items")
        with open(os.environ["FAKE_GH_FIXTURE"], "w", encoding="utf-8") as f:
            json.dump(fx, f)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
