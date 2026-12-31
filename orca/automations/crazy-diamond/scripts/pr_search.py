"""The search for the open PRs of the configured authors, all that was said on them, and what became of the PRs that it no
longer returns.
Python standard library only.
"""
from __future__ import annotations

import dataclasses
import json
import time

import github
import model
import pr_authors
import pr_checks
import reply_leftovers

# What one GraphQL call reads. A new comment is always among the newest, so `last:` catches it
# unless more than the cap arrive within one run.
MAX_PRS = 20
MAX_COMMENTS = 30
MAX_REVIEWS = 30
MAX_THREADS = 30
MAX_THREAD_COMMENTS = 10
OLDER_AT_ONCE = 100

AUTHOR = pr_authors.AUTHOR_FIELDS
OLDER = "pageInfo { hasPreviousPage startCursor }"
COMMENT = f"id {AUTHOR} body createdAt updatedAt url isMinimized"
THREAD_COMMENT = f"{COMMENT} state pullRequestReview {{ id }}"
# What a page of each connection has, by its name: in a PullRequest, and `comments` in a PullRequestReviewThread too
TALK = {
    "comments": COMMENT,
    "reviews": f"{COMMENT} state",
    "reviewThreads": f"""id isResolved path
        comments(last: {MAX_THREAD_COMMENTS}) {{ {OLDER} nodes {{ {THREAD_COMMENT} }} }}""",
}
PR_FIELDS = f"""
      id number url title isDraft isCrossRepository mergeable headRefName headRefOid baseRefName
      baseRef {{ target {{ oid }} }} repository {{ nameWithOwner }} {AUTHOR}
      labels(first: 20) {{ nodes {{ name }} }}
      commits(last: 1) {{ nodes {{ commit {{ oid {pr_checks.ROLLUP_FIELDS} }} }} }}
      comments(last: {MAX_COMMENTS}) {{ {OLDER} nodes {{ {TALK["comments"]} }} }}
      reviews(last: {MAX_REVIEWS}) {{ {OLDER} nodes {{ {TALK["reviews"]} }} }}
      reviewThreads(last: {MAX_THREADS}) {{ {OLDER} nodes {{ {TALK["reviewThreads"]} }} }}"""

# What model.parse_pr, merged_suggestions.events, and jobs.py read of a merged PR
MERGED_FIELDS = ("number url title isDraft isCrossRepository headRefName headRefOid baseRefName "
                 "repository { nameWithOwner } labels(first: 20) { nodes { name } } mergeCommit { oid } mergedAt")


def split_repo(repo):
    owner, name = repo.split("/", 1)
    return owner, name


def search_query(cfg):
    """(query, search string, {alias: repo}) for the one call."""
    aliases = {f"r{i}": repo for i, repo in enumerate(cfg.repositories)}
    checks = "".join(f'\n  {a}: repository(owner: "{split_repo(r)[0]}", name: "{split_repo(r)[1]}") {{ nameWithOwner }}'
                     for a, r in aliases.items())
    query = (f"query($q: String!) {{\n  viewer {{ login }}{checks}\n"
             f"  search(query: $q, type: ISSUE, first: {MAX_PRS}) {{\n    issueCount\n"
             f"    nodes {{ ... on PullRequest {{{PR_FIELDS}\n    }} }}\n  }}\n}}")
    q = (f"is:pr is:open {pr_authors.search_terms(cfg.authors)} archived:false sort:updated-desc "
         + " ".join(f"repo:{r}" for r in cfg.repositories))
    return query, q, aliases


@dataclasses.dataclass(frozen=True)
class Found:
    """The open PRs of the one call."""
    viewer: str
    prs: tuple
    nodes: list  # of prs, in the same order


def read_open(cfg):
    query, q, aliases = search_query(cfg)
    data = github.graphql(query, {"q": q}, repo_aliases=aliases)
    search, viewer = data.get("search") or {}, data["viewer"]["login"]
    nodes = pr_authors.keep_wanted([n for n in search.get("nodes") or [] if n and "number" in n], cfg.authors, viewer)
    github.complete_contexts(nodes)
    if (search.get("issueCount") or 0) > MAX_PRS:
        print(f"warning: {search['issueCount']} open PRs; watching the {MAX_PRS} most recently updated")
    return Found(viewer, tuple(map(model.parse_pr, nodes)), nodes)


def _unread(pr_nodes):
    """(id of the node, its type, name of the connection, connection, fields) of each that has older entries."""
    for pr in pr_nodes:
        for name, fields in TALK.items():
            yield pr.get("id"), "PullRequest", name, pr.get(name), fields
        for thread in (pr.get("reviewThreads") or {}).get("nodes") or []:
            yield thread["id"], "PullRequestReviewThread", "comments", thread.get("comments"), THREAD_COMMENT


def complete_talk(pr_nodes, stop_at):
    """Adds to each PR node the comments, reviews, and threads before those the search gave. One call reads the next page of
    all of them. Raises GhError when that is not done by stop_at, a time.monotonic()."""
    while unread := [x for x in _unread(pr_nodes) if ((x[3] or {}).get("pageInfo") or {}).get("hasPreviousPage")]:
        left = stop_at - time.monotonic()
        if left <= 0:
            raise github.GhError("api", "no time is left for the older comments")
        fields = "".join(
            f"\n  older{i}: node(id: {json.dumps(node)}) {{ ... on {kind} {{ {name}(last: {OLDER_AT_ONCE}, "
            f"before: {json.dumps(known['pageInfo']['startCursor'])}) {{ {OLDER} nodes {{ {wanted} }} }} }} }}"
            for i, (node, kind, name, known, wanted) in enumerate(unread))
        data = github.graphql(f"query {{{fields}\n}}", timeout=left)
        for i, (_, _, name, known, _) in enumerate(unread):
            page = (data.get(f"older{i}") or {}).get(name)
            if not page:
                raise github.GhError("api", "GitHub did not give the older comments of a PR")
            known["nodes"] = [*page["nodes"], *known["nodes"]]
            known["pageInfo"] = page["pageInfo"]


def confirm_missing(cfg, seen_prs, new_seen, with_replies):
    """Adds to new_seen the PRs the search missed that are still open; prints the ones that closed. Returns ({key: node, or
    None when it cannot be read} of the PRs in with_replies, each with the viewer's pending review, the nodes of the PRs
    that were merged, with MERGED_FIELDS)."""
    missing = [k for k in seen_prs if k not in new_seen]
    asked = []
    for key in [*missing, *sorted(with_replies - set(missing))]:
        repo, number = key.rsplit("#", 1)
        if repo in cfg.repositories:
            asked.append((key, repo, int(number)))
        elif key in missing:
            print(f"dropped: {key} (its repository is no longer configured)")
    if not asked:
        return {}, []

    def wanted(key):
        return " ".join(["state", *([MERGED_FIELDS] if key in missing else []),
                         *([reply_leftovers.FIELDS] if key in with_replies else [])])

    fields = "".join(f'\n  p{i}: repository(owner: "{split_repo(repo)[0]}", name: "{split_repo(repo)[1]}") '
                     f"{{ pullRequest(number: {n}) {{ {wanted(key)} }} }}"
                     for i, (key, repo, n) in enumerate(asked))
    data = github.graphql(f"query {{{fields}\n}}", missing_ok=True)
    pulls = {key: (data.get(f"p{i}") or {}).get("pullRequest") for i, (key, _, _) in enumerate(asked)}
    for key in missing:
        if key not in pulls:
            continue
        pull = pulls[key]
        if pull and pull.get("state") == "OPEN":
            new_seen[key] = seen_prs[key]
        else:
            print(f"closed: {key}")
    merged = [pulls[key] for key in missing if (pulls.get(key) or {}).get("state") == "MERGED"]
    return {key: pull for key, pull in pulls.items() if key in with_replies}, merged
