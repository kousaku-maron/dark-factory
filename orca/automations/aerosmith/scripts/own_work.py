"""What GitHub has of aerosmith's own work on an issue that it took from there. The PRs of issue N come from the branches
aerosmith/issue-N-1, aerosmith/issue-N-2, and so on, one PR each. So a worker finds what the one before it left, also when
that one died before it reported, and two machines give the same work the same name. Python standard library only.
"""
from __future__ import annotations

import itertools
import typing

import github
import issue_trust
import issues


class NextBranch(typing.NamedTuple):
    name: str
    pushed: bool      # GitHub has the branch
    pr: dict | None   # {"url", "state"} of the open PR from it, to go on with


def next_branch(repository, tid, others):
    """The NextBranch of a bundle of the issue that has no PR yet: the first branch with no PR, or with an open PR of the gh
    user that no other open bundle has. others are the numbers of the PRs of those bundles."""
    reader, viewer = issues.Repository(repository), github.gh_user()
    for n in itertools.count(1):
        branch = f"aerosmith/issue-{tid.rsplit('#', 1)[1]}-{n}"
        pulls = [p for p in reader.pulls_from(branch) if issue_trust.is_from_no_fork(p)]
        for pull in pulls:
            if (pull["state"] == "OPEN" and issue_trust.is_own_pull(pull, viewer)
                    and github.pr_number(pull["url"]) not in others):
                return NextBranch(branch, True, _pr(pull))
        if not pulls:
            return NextBranch(branch, github.has_branch(repository, branch), None)


def pr_from(repository, branch):
    """The PR that the gh user opened from the branch, as {"url", "state"}, or None. An open one goes before any other, and
    a newer one before an older one."""
    viewer = github.gh_user()
    own = [p for p in issues.Repository(repository).pulls_from(branch) if issue_trust.is_own_pull(p, viewer)]
    own.sort(key=lambda p: (p["state"] == "OPEN", github.pr_number(p["url"])))
    return _pr(own[-1]) if own else None


def _pr(pull):
    return {"url": pull["url"], "state": github.pr_state(pull)}
