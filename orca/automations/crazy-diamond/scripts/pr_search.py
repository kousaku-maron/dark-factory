"""The search for the owner's open PRs, and what became of the ones it no longer returns.
Python standard library only.
"""
from __future__ import annotations

import github
import reply_leftovers

# What one GraphQL call reads. A new comment is always among the newest, so `last:` catches it
# unless more than the cap arrive within one run.
MAX_PRS = 20
MAX_CONTEXTS = 100
MAX_COMMENTS = 30
MAX_REVIEWS = 30
MAX_THREADS = 30
MAX_THREAD_COMMENTS = 10

AUTHOR = "author { __typename login }"
PR_FIELDS = f"""
      number url title isDraft isCrossRepository mergeable headRefName headRefOid baseRefName baseRef {{ target {{ oid }} }}
      repository {{ nameWithOwner }}
      labels(first: 20) {{ nodes {{ name }} }}
      commits(last: 1) {{ nodes {{ commit {{ oid statusCheckRollup {{ state
        contexts(first: {MAX_CONTEXTS}) {{ nodes {{ __typename
          ... on CheckRun {{ name conclusion status detailsUrl }}
          ... on StatusContext {{ context state targetUrl }} }} }} }} }} }} }}
      comments(last: {MAX_COMMENTS}) {{ nodes {{ id {AUTHOR} body updatedAt url }} }}
      reviews(last: {MAX_REVIEWS}) {{ nodes {{ id {AUTHOR} state body updatedAt url }} }}
      reviewThreads(last: {MAX_THREADS}) {{ nodes {{ id isResolved path
        comments(last: {MAX_THREAD_COMMENTS}) {{ nodes {{ id {AUTHOR} body updatedAt url
          pullRequestReview {{ id }} }} }} }} }}"""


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
    q = "is:pr is:open author:@me archived:false sort:updated-desc " + " ".join(f"repo:{r}" for r in cfg.repositories)
    return query, q, aliases


def confirm_missing(cfg, seen_prs, new_seen, with_replies):
    """Adds to new_seen the PRs the search missed that are still open; prints the ones that closed. Returns {key: node, or
    None when it cannot be read} of the PRs in with_replies, each with the viewer's pending review."""
    missing = [k for k in seen_prs if k not in new_seen]
    asked = []
    for key in [*missing, *sorted(with_replies - set(missing))]:
        repo, number = key.rsplit("#", 1)
        if repo in cfg.repositories:
            asked.append((key, repo, int(number)))
        elif key in missing:
            print(f"dropped: {key} (its repository is no longer configured)")
    if not asked:
        return {}
    fields = "".join(f'\n  p{i}: repository(owner: "{split_repo(repo)[0]}", name: "{split_repo(repo)[1]}") '
                     f"{{ pullRequest(number: {n}) {{ state{' ' + reply_leftovers.FIELDS if key in with_replies else ''} }} }}"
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
    return {key: pull for key, pull in pulls.items() if key in with_replies}
