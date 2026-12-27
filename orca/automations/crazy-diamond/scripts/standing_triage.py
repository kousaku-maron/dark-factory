"""The verification-triage of a commit where no record command publishes it, or not yet.

The record commands publish the report on the commit a worker or the owner acted on. A later commit whose findings
leave nothing to handle wakes no worker, so nobody records anything there and it would have no report. Only this report
says what the newest run saw of each earlier finding, also when all are solved. So this publishes it on that commit from
what the logs already say, with no agent and no new decision. Python standard library only.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
import uuid

import state_files
import triage_report
import verifier_findings
import verifier_questions
import verifier_triage
from pr_artifact import PrArtifactError, publish_pr_artifact, read_pr_artifact
from verification_artifacts import artifact_findings, list_pr_artifacts, past_findings, standing_findings

PUBLISHED, CURRENT, NOTHING, FAILED = "published", "current", "nothing", "failed"
MAX_ROUNDS = 3  # a log that changes while the report is on its way is published again


def _why_nothing(artifacts_dir, repo, pr_number, sha, entries, trust_records):
    """Why the commit gets no report from here, or None when it does. entries are the triage records of the PR.
    trust_records leaves out a commit whose standing findings were all recorded there: the record commands published it."""
    if not triage_report.FULL_SHA_RE.fullmatch(sha):
        return f"target_sha is not a full commit SHA: {sha}"
    found = verifier_findings.load_verifier_artifact(artifacts_dir, repo, pr_number, sha)
    if found is None:
        return f"no valid verifier artifact is saved for {sha}"
    data = found[1]
    if not artifact_findings(data) and not past_findings(data):
        return "the newest run lists no finding, new or past"
    artifacts = list_pr_artifacts(artifacts_dir, repo, pr_number)
    if not artifacts or artifacts[0]["target_sha"] != sha:
        return f"the verifier artifact of {sha} is not the newest of the PR"
    _, _, blocking, suggestions = verifier_findings.read_verifier_artifact(artifacts_dir, repo, pr_number, sha)
    blocking, suggestions = verifier_findings.left_to_handle(repo, pr_number, blocking, suggestions, entries)
    recorded = {e["fingerprint"] for e in entries}
    recorded_here = {e["fingerprint"] for e in entries
                     if e["target_sha"] == sha and e["disposition"] != verifier_triage.NOT_TRIAGED}
    waiting = [f for f in blocking if f["fingerprint"] not in recorded_here] + [
        f for f in suggestions if f["fingerprint"] not in recorded]
    # Past findings do not wait for the worker: at a round limit none starts, and no other report says what became of them.
    if waiting and not past_findings(data):
        return f"{len(waiting)} finding(s) wait for a worker, and record-round publishes the report then"
    standing = standing_findings(artifacts[0], artifacts[1:])
    if trust_records and standing and all(f in recorded_here for f in standing):
        return "the findings were recorded on this commit, and the record commands published the report"
    return None


def _published(state):
    return (state_files.read_json(state.triage_reports) or {}).get("prs") or {}


def _remember(state, key, value):
    state_files.write_json(state.triage_reports, {"prs": {**_published(state), key: value}})


def publish(state, artifacts_dir, repo, pr_number, sha, seconds, ask_github=False):
    """Publishes the report on commit sha when it has past findings, or findings of which none waits for a worker, in at
    most seconds.
    Returns (PUBLISHED, CURRENT, NOTHING, or FAILED, why). The report GitHub has is replaced only when its
    text differs from what the logs say.

    triage-reports.json remembers the logs the report of a PR was made from, so a run every minute asks GitHub once.
    ask_github does not trust it."""
    stop_at = time.monotonic() + seconds
    key, result = f"{repo}#{pr_number}", None
    for _ in range(MAX_ROUNDS):
        with state_files.locked(state):
            lines, entries = ([x for x in log if (x["repo"], x["pr_number"]) == (repo, pr_number)] for log in (
                verifier_questions.read_log(state.verifier_questions),
                verifier_triage.read_log(state.verifier_triage)))
            before = _published(state).get(key)
        logs = json.dumps([lines, entries], sort_keys=True, ensure_ascii=False).encode()
        made_from = {"sha": sha, "logs": hashlib.sha256(logs).hexdigest()}
        if before == made_from and (result or not ask_github):
            return result or CURRENT, f"the report on {sha} says all the logs do"
        # What this call may have sent over a newer text is put right, whatever else changed meanwhile.
        why = None if result else _why_nothing(artifacts_dir, repo, pr_number, sha, entries,
                                               trust_records=not ask_github and before is None)
        if why:
            return NOTHING, why
        markdown = triage_report.render_verification_triage(
            entries, verifier_questions.fold(lines, entries), artifacts_dir, repo, pr_number)
        try:
            there = read_pr_artifact(repo, pr_number, triage_report.PR_ARTIFACT_IDENTIFIER, sha,
                                     timeout=_left(stop_at))
            result = result or CURRENT
            if there is None or there.split() != markdown.split():
                publish_pr_artifact(repo, pr_number, triage_report.PR_ARTIFACT_IDENTIFIER, markdown, commit_oid=sha,
                                    timeout=_left(stop_at))
                result = PUBLISHED
        except PrArtifactError as e:
            print(f"warning: failed to publish PR artifact: {e}", file=sys.stderr)
            return FAILED, str(e)
        with state_files.locked(state):
            if _published(state).get(key) == before:  # else a record command published meanwhile: look again
                _remember(state, key, made_from)
    return FAILED, f"the logs changed {MAX_ROUNDS} times meanwhile; run it again"


def _left(stop_at):
    left = stop_at - time.monotonic()
    if left <= 0:
        raise PrArtifactError("no time left in this run")
    return left


def record_command_published(state, repo, pr_number):
    """Makes the next publish ask GitHub again. Call it after a record command's own publish: that one may have been
    slow and have landed over a newer report."""
    with state_files.locked(state):
        _remember(state, f"{repo}#{pr_number}", {"ask_again": uuid.uuid4().hex})


def forget(state, open_prs):
    """Drops the PRs that are no longer open from triage-reports.json."""
    with state_files.locked(state):
        published = _published(state)
        kept = {key: value for key, value in published.items() if key in open_prs}
        if kept != published:
            state_files.write_json(state.triage_reports, {"prs": kept})
