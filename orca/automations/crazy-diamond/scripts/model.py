"""A PR as GitHub's answer describes it: its failing checks, its comments, and whether the config leaves it out.
No I/O. Python standard library only.
"""
from __future__ import annotations

import dataclasses
import fnmatch

import crazy_diamond  # noqa: F401  (puts orca/lib on sys.path)
from commit_status import without_marks
from pr_checks import head_contexts, newest_runs

FAILED_CONCLUSIONS = {"FAILURE", "TIMED_OUT", "STARTUP_FAILURE", "ACTION_REQUIRED"}
FAILED_STATES = {"FAILURE", "ERROR"}
RUNNING_STATES = {"PENDING", "EXPECTED"}
GOOD_CONCLUSIONS = {"SUCCESS", "NEUTRAL", "SKIPPED"}


@dataclasses.dataclass(frozen=True)
class Comment:
    id: str
    type: str  # issue_comment | review | review_comment
    author: str
    updated_at: str
    url: str
    machine: bool = False  # the author is a GitHub Bot account
    text: str = ""         # what replies include and exclude match: the body, and for a review comment its review's body
    thread_id: str = None
    path: str = None
    created_at: str = ""
    closed: bool = False   # its thread is resolved, or it is hidden
    draft: bool = False    # the viewer's own, in a review not sent yet


@dataclasses.dataclass(frozen=True)
class Check:
    name: str
    url: str


@dataclasses.dataclass(frozen=True)
class PR:
    key: str  # owner/repo#12
    repo: str
    number: int
    url: str
    title: str
    is_draft: bool
    mergeable: str  # MERGEABLE | CONFLICTING | UNKNOWN
    head_ref: str
    head_sha: str
    base_ref: str
    base_sha: str    # the base branch's tip; empty when GitHub returns no baseRef
    labels: tuple
    failing: tuple   # Check, sorted by name, failing on head_sha
    comments: tuple  # Comment
    is_fork: bool    # the head branch is in another repository
    ci_running: bool  # a check on head_sha has not ended
    unsuccessful: int = 0  # the checks that ended without success, also a canceled one, when no later run replaces them
    ci_ended: bool = False  # there are checks, and each has ended, also the workflow it is in: that may have more to start
    checks: tuple = ()  # the contexts of the head as GitHub gave them, with the marks of Automations

    def to_dict(self):
        return {"key": self.key, "repo": self.repo, "number": self.number, "url": self.url, "title": self.title,
                "head_ref": self.head_ref, "base_ref": self.base_ref, "head_sha": self.head_sha,
                "base_sha": self.base_sha, "is_draft": self.is_draft}


def nodes(value):
    return [n for n in ((value or {}).get("nodes") or []) if n]


def _checks(node):
    """The checks of the head without the statuses that Automations wrote, its own among them."""
    return without_marks(head_contexts(node))


def _runs(c):
    return c.get("status") != "COMPLETED" if c.get("__typename") == "CheckRun" else c.get("state") in RUNNING_STATES


def _ci_running(node):
    return any(map(_runs, _checks(node)))


def _unsuccessful(node):
    def is_good(c):
        return (c.get("conclusion") in GOOD_CONCLUSIONS if c.get("__typename") == "CheckRun" else
                c.get("state") == "SUCCESS")
    return sum(not _runs(c) and not is_good(c) for c in newest_runs(_checks(node)))


def _ended(c):
    suite = c.get("checkSuite") or {}
    return not _runs(c) and (not suite.get("workflowRun") or suite.get("status") == "COMPLETED")


def _ci_ended(node):
    checks = newest_runs(_checks(node))
    return bool(checks) and all(map(_ended, checks)) and not _ci_running(node)


def _failing(node):
    found = {}
    for c in _checks(node):
        if c.get("__typename") == "CheckRun" and c.get("conclusion") in FAILED_CONCLUSIONS:
            found.setdefault(c.get("name", ""), Check(c.get("name", ""), c.get("detailsUrl") or ""))
        elif c.get("__typename") == "StatusContext" and c.get("state") in FAILED_STATES:
            found.setdefault(c.get("context", ""), Check(c.get("context", ""), c.get("targetUrl") or ""))
    return tuple(found[name] for name in sorted(found))


def comments(node):
    """The Comments of a PR node, as far as GitHub gave them."""
    def author(c):
        return ((c.get("author") or {}).get("login")) or "ghost"

    def machine(c):
        return (c.get("author") or {}).get("__typename") == "Bot"

    def made(c, kind, text, **extra):
        return Comment(c["id"], kind, author(c), c.get("updatedAt", ""), c.get("url", ""), machine=machine(c),
                       text=text, created_at=c.get("createdAt") or "", draft=c.get("state") == "PENDING",
                       **{"closed": bool(c.get("isMinimized")), **extra})

    reviews = nodes(node.get("reviews"))
    review_bodies = {r["id"]: r.get("body") or "" for r in reviews}
    out = [made(c, "issue_comment", c.get("body") or "") for c in nodes(node.get("comments"))]
    out += [made(r, "review", r.get("body") or "")
            for r in reviews if (r.get("body") or "").strip() and r.get("state") != "PENDING"]
    for t in nodes(node.get("reviewThreads")):
        for c in nodes(t.get("comments")):
            review = review_bodies.get(((c.get("pullRequestReview") or {}).get("id")), "")
            out.append(made(c, "review_comment", f"{c.get('body') or ''}\n{review}", thread_id=t.get("id"),
                            path=t.get("path"), closed=bool(t.get("isResolved") or c.get("isMinimized"))))
    return tuple(out)


def parse_pr(node):
    """A PR from one search node in the GraphQL shape precheck asks for."""
    repo = node["repository"]["nameWithOwner"]
    return PR(key=f"{repo}#{node['number']}", repo=repo, number=int(node["number"]), url=node.get("url", ""),
              title=node.get("title", ""), is_draft=bool(node.get("isDraft")),
              mergeable=node.get("mergeable") or "UNKNOWN", head_ref=node.get("headRefName", ""),
              head_sha=node.get("headRefOid", ""), base_ref=node.get("baseRefName", ""),
              base_sha=((node.get("baseRef") or {}).get("target") or {}).get("oid") or "",
              labels=tuple(n.get("name", "") for n in nodes(node.get("labels"))),
              failing=_failing(node), comments=comments(node), is_fork=bool(node.get("isCrossRepository")),
              ci_running=_ci_running(node), unsuccessful=_unsuccessful(node), ci_ended=_ci_ended(node),
              checks=tuple(head_contexts(node)))


def is_excluded(cfg, pr):
    return (any(lab in cfg.exclude_labels for lab in pr.labels)
            or any(fnmatch.fnmatchcase(pr.head_ref, glob) for glob in cfg.exclude_branches)
            or (cfg.exclude_drafts and pr.is_draft))
