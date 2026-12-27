"""The commit status of each PR's head: what it should be, and writing it where GitHub has another one.

Only precheck.py writes them, once a minute and always from the state as it is, so a write that failed or a run that died
is made good by the next run. Python standard library only.
"""
from __future__ import annotations

import sys
import time

import model
import status_text
import turns
from commit_status import (REFUSED_RE, STATES, CommitStatus, CommitStatusError, automation_of, find_status, marked_url,
                           write_commit_status)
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


def _by_head(cfg, board, can_start):
    """(PR, state, description) for each head, with the worst status when PRs share it, in the order to write them."""
    heads = {}
    for key, pr in board.prs.items():
        wanted = _wanted(cfg, pr, board.standings[key], board.records.get(key), can_start)
        if wanted:
            heads.setdefault((pr.repo, pr.head_sha), []).append((pr, *wanted))

    def worst_first(entry):
        pr, state, _ = entry
        return STATES.index(state), pr.repo, pr.number

    return sorted((min(entries, key=worst_first) for entries in heads.values()), key=worst_first)


def publish(cfg, board, started, *, can_start=True, dry_run=False):
    """Writes the statuses that GitHub lacks, and returns (what the owner has to hear, whether every status was judged).
    A write that may work in the next run is only a warning. started is the time.monotonic() at which the precheck began.
    A problem has the same words in every run, so it names no commit."""
    name, problems, refused, judged = cfg.commit_status, set(), set(), True
    stop_at = min(time.monotonic() + WRITE_SECONDS, started + LAST_WRITE_AT)
    due = []
    for pr, state, description in _by_head(cfg, board, can_start):
        known = find_status(pr.checks, name)
        if known and automation_of(known) != AUTOMATION:
            problems.add(f'something else writes the commit status "{name}" on {pr.repo}, so moody-blues leaves it alone; '
                         "set another name in commit_status")
        elif not known or (known["state"].lower(), known["description"]) != (state, description):
            due.append((pr, state, description))
    for pr, state, description in due:
        if pr.repo in refused:
            continue
        if dry_run:
            print(f'would write the commit status "{name}" of {pr.key}: {state}: {description}', file=sys.stderr)
            continue
        left = stop_at - time.monotonic()
        if left <= 0:
            print("warning: no time is left for the other commit statuses; the next run writes them", file=sys.stderr)
            judged = False
            break
        try:
            write_commit_status(pr.repo, pr.head_sha, name,
                                CommitStatus(state, description, marked_url(pr.url, AUTOMATION)), timeout=left)
        except CommitStatusError as e:
            print(f"warning: the commit status of {pr.key} was not written: {e}", file=sys.stderr)
            if not e.refused:
                judged = False
                continue
            refused.add(pr.repo)
            code = REFUSED_RE.search(str(e))
            problems.add(f'GitHub refuses the commit status "{name}" on {pr.repo}{f" ({code.group()})" if code else ""}; '
                         "with 403 or 404, gh has no push access there")
    return sorted(problems), judged
