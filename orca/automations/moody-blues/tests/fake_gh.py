#!/usr/bin/env python3
"""A fake `gh` for moody-blues tests.

Supports:
  - `gh api graphql -f query=... [-f q=...]`, for the search and for the next pages of the checks of a commit
  - the same for the visibility of repositories (repo_visibility.py)
  - `gh api --paginate --slurp repos/<owner>/<repo>/pulls/<number>/files`
  - `gh api repos/<owner>/<repo>/compare/<a>...<b>?per_page=1`, and the same with the diff media type
  - `gh api --method PUT /repos/<owner>/<repo>/pulls/<number>/artifacts/<identifier> --input -`
  - `gh api --method POST /repos/<owner>/<repo>/statuses/<sha> --input -`, which saves the status in the fixture
  - the reads of one PR and of the statuses of one commit (orca/lib/tests/fake_pr_reads.py)

The JSON fixture (FAKE_GH_FIXTURE) holds:
  - "viewer": login string
  - "repos": list of existing OWNER/REPO strings
  - "prs": list of GraphQL PullRequest nodes, each with all its checks; an answer has at most 100 of them. The author
    terms of the search count for a node that has an "author"
  - "closed": the same for closed PRs, which the search does not find
  - "commits": {"<head>": <what the query for its next checks gets instead of the commit>}
  - "pr_files": {"OWNER/REPO#N": ["path1", ...]} for paginated REST file calls
  - "ancestors": {"<commit>": ["<commits it contains>", ...]}
  - "diffs": {"<base>...<head>": "<diff>"}; a pair it lacks is a 404
  - "compare_seconds": how long each compare call takes
  - "issue_count": optional override for search.issueCount
  - "refuse_statuses": {"OWNER/REPO": "<what gh prints when it does not write a status there>"}
  - "visibility": {"OWNER/REPO": "PUBLIC"|...}; a repository it lacks is PRIVATE
  - "fail": optional {"exit", "stdout"?, "stderr"?} returned for every call; "fail_put" and "fail_visibility" are the
    same, for the PUT calls only and for the query for the visibility only
"""
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "..", "lib", "tests"))
import fake_pr_reads  # noqa: E402

PAGE_SIZE = 100


def with_page(commit, start):
    """The commit with the page of its checks that begins at start."""
    rollup = commit.get("statusCheckRollup")
    if not rollup:
        return commit
    contexts, end = rollup["contexts"], start + PAGE_SIZE
    page = {"totalCount": len(contexts["nodes"]), "nodes": contexts["nodes"][start:end],
            "pageInfo": {"hasNextPage": end < len(contexts["nodes"]), "endCursor": f"after-{end}"}}
    return {**commit, "statusCheckRollup": {**rollup, "contexts": page}}


def first_page(node):
    commits = [{"commit": with_page(n["commit"], 0)} for n in node["commits"]["nodes"]]
    return {**node, "commits": {"nodes": commits}}


def save_status(fx, repo, sha, status):
    """Puts the status on every PR node of that head, instead of the one with its name."""
    context = {"__typename": "StatusContext", "context": status["context"], "state": status["state"].upper(),
               "description": status["description"], "targetUrl": status["target_url"]}
    for node in fake_pr_reads.nodes(fx):
        if node["repository"]["nameWithOwner"] == repo and node["headRefOid"].lower() == sha:
            commit = node["commits"]["nodes"][-1]["commit"]
            contexts = (commit["statusCheckRollup"] or {"contexts": {"nodes": []}})["contexts"]["nodes"]
            others = [c for c in contexts if c.get("context") != status["context"]]
            commit["statusCheckRollup"] = {"contexts": {"nodes": [*others, context]}}
    with open(os.environ["FAKE_GH_FIXTURE"], "w", encoding="utf-8") as f:
        json.dump(fx, f)


def is_by(node, terms, viewer):
    """Whether one of the author: terms of a search finds the node."""
    if "author" not in node:
        return True
    author = node["author"] or {"__typename": "User", "login": "ghost"}
    name = author["login"] + ("[bot]" if author["__typename"] == "Bot" else "")
    return name.lower() in {viewer.lower() if term == "@me" else term.lower() for term in terms}


def main(argv):
    with open(os.environ["FAKE_GH_FIXTURE"], encoding="utf-8") as f:
        fx = json.load(f)
    raw_stdin = None
    if "--input" in argv:
        idx = argv.index("--input")
        if idx + 1 < len(argv) and argv[idx + 1] == "-":
            raw_stdin = sys.stdin.read()

    log_path = os.environ.get("FAKE_GH_LOG")
    if log_path:
        entry = {"argv": argv}
        if raw_stdin is not None:
            entry["stdin"] = raw_stdin
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    asks_visibility = any("{ visibility }" in a for a in argv)
    fail = (fx.get("fail") or (fx.get("fail_put") if "PUT" in argv else None)
            or (fx.get("fail_visibility") if asks_visibility else None))
    if fail:
        sys.stdout.write(fail.get("stdout", ""))
        sys.stderr.write(fail.get("stderr", ""))
        return fail["exit"]

    if argv[:2] == ["api", "graphql"]:
        fields = dict(argv[i + 1].split("=", 1) for i in range(len(argv) - 1) if argv[i] == "-f")
        query = fields.get("query", "")
        data, errors = {}, []
        for alias, owner, name, rest in re.findall(
            r'(\w+): repository\(owner: "([^"]+)", name: "([^"]+)"\) \{ (\w+)', query
        ):
            repo = f"{owner}/{name}"
            if repo not in fx.get("repos", []):
                data[alias] = None
                errors.append(
                    {"type": "NOT_FOUND", "path": [alias], "message": f"Could not resolve to a Repository {repo}"}
                )
            elif rest == "nameWithOwner":
                data[alias] = {"nameWithOwner": repo}
            elif rest == "visibility":
                data[alias] = {"visibility": fx.get("visibility", {}).get(repo, "PRIVATE")}
        for alias, repo_owner, repo_name, oid, start in re.findall(
            r'(\w+): repository\(owner: "([^"]+)", name: "([^"]+)"\) \{ object\(oid: "(\w+)"\)'
            r' \{ \.\.\. on Commit \{ statusCheckRollup \{ contexts\(first: 100, after: "after-(\d+)"\)', query
        ):
            commit = next(n["commits"]["nodes"][-1]["commit"] for n in fx["prs"]
                          if n["headRefOid"] == oid and n["repository"]["nameWithOwner"] == f"{repo_owner}/{repo_name}")
            data[alias] = {"object": fx.get("commits", {}).get(oid, with_page(commit, int(start)))}
        if "viewer" in query:
            data["viewer"] = {"login": fx.get("viewer", "alice")}
        if "search(" in query:
            repos, authors = (re.findall(rf"\b{term}:(\S+)", fields.get("q", "")) for term in ("repo", "author"))
            nodes = [first_page(n) for n in fx.get("prs", []) if n["repository"]["nameWithOwner"] in repos
                     and is_by(n, authors, fx.get("viewer", "alice"))]
            data["search"] = {"issueCount": fx.get("issue_count", len(nodes)), "nodes": nodes}
        print(json.dumps({"data": data, **({"errors": errors} if errors else {})}))
        if errors:
            print("gh: GraphQL error", file=sys.stderr)
            return 1
        return 0

    read = fake_pr_reads.answer(fx, argv)
    if read is not None:
        return read

    if argv[:1] == ["api"] and len(argv) >= 2:
        method = None
        if "--method" in argv:
            m_idx = argv.index("--method")
            if m_idx + 1 < len(argv):
                method = argv[m_idx + 1]
        if method == "PUT" and raw_stdin is not None:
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
        m_status = re.fullmatch(r"/repos/([^/]+/[^/]+)/statuses/(\w+)", argv[3] if method == "POST" else "")
        if m_status:
            refusal = fx.get("refuse_statuses", {}).get(m_status.group(1))
            if refusal:
                print(refusal, file=sys.stderr)
                return 1
            save_status(fx, m_status.group(1), m_status.group(2), json.loads(raw_stdin))
            print("{}")
            return 0
        endpoint = argv[-1]
        m = re.fullmatch(r"repos/[^/]+/[^/]+/compare/(\w+)\.\.\.(\w+)(\?per_page=1)?", endpoint)
        if m:
            time.sleep(fx.get("compare_seconds", 0))
        if m and m.group(3):
            print(json.dumps({"status": "ahead" if m.group(1) in fx.get("ancestors", {}).get(m.group(2), []) else "diverged"}))
            return 0
        if m:
            diff = fx.get("diffs", {}).get(f"{m.group(1)}...{m.group(2)}")
            if diff is None or "Accept: application/vnd.github.diff" not in argv:
                print("gh: Not Found (HTTP 404)", file=sys.stderr)
                return 1
            sys.stdout.write(diff)
            return 0
        m = re.fullmatch(r"repos/([^/]+/[^/]+)/pulls/(\d+)/files", endpoint)
        if m:
            key = f"{m.group(1)}#{m.group(2)}"
            paths = fx.get("pr_files", {}).get(key, [])
            items = [{"filename": p} for p in paths]
            pages = [items[i:i + PAGE_SIZE] for i in range(0, len(items), PAGE_SIZE)] or [[]]
            if "--slurp" in argv:
                print(json.dumps(pages))
            else:
                print(json.dumps(items))
            return 0

    print(f"fake gh: unsupported {argv}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
