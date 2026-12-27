"""Waits for the CI of a PR, for `state.py wait-checks`. `gh pr checks --watch` also waits for the statuses that
Automations write, and one of those may stay pending for as long as the worker that waits runs.
Python standard library only.
"""
from __future__ import annotations

import json
import subprocess
import time

import crazy_diamond  # noqa: F401  (puts orca/lib on sys.path)
from commit_status import without_marks
from github import GhError

WAIT_SECONDS = 9 * 60       # an agent may give a command 10 minutes
POLL_SECONDS = 10
NO_CHECKS_SECONDS = 60      # GitHub takes a moment to list the checks of a push
GH_SECONDS = 60
MAX_ERRORS = 3              # in a row
PASSED, FAILED, RUNNING, NONE = "passed", "failed", "running", "none"
EXIT_CODES = {PASSED: 0, NONE: 0, FAILED: 1, RUNNING: 8}  # 8 as in `gh pr checks`


def read_checks(repo, number):
    """[{"name", "bucket", "link"}] of the PR's head as `gh pr checks` has them, without the marks of Automations."""
    cmd = ["gh", "pr", "checks", str(number), "--repo", repo, "--json", "name,bucket,link"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=GH_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise GhError("api", f"cannot run gh: {e}") from None
    if p.returncode != 0 and "no checks reported" in p.stderr:
        return []
    try:
        checks = json.loads(p.stdout)
    except ValueError:
        lines = (p.stderr or p.stdout).strip().splitlines()
        raise GhError("api", f"gh exited {p.returncode}: {lines[-1] if lines else 'no output'}") from None
    # gh does not say which of them are commit statuses, and only those can be marks.
    return without_marks([{**c, "__typename": "StatusContext", "targetUrl": c["link"]} for c in checks])


def wait(read, clock=time.monotonic, sleep=time.sleep):
    """(result, checks) once no check of read() runs any more, or RUNNING when that takes longer than one command may."""
    began, errors, checks = clock(), 0, []
    while True:
        try:
            checks, errors = read(), 0
        except GhError:
            errors += 1
            if errors >= MAX_ERRORS:
                raise
        waited = clock() - began
        if not errors:
            buckets = {c["bucket"] for c in checks}
            if checks and "pending" not in buckets:
                return (FAILED if "fail" in buckets else PASSED), checks
            if not checks and waited >= NO_CHECKS_SECONDS:
                return NONE, checks
        if waited >= WAIT_SECONDS:
            return RUNNING, checks
        sleep(POLL_SECONDS)


def report(result, checks):
    """What the command prints: the checks that failed, or those that still run."""
    wanted = {FAILED: "fail", RUNNING: "pending"}.get(result)
    return {"result": result, "checks": [{"name": c["name"], "url": c["link"]} for c in checks if c["bucket"] == wanted]}
