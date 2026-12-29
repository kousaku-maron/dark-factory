"""The commit status of each PR's head: what it should be, and writing it where GitHub has another one.

Only precheck.py writes them, once a minute and always from the state as it is, so a write that failed or a run that died
is made good by the next run. Python standard library only.
"""
from __future__ import annotations

import contextlib
import time

import artifact_store
import closed_pr_links
import commit_status
import model
import report_queue
import state_files
import state_writer
import status_text
import turns
from report_to import NOTION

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
    artifacts = artifact_store.artifacts_until(cfg.artifacts_dir, pr.repo, pr.number, pr.head_sha)
    if not artifacts:
        return "error", status_text.UNREADABLE
    severities = artifact_store.standing_severities(artifacts)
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
    precheck began. The statuses of closed PRs get the link to a page that came after the last run (closed_pr_links.py)."""
    state, reports = state_files.State.from_dir(cfg.state_dir), {}
    if cfg.report_to.to == NOTION:
        reports = state_files.read_json(state.reports) or {}
    heads = []
    for key, pr in board.prs.items():
        wanted = _wanted(cfg, pr, board.standings[key], board.records.get(key), can_start)
        if wanted:
            link = report_queue.link_of(reports, report_queue.key_of(pr.repo, pr.number, pr.head_sha)) or pr.url
            heads.append(commit_status.Head(pr.repo, pr.number, link, pr.head_sha, pr.checks, *wanted))
    stop_at = min(time.monotonic() + WRITE_SECONDS, started + LAST_WRITE_AT)
    result = commit_status.publish(AUTOMATION, cfg.commit_status, heads, stop_at, dry_run=dry_run)
    if not dry_run:
        done = closed_pr_links.relink(AUTOMATION, cfg.commit_status, reports, board.prs.values(), stop_at)
        if done:
            with contextlib.suppress(state_writer.LockBusy), state_writer.locked(state) as writer:
                writer.write_reports(report_queue.linked(state_files.read_json(state.reports) or {}, done))
    return result
