"""The commit status of each PR's head: what it should be, and writing it where GitHub has another one.

Only precheck.py writes them, once a minute and always from the state as it is, so a write that failed or a run that died
is made good by the next run. Python standard library only.
"""
from __future__ import annotations

import time

import commit_status
import model
import status_text
import turns
from verification_artifacts import earlier_findings, list_pr_artifacts, standing_findings

AUTOMATION = "moody-blues"
FAILURES_TO_TELL = 3
# For all writes of one run together, and since the precheck started. The Automation kills it after 60 seconds.
WRITE_SECONDS = 10
LAST_WRITE_AT = 45

PENDING = {
    turns.RUNNING: status_text.WAITS,  # its worker verifies an older head
    turns.CI_RUNS: status_text.CI_RUNS,
    turns.CI_STOPS: status_text.CI_STOPS,
    turns.BASELINE: status_text.BASELINE,
}


def _verified(cfg, pr):
    """The artifact's own verdict is not enough: a clean base merge has no findings while an earlier one still stands."""
    artifacts = list_pr_artifacts(cfg.artifacts_dir, pr.repo, pr.number)
    at = next((i for i, a in enumerate(artifacts) if a["target_sha"].lower() == pr.head_sha.lower()), None)
    if at is None:
        return "error", status_text.UNREADABLE
    until_head = artifacts[at:]
    standing = standing_findings(until_head[0], until_head[1:])
    severities = [e.finding.get("severity") for e in earlier_findings(until_head) if e.fingerprint in standing]
    blocking = severities.count("blocking")
    if blocking:
        return "failure", status_text.blocked(blocking)
    return "success", status_text.passed(len(severities))


def _wanted(cfg, pr, standing, record, can_start):
    """(state, description) of the status the PR's head should have, or None for no status."""
    if standing == turns.OUT_OF_SCOPE or model.is_excluded(cfg, pr):  # also one that was excluded while its worker runs
        return None
    if standing == turns.VERIFIED:
        return _verified(cfg, pr)
    if standing == turns.RUNNING and record["head_sha"] == pr.head_sha:
        return "pending", status_text.RUNNING
    if standing == turns.READY:
        if not can_start:
            return "error", status_text.CANNOT_START
        if record and record["failures"] >= FAILURES_TO_TELL:
            return "error", status_text.no_result(record["failures"])
        return "pending", status_text.WAITS
    # turns.standing has not looked at all files of these, so whether path_globs wants them may be open.
    if not model.matches_path_globs(cfg, pr.files):
        return None
    return "pending", PENDING[standing]


def publish(cfg, board, started, *, can_start=True, dry_run=False):
    """What commit_status.publish returns for the statuses of the board. started is the time.monotonic() at which the
    precheck began."""
    heads = []
    for key, pr in board.prs.items():
        wanted = _wanted(cfg, pr, board.standings[key], board.records.get(key), can_start)
        if wanted:
            heads.append(commit_status.Head(pr.repo, pr.number, pr.url, pr.head_sha, pr.checks, *wanted))
    stop_at = min(time.monotonic() + WRITE_SECONDS, started + LAST_WRITE_AT)
    return commit_status.publish(AUTOMATION, cfg.commit_status, heads, stop_at, dry_run=dry_run)
