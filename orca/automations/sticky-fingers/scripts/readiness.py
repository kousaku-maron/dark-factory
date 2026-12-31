"""Whether a PR waits for nothing but the owner's word. Only what GitHub says about it counts. Python standard library
only, no I/O.
"""
from __future__ import annotations

import dataclasses

import github

READY = "ready"
UNKNOWN = "unknown"  # GitHub still computes it; look again
# Why a PR cannot be merged now
CLOSED, DRAFT, AUTO_MERGE, CONFLICT = "closed", "draft", "auto_merge", "conflict"
BLOCKED, BEHIND, CHECKS = "blocked", "behind", "checks"

_BY_MERGE_STATE = {"CLEAN": READY, "HAS_HOOKS": READY, "UNSTABLE": READY, "UNKNOWN": UNKNOWN,
                   "DIRTY": CONFLICT, "BEHIND": BEHIND, "DRAFT": DRAFT}


def judge(pr):
    """READY, UNKNOWN, or why the PR cannot be merged now, before anybody read its checks."""
    if pr.state != github.OPEN:
        return CLOSED
    if pr.is_draft:
        return DRAFT
    if pr.auto_merge:
        return AUTO_MERGE
    if pr.mergeable == "CONFLICTING":
        return CONFLICT
    if pr.mergeable != "MERGEABLE":
        return UNKNOWN
    return _BY_MERGE_STATE.get(pr.merge_state, BLOCKED)


@dataclasses.dataclass(frozen=True)
class Look:
    pr: github.Pr
    verdict: str
    checks: github.Checks = github.Checks(True, (), ())


def look(pr):
    """The Look at a PR. GitHub calls a PR UNSTABLE that it would merge although a check has not succeeded, because it
    requires that one of nobody. Where it requires no check at all, that may be the whole CI, so then each one counts."""
    verdict = judge(pr)
    if verdict != READY or pr.merge_state != "UNSTABLE":
        return Look(pr, verdict)
    checks = github.checks_of(pr)
    return Look(pr, READY if checks.any_required else CHECKS, checks)
