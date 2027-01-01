"""Which hold in holds.json keeps workers off a PR. No I/O. Python standard library only."""
from __future__ import annotations

import fnmatch

from state_files import parse_iso


def hold_id(repo, target):
    return f"{repo} {target}"


def parse_target(text):
    """A hold target: a PR number (a leading # dropped) or a glob on the head branch; None when empty."""
    if text.startswith("#"):
        return text[1:] if text[1:].isdigit() else None
    return text or None


def hold_matches(hold, repo, number, head_ref):
    target = hold["target"]
    return hold["repo"] == repo and (str(number) == target if target.isdigit()
                                     else fnmatch.fnmatchcase(head_ref, target))


def hold_on(pr_key, head_ref, holds, now):
    """The hold that keeps workers off this PR now, or None. holds is holds.json's {id: hold}."""
    repo, number = pr_key.rsplit("#", 1)
    for _, hold in sorted(holds.items()):
        if now < parse_iso(hold["until"]) and hold_matches(hold, repo, number, head_ref):
            return hold
    return None


def blocked(pr_key, head_ref, holds, now):
    """Why no worker may start on this PR now because of a hold, or None."""
    hold = hold_on(pr_key, head_ref, holds, now)
    return f"held: {hold['repo']} {hold['target']} until {hold['until']}" if hold else None
