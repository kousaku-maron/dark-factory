#!/usr/bin/env python3
"""A fake `gh` for the tests.

Supports:
  - `gh api graphql -f query=... [-f q=...]`, for the search, the next pages of the checks of a commit, and the rest
  - the same for the visibility of repositories (repo_visibility.py)
  - the same for the older comments, reviews, and threads of a PR (pr_search.complete_talk)
  - `gh api --method POST /repos/<owner>/<repo>/statuses/<sha> --input -`, which saves the status in the fixture
  - the same for a merged PR and the issues of its repository, newest first (suggestion_issues.py)
  - `gh api --method POST repos/<owner>/<repo>/issues -f title=... -f body=...`, which saves the issue in the fixture
  - the reads of one PR and of the statuses of one commit (orca/lib/tests/fake_pr_reads.py)
  - `gh pr checks <number> --repo <owner>/<repo> --json name,bucket,link`
  - `gh api repos/<owner>/<repo>/actions/runs/<run>/jobs?per_page=100`, and the POST that starts its failed jobs again
  - `gh api --method PUT /repos/<owner>/<repo>/pulls/<number>/artifacts/<identifier> --input -`
  - `gh api "/repos/<owner>/<repo>/pulls/<number>/artifacts?commit_oid=<sha>&per_page=100"`, which lists the artifacts
    the PUT calls in the log published and did not fail

    FAKE_GH_FIXTURE=fixture.json FAKE_GH_LOG=calls.jsonl gh api graphql -f query=... -f q=...

The fixture holds "viewer" (login), "repos" (the repositories that exist), "prs" (search nodes in GraphQL
shape, each with all its checks; an answer has at most 100 of them. The author terms of the search count for a node that
has an "author"), "closed" (the same for closed PRs, which the search does not find), "talk_page" (how many comments, reviews, and threads of a PR one answer has; without it all of them),
"no_older" (true: GitHub does not give the older ones), "older_after" (a file without which it does not give them), "refuse_statuses" ({"o/r": what gh prints when it does not write
a status there}), "gone" (heads GitHub no longer has), "omit" (PR keys the search leaves out), "issue_count", "states" ({"o/r#N": "OPEN"|"MERGED"|"CLOSED"}),
"teams" ({"org/team": [member logins]}; a team not listed does not exist), "visibility" ({"o/r": "PUBLIC"|...}; a repository not listed is PRIVATE), "merged" ({"o/r#N": the PR node that is read
once "states" has the PR closed, of which an answer has the fields that were asked for}), "issues" ({"o/r": [issue nodes]}), "issue_page" (how many issues one answer has),
"runs" ({"o/r/<run>": [jobs as REST gives them]}), "refuse_reruns" (what gh prints when it starts no run again),
"issue_post" ({"lands": whether the issue is there all the same, "exit", "stderr", "title"?: only for an issue with this title}, for the POST of an issue only), and "fail"
({"exit", "stdout"?, "stderr"?}, returned for every call), "fail_put" (the same, for PUT calls only), or "fail_visibility"
(the same, for the query for the visibility only). Each call is appended to the log. What replies.py reads and writes is in fake_reviews.py.
"""
import json
import os
import re
import sys

import fake_reviews

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "..", "lib", "tests"))
import fake_pr_reads  # noqa: E402

PAGE_SIZE = 100


def with_page(commit, start):
    """The commit with the page of its checks that begins at start."""
    rollup = commit.get("statusCheckRollup")
    if not rollup:
        return commit
    contexts, end = rollup["contexts"]["nodes"], start + PAGE_SIZE
    page = {"nodes": contexts[start:end], "pageInfo": {"hasNextPage": end < len(contexts), "endCursor": f"after-{end}"}}
    return {**commit, "statusCheckRollup": {"contexts": page}}


def first_page(node):
    return {**node, "commits": {"nodes": [{"commit": with_page(n["commit"], 0)} for n in node["commits"]["nodes"]]}}


def talk_page(connection, size, before=None):
    """The newest entries of the connection before that cursor, size of them."""
    entries = connection["nodes"][:None if before is None else int(before)]
    start = max(0, len(entries) - size)
    return {"nodes": entries[start:], "pageInfo": {"hasPreviousPage": start > 0, "startCursor": str(start)}}


def newest_talk(node, size):
    """The PR node with the newest page of all that was said on it."""
    threads = talk_page(node["reviewThreads"], size)
    threads["nodes"] = [{**t, "comments": talk_page(t["comments"], size)} for t in threads["nodes"]]
    return {**node, "reviewThreads": threads, **{name: talk_page(node[name], size) for name in ("comments", "reviews")}}


def older_talk(fx, query):
    """{alias: a node with one more page of a connection}"""
    nodes = {n["id"]: n for pr in fx["prs"] for n in (pr, *pr["reviewThreads"]["nodes"])}
    answer = {}
    for alias, node, name, before in re.findall(
            r'(older\d+): node\(id: "([^"]+)"\) \{ \.\.\. on \w+ \{ (\w+)\(last: \d+, before: "(\d+)"\)', query):
        page = talk_page(nodes[node][name], fx["talk_page"], before)
        if name == "reviewThreads":
            page["nodes"] = [{**t, "comments": talk_page(t["comments"], fx["talk_page"])} for t in page["nodes"]]
        refused = fx.get("no_older") or not os.path.exists(fx.get("older_after", "."))
        answer[alias] = None if refused else {name: page}
    return answer


def save_status(fx, repo, sha, status):
    """Puts the status on every PR node of that head, instead of the one with its name."""
    context = {"__typename": "StatusContext", "context": status["context"], "state": status["state"].upper(),
               "description": status["description"], "targetUrl": status["target_url"]}
    for node in fake_pr_reads.nodes(fx):
        if (node["repository"]["nameWithOwner"], node["headRefOid"]) == (repo, sha):
            contexts = node["commits"]["nodes"][-1]["commit"]["statusCheckRollup"]["contexts"]
            contexts["nodes"] = [*(c for c in contexts["nodes"] if c.get("context") != status["context"]), context]
    save(fx)


def save(fx):
    with open(os.environ["FAKE_GH_FIXTURE"], "w", encoding="utf-8") as f:
        json.dump(fx, f)


def merged_pr(fx, query):
    """The merged PR, and one page of the issues of its repository."""
    owner, name, number = re.search(r'repository\(owner: "([^"]+)", name: "([^"]+)"\) \{ pullRequest\(number: (\d+)\)',
                                    query).groups()
    repo, after = f"{owner}/{name}", re.search(r'after: "(\d+)"', query)
    issues = sorted(fx.get("issues", {}).get(repo, []), key=lambda i: i["createdAt"], reverse=True)
    start = int(after[1]) if after else 0
    end = start + fx.get("issue_page", PAGE_SIZE)
    return {"merged": {
        "pullRequest": {"mergedAt": fx["merged"][f"{repo}#{number}"]["mergedAt"]},
        "issues": {"nodes": issues[start:end], "pageInfo": {"hasNextPage": end < len(issues), "endCursor": str(end)}}}}


def open_issue(fx, repo, fields):
    answer = fx.get("issue_post", {})
    if answer.get("title", fields["title"]) != fields["title"]:
        answer = {}
    issues = fx.setdefault("issues", {}).setdefault(repo, [])
    url = f"https://github.com/{repo}/issues/{1000 + len(issues)}"
    if answer.get("lands", True):
        issues.append({"url": url, "title": fields["title"], "body": fields["body"], "viewerDidAuthor": True,
                       "createdAt": fx.get("now", "2026-12-28T00:00:00Z")})
        save(fx)
    if answer:
        print(answer["stderr"], file=sys.stderr)
        return answer["exit"]
    print(json.dumps({"html_url": url}))
    return 0


def actions_run(fx, run, start_again):
    if run not in fx.get("runs", {}) or (start_again and "refuse_reruns" in fx):
        print(fx.get("refuse_reruns", "gh: Not Found (HTTP 404)"), file=sys.stderr)
        return 1
    jobs = fx["runs"][run]
    print("{}" if start_again else json.dumps({"total_count": len(jobs), "jobs": jobs[:PAGE_SIZE]}))
    return 0


def is_by(node, terms, viewer):
    """Whether one of the author: terms of a search finds the node."""
    if "author" not in node:
        return True
    name = node["author"]["login"] + ("[bot]" if node["author"]["__typename"] == "Bot" else "")
    return name in {viewer if term == "@me" else term for term in terms}


def pr_checks(fx, argv):
    """`gh pr checks <n> --repo <repo> --json name,bucket,link`"""
    repo = argv[argv.index("--repo") + 1]
    [node] = [n for n in fx["prs"] if (n["repository"]["nameWithOwner"], str(n["number"])) == (repo, argv[2])]
    contexts = node["commits"]["nodes"][-1]["commit"]["statusCheckRollup"]["contexts"]["nodes"]
    if not contexts:
        print(f"no checks reported on the '{node['headRefName']}' branch", file=sys.stderr)
        return 1

    def bucket(c):
        value = c["state"] if c["__typename"] == "StatusContext" else c["conclusion"] or c["status"]
        return {"SUCCESS": "pass", "SKIPPED": "skipping", "NEUTRAL": "skipping", "CANCELLED": "cancel",
                "IN_PROGRESS": "pending", "PENDING": "pending", "EXPECTED": "pending"}.get(value, "fail")

    print(json.dumps([{"name": c.get("name") or c.get("context"), "bucket": bucket(c),
                       "link": c.get("detailsUrl") or c.get("targetUrl") or ""} for c in contexts]))
    return 0


def main(argv):
    with open(os.environ["FAKE_GH_FIXTURE"], encoding="utf-8") as f:
        fx = json.load(f)
    raw_stdin = None
    if "--input" in argv:
        idx = argv.index("--input")
        if idx + 1 < len(argv) and argv[idx + 1] == "-":
            raw_stdin = sys.stdin.read()

    fields = dict(argv[i + 1].split("=", 1) for i in range(len(argv) - 1) if argv[i] == "-f")
    query = fields.get("query", "")
    log_entry = {"argv": argv[:2], "full_argv": argv, "search": "search(" in query, "q": fields.get("q"),
                 "teams": "team(slug" in query}
    fail = (fx.get("fail") or (fx.get("fail_put") if "PUT" in argv else None)
            or (fx.get("fail_visibility") if "{ visibility }" in query else None))
    if raw_stdin is not None:
        log_entry["failed"] = bool(fail)
        log_entry["stdin"] = raw_stdin
    with open(os.environ["FAKE_GH_LOG"], "a", encoding="utf-8") as f:
        f.write(json.dumps(log_entry) + "\n")

    if fail:
        sys.stdout.write(fail.get("stdout", ""))
        sys.stderr.write(fail.get("stderr", ""))
        return fail["exit"]

    if "\n  older0: node(id:" in query:
        print(json.dumps({"data": older_talk(fx, query)}))
        return 0

    if "\n    issues(first:" in query:
        print(json.dumps({"data": merged_pr(fx, query)}))
        return 0

    run = re.fullmatch(r"repos/([^/]+/[^/]+)/actions/runs/(\d+)/(jobs\?per_page=100|rerun-failed-jobs)", argv[-1])
    if run:
        return actions_run(fx, f"{run[1]}/{run[2]}", start_again="POST" in argv)

    issue = re.fullmatch(r"repos/([^/]+/[^/]+)/issues", argv[3] if argv[1:3] == ["--method", "POST"] else "")
    if issue:
        return open_issue(fx, issue[1], fields)

    if fake_reviews.handles(argv, query):
        return fake_reviews.main(argv, fields)

    if argv[:1] == ["api"] and "--method" in argv:
        m_idx = argv.index("--method")
        if m_idx + 1 < len(argv) and argv[m_idx + 1] == "PUT" and raw_stdin is not None:
            endpoint_arg = next((a for a in argv[1:] if a.startswith("/repos/")), "")
            m_art = re.fullmatch(r"/repos/([^/]+/[^/]+)/pulls/(\d+)/artifacts/([^/]+)", endpoint_arg)
            if m_art:
                payload = json.loads(raw_stdin)
                print(json.dumps({
                    "repo": m_art.group(1),
                    "pr_number": int(m_art.group(2)),
                    "identifier": m_art.group(3),
                    "type": payload.get("type"),
                }))
                return 0

    status = re.fullmatch(r"/repos/([^/]+/[^/]+)/statuses/(\w+)", argv[3] if argv[1:3] == ["--method", "POST"] else "")
    if status:
        refusal = fx.get("refuse_statuses", {}).get(status[1])
        if refusal:
            print(refusal, file=sys.stderr)
            return 1
        save_status(fx, status[1], status[2], json.loads(raw_stdin))
        print("{}")
        return 0

    listed = re.fullmatch(r"(/repos/[^/]+/[^/]+/pulls/\d+/artifacts)\?commit_oid=([0-9a-f]+)&per_page=100", argv[-1])
    if argv[:1] == ["api"] and listed:
        there = {}
        with open(os.environ["FAKE_GH_LOG"], encoding="utf-8") as f:
            for call in map(json.loads, f):
                endpoint, _, name = next((a for a in call.get("full_argv", []) if a.startswith("/repos/")), "").rpartition("/")
                if endpoint == listed[1] and not call["failed"]:
                    there[name, json.loads(call["stdin"]).get("commit_oid")] = json.loads(call["stdin"])["body"]
        print(json.dumps([{"name": name, "commit_oid": oid, "body": body} for (name, oid), body in there.items()
                          if oid == listed[2]]))
        return 0

    read = fake_pr_reads.answer(fx, argv)
    if read is not None:
        return read

    if argv[:2] == ["pr", "checks"]:
        return pr_checks(fx, argv)

    if argv[:2] != ["api", "graphql"]:
        print(f"fake gh: unsupported {argv}", file=sys.stderr)
        return 1

    data, errors = {}, []
    for alias, owner, name, rest in re.findall(r'(\w+): repository\(owner: "([^"]+)", name: "([^"]+)"\) \{ (\w+)', query):
        repo = f"{owner}/{name}"
        if repo not in fx.get("repos", []):
            data[alias] = None
            errors.append({"type": "NOT_FOUND", "path": [alias], "message": f"Could not resolve to a Repository {repo}"})
        elif rest == "nameWithOwner":
            data[alias] = {"nameWithOwner": repo}
        elif rest == "visibility":
            data[alias] = {"visibility": fx.get("visibility", {}).get(repo, "PRIVATE")}
        elif rest == "object":
            oid, start = re.search(rf'{alias}: repository\([^)]*\) {{ object\(oid: "(\w+)"\).* after: "after-(\d+)"',
                                   query).groups()
            commit = next(n["commits"]["nodes"][-1]["commit"] for n in fx["prs"] if n["headRefOid"] == oid)
            data[alias] = {"object": None if oid in fx.get("gone", []) else with_page(commit, int(start))}
        else:
            number = re.search(rf"{alias}: repository\([^)]*\) {{ pullRequest\(number: (\d+)\)", query).group(1)
            state = fx.get("states", {}).get(f"{repo}#{number}")
            asked = re.search(rf"{alias}: repository[^\n]*", query)[0]
            node = {k: v for k, v in fx.get("merged", {}).get(f"{repo}#{number}", {}).items() if re.search(rf"\b{k}\b", asked)}
            data[alias] = {"pullRequest": {**node, "state": state} if state else None}
            if state and re.search(rf"{alias}: [^\n]* reviews\(states: PENDING", query):
                data[alias]["pullRequest"]["reviews"] = fake_reviews.pending_reviews()
            if not state:
                errors.append({"type": "NOT_FOUND", "path": [alias, "pullRequest"], "message": "no such PR"})
    team_re = r'(\w+): organization\(login: "([^"]+)"\) \{ team\(slug: "([^"]+)"\) \{ members\(query: "([^"]+)"'
    for alias, org, slug, login in re.findall(team_re, query):
        members = fx.get("teams", {}).get(f"{org}/{slug}")
        if members is None:
            data[alias] = {"team": None}
            errors.append({"type": "NOT_FOUND", "path": [alias, "team"], "message": "no such team"})
        else:
            data[alias] = {"team": {"members": {"nodes": [{"login": m} for m in members if login.lower() in m.lower()]}}}
    if "viewer" in query:
        data["viewer"] = {"login": fx.get("viewer", "alice")}
    if "search(" in query:
        repos, authors = (re.findall(rf"\b{term}:(\S+)", fields.get("q", "")) for term in ("repo", "author"))
        nodes = [first_page(n) for n in fx.get("prs", []) if n["repository"]["nameWithOwner"] in repos
                 and f"{n['repository']['nameWithOwner']}#{n['number']}" not in fx.get("omit", [])
                 and is_by(n, authors, fx.get("viewer", "alice"))]
        if "talk_page" in fx:
            nodes = [newest_talk(n, fx["talk_page"]) for n in nodes]
        data["search"] = {"issueCount": fx.get("issue_count", len(nodes)), "nodes": nodes}
    print(json.dumps({"data": data, **({"errors": errors} if errors else {})}))
    if errors:
        print("gh: GraphQL error", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
