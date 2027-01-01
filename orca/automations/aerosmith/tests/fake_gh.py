#!/usr/bin/env python3
"""A fake `gh` for the tests, answering from a JSON fixture.

    FAKE_GH_FIXTURE=gh.json fake_gh.py issue view <url> --json state

The fixture holds:
- "issues" {url: "OPEN" | "CLOSED" | {"state", "body", "comments": [text], "closing": [N]}} (an unlisted
  issue is open, with no body); `issue view` answers state, body, comments, and closedByPullRequestsReferences.
- "timeline" {N: ["OWNER/REPO#M", ...]}: the PRs whose cross-references `api .../issues/N/timeline` prints, one per
  line, as its --jq filter would.
- "prs" {url: {"state", "isDraft", "reviewDecision", "author", "baseRefName", "headRefName", "title", "body",
  "links": [issue url], "stack": branch}}; `pr view` prints it with author as {"login"} (default "owner").
  `api repos/R/issues/N` is a PR when a PR url ends in /pull/N. closingIssuesReferences are "links" (Development links, or ones left over from
  another base) and, on the default branch, each `Closes ...` line of the body. `api repos/R/pulls/N` answers from the
  same entry; "stack" is the base of its native stack. `pr edit --body-file` changes the body.
- "comments" {pr url: [body]}: the PR's conversation. `api repos/R/issues/N/comments` prints them, and with
  --method POST adds one, in the fixture file itself, so a later call sees it.
- "files" ["<sha>/<path>"]: the files that exist at a commit; `api repos/R/contents/...` fails with HTTP 404 for others.
- "fail" [text]: a call whose arguments hold one of these fails with HTTP 502.
- "me": the gh user's login (default "owner").
- "branches": the branches that exist (default: every branch); "merged_heads" {branch: base}: the base of the
  merged PR whose head was that branch; "default_branch" (default "main"); "missing" [N]: numbers that are neither
  an issue nor a PR, such as a deleted issue, for which `api repos/R/issues/N` fails with HTTP 404 and `issue view` as
  the real gh does; "no_access" [OWNER/REPO]: repositories that the gh user cannot see, for `issue view`.
- `api graphql` answers the queries of scripts/issues.py from the same "prs". There, a PR's "author" is a User unless
  "author_type" says otherwise, and its "headRepository" is the repository of its url unless given (null: deleted).
  It answers only the entries of "issues" that have an "author" [type, login]. Of those it also knows the state,
  "title", "body", "assigned" [[type, login]], "reopened" [time],
  and the comments "said" [[type, login, time, text]]. A PR whose body has "Closes #N" closes issue N, and one that names #N mentions it.
- `updatedAt` is a time made of what is in the entry, so each edit changes it. Only what changes none on GitHub leaves it as
  it is: a PR that names the issue. An entry's own "updatedAt" goes before that.
- `pr list` without --head answers the open "prs", with their "headRefOid".
- `pr view` gives a merged PR a "mergedAt" when its entry has none.
Each call is appended to FAKE_GH_LOG as one JSON line.
"""
import json
import os
import re
import sys
import zlib

import fake_gh_graphql

NOT_FOUND = object()


def pr_numbers(fx):
    return {int(m.group(1)) for url in fx.get("prs", {}) for m in [re.search(r"/pull/(\d+)$", url)] if m}


def save(fx):
    with open(os.environ["FAKE_GH_FIXTURE"], "w", encoding="utf-8") as f:
        json.dump(fx, f)


def closing_references(fx, url, pr):
    repo = re.search(r"github\.com/([^/]+/[^/]+)/pull/", url).group(1)
    links = list(pr.get("links", []))
    default = fx.get("default_branch", "main")
    if pr.get("baseRefName", default) == default:
        for m in re.finditer(r"^Closes (\S+/\S+)?#(\d+)$", pr.get("body", ""), re.M):
            links.append(f"https://github.com/{m.group(1) or repo}/issues/{m.group(2)}")
    return [{"url": link} for link in links]


def pull(fx, url):
    pr, default = fx["prs"][url], fx.get("default_branch", "main")
    out = {"title": pr.get("title", "a title"), "body": pr.get("body"), "merged": pr.get("state") == "MERGED",
           "base": {"ref": pr.get("baseRefName", default), "repo": {"default_branch": default}}}
    return dict(out, stack={"base": {"ref": pr["stack"]}}) if "stack" in pr else out


def updated_at(entry):
    minutes, second = divmod(zlib.crc32(json.dumps(entry, sort_keys=True).encode()) % 86400, 60)
    return entry.get("updatedAt", f"2026-12-20T{minutes // 60:02}:{minutes % 60:02}:{second:02}Z")


def names(pr, repository, number):
    return re.search(rf"(?<![\w/]){re.escape(repository)}#{number}\b", pr["body"]) or (
        pr["repository"]["nameWithOwner"] == repository and re.search(rf"#{number}\b", pr["body"]))


def issue_node(url, issue, repository, prs, everywhere):
    def actor(kind, login):
        return {"__typename": kind, "login": login}

    number = int(url.rsplit("/", 1)[1])
    reopened = [{"__typename": "ReopenedEvent", "createdAt": at} for at in issue.get("reopened", [])]
    mentions = [{"__typename": "CrossReferencedEvent", "source": dict(p, __typename="PullRequest")}
                for p in everywhere if names(p, repository, number)]
    return {"number": number, "state": issue["state"], "updatedAt": updated_at(issue), "author": actor(*issue["author"]),
            "title": issue.get("title", "a title"), "body": issue.get("body", ""),
            "repository": {"nameWithOwner": repository},
            "assignedActors": [actor(*who) for who in issue.get("assigned", [])],
            "timelineItems": reopened + mentions,
            "closedByPullRequestsReferences": [p for p in prs if re.search(rf"^Closes #{number}$", p["body"], re.M)],
            "comments": [{"author": actor(*said[:2]), "createdAt": said[2], "body": (said[3:] or [""])[0]}
                         for said in issue.get("said", [])]}


def graphql(fx, argv):
    given = dict(p.partition("=")[::2] for p in argv[3::2])
    repository = f"{given['owner']}/{given['name']}" if "owner" in given else None
    prs, everywhere = [], []
    for url, pr in fx.get("prs", {}).items():
        where = {"nameWithOwner": re.search(r"github\.com/([^/]+/[^/]+)/pull/", url).group(1)}
        everywhere.append({"__typename": "PullRequest", "number": int(url.rsplit("/", 1)[1]), "url": url,
                           "state": pr.get("state", "OPEN"), "isDraft": pr.get("isDraft", False),
                           "updatedAt": updated_at(pr), "reviewDecision": pr.get("reviewDecision"),
                           "body": pr.get("body", ""), "headRefName": pr.get("headRefName"), "repository": where,
                           "author": {"__typename": pr.get("author_type", "User"), "login": pr.get("author", "owner")},
                           "headRepository": pr["headRepository"] and {"nameWithOwner": pr["headRepository"]}
                           if "headRepository" in pr else where})
        if where["nameWithOwner"] == repository:
            prs.append(everywhere[-1])
    listed = [issue_node(url, i, repository, prs, everywhere) for url, i in fx.get("issues", {}).items()
              if repository and isinstance(i, dict) and "author" in i]
    said, errors = fake_gh_graphql.graphql({"repository": {"nameWithOwner": repository, "pullRequests": prs,
                                                           "issues": listed}, "pulls": everywhere}, argv)
    if errors:
        raise ValueError(errors)
    return said


def refuse_unknown_issue(fx, url):
    """Fails as the real gh does when it cannot see the repository, or the repository has nothing with the number."""
    repository, number = re.fullmatch(r"https://github\.com/([^/]+/[^/]+)/issues/(\d+)", url).groups()
    if repository in fx.get("no_access", []):
        sys.exit(f"GraphQL: Could not resolve to a Repository with the name '{repository}'. (repository)")
    if int(number) in fx.get("missing", []):
        sys.exit(f"GraphQL: Could not resolve to an issue or pull request with the number of {number}. (repository.issue)")


def answer(fx, argv):
    """The fake's stdout for argv, or None when it has no answer."""
    if argv[:2] == ["issue", "view"]:
        refuse_unknown_issue(fx, argv[2])
        raw = fx.get("issues", {}).get(argv[2], "OPEN")
        issue = raw if isinstance(raw, dict) else {"state": raw}
        return {"state": issue.get("state", "OPEN"), "body": issue.get("body", ""),
                "comments": [{"body": c} for c in issue.get("comments", [])],
                "closedByPullRequestsReferences": [{"number": n} for n in issue.get("closing", [])]}
    if argv[:2] == ["pr", "view"] and argv[2] in fx.get("prs", {}):
        pr = dict(fx["prs"][argv[2]])
        if "--jq" in argv:
            return pr.get("body", "")
        if pr.get("state") == "MERGED":
            pr.setdefault("mergedAt", "2026-12-10T10:00:00Z")
        pr["author"] = {"login": pr.get("author", "owner")}
        pr["closingIssuesReferences"] = closing_references(fx, argv[2], pr)
        return pr
    if argv[:2] == ["pr", "edit"] and argv[2] in fx.get("prs", {}):
        with open(argv[argv.index("--body-file") + 1], encoding="utf-8") as f:
            fx["prs"][argv[2]]["body"] = f.read()
        save(fx)
        return argv[2]
    if argv[:2] == ["pr", "list"] and "--head" in argv:
        base = fx.get("merged_heads", {}).get(argv[argv.index("--head") + 1])
        return [{"baseRefName": base}] if base else []
    if argv[:2] == ["pr", "list"]:
        return [{"number": int(url.rsplit("/", 1)[1]), "headRefName": pr.get("headRefName"),
                 "headRefOid": pr.get("headRefOid"), "baseRefName": pr.get("baseRefName", fx.get("default_branch", "main")),
                 "isCrossRepository": False} for url, pr in fx.get("prs", {}).items() if pr.get("state", "OPEN") == "OPEN"]
    if argv[:2] == ["api", "graphql"]:
        return graphql(fx, argv)
    if argv[:2] == ["repo", "view"]:
        return {"defaultBranchRef": {"name": fx.get("default_branch", "main")}}
    if argv[:2] == ["api", "user"]:
        return {"login": fx.get("me", "owner")}
    if argv[0] == "api" and len(argv) > 1:
        path = argv[3] if argv[1] == "--method" else argv[1]
        m = re.fullmatch(r"repos/([^/]+/[^/]+)/pulls/(\d+)", path)
        if m:
            url = f"https://github.com/{m.group(1)}/pull/{m.group(2)}"
            return pull(fx, url) if url in fx.get("prs", {}) else NOT_FOUND
        m = re.fullmatch(r"repos/([^/]+/[^/]+)/issues/(\d+)/comments(\?.*)?", path)
        if m:
            url = f"https://github.com/{m.group(1)}/pull/{m.group(2)}"
            comments = fx.setdefault("comments", {}).setdefault(url, [])
            if argv[1] != "--method":
                return "\n".join(comments)
            comments.append(argv[argv.index("-f") + 1].split("=", 1)[1])
            save(fx)
            return {"html_url": f"{url}#issuecomment-{len(comments)}"}
        m = re.fullmatch(r"repos/[^/]+/[^/]+/contents/(.+)\?ref=(.+)", path)
        if m:
            return {"type": "file"} if f"{m.group(2)}/{m.group(1)}" in fx.get("files", []) else NOT_FOUND
        m = re.fullmatch(r"repos/[^/]+/[^/]+/git/matching-refs/heads/(.+)", path)
        if m:
            found = [b for b in fx.get("branches", [m.group(1)]) if b.startswith(m.group(1))]
            return [{"ref": f"refs/heads/{branch}"} for branch in found]
        m = re.fullmatch(r"repos/[^/]+/[^/]+/issues/(\d+)/timeline", path)
        if m:
            return "\n".join(fx.get("timeline", {}).get(m.group(1), []))
        m = re.fullmatch(r"repos/[^/]+/[^/]+/issues/(\d+)", path)
        if m:
            n = int(m.group(1))
            if n in fx.get("missing", []):
                return NOT_FOUND
            return dict({"number": n}, **({"pull_request": {}} if n in pr_numbers(fx) else {}))
    return None


def main(argv):
    path = os.environ["FAKE_GH_FIXTURE"]
    fx = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            fx = json.load(f)
    log = os.environ.get("FAKE_GH_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps(argv) + "\n")
    if any(text in arg for text in fx.get("fail", []) for arg in argv):
        print("gh: Bad Gateway (HTTP 502)", file=sys.stderr)
        return 1
    out = answer(fx, argv)
    if out is NOT_FOUND:
        print("gh: Not Found (HTTP 404)", file=sys.stderr)
        return 1
    if out is None:
        print(f"fake gh: no answer for {' '.join(argv)}", file=sys.stderr)
        return 1
    print(out if isinstance(out, str) else json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
