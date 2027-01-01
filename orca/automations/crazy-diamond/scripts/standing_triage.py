"""The verification-triage of a commit where no record command publishes it, or not yet.

The record commands publish the report on the commit a worker or the owner acted on. A later commit whose findings
leave nothing to handle wakes no worker, so nobody records anything there and it would have no report. Only this report
says what the newest run saw of each earlier finding, also when all are solved. So this publishes it on that commit from
what the logs already say, with no agent and no new decision: publish on the PR, and queue as a page in Notion. Python
standard library only.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import sys
import time
import uuid

import crazy_diamond  # noqa: F401  (puts orca/lib on sys.path)
import report_queue
import state_files
import state_writer
import triage_report
import verifier_findings
import verifier_questions
import verifier_triage
from pr_artifact import NotPrivateError, PrArtifactError, publish_pr_artifact, read_pr_artifact
from report_to import GITHUB, NOTION
from verification_artifacts import artifact_findings, list_pr_artifacts, past_findings, standing_findings

PUBLISHED, QUEUED, WAITING, CURRENT, NOTHING, FAILED = "published", "queued", "waiting", "current", "nothing", "failed"
MAX_ROUNDS = 3  # a log that changes while the report is on its way is published again


def _why_nothing(artifacts_dir, repo, pr_number, sha, lines, entries, trust_records):
    """Why the commit gets no report from here, or None when it does. lines and entries are those of _saved.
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
    blocking, suggestions = verifier_findings.left_to_handle(artifacts_dir, repo, pr_number, sha, blocking, suggestions,
                                                             entries, verifier_questions.fold(lines, entries))
    newest = {e["fingerprint"]: e["disposition"] for e in entries}
    recorded_here = {e["fingerprint"] for e in entries
                     if e["target_sha"] == sha and e["disposition"] != verifier_triage.NOT_TRIAGED}
    waiting = [f for f in blocking if f["fingerprint"] not in recorded_here] + [
        f for f in suggestions if newest.get(f["fingerprint"]) != verifier_triage.NOT_TRIAGED]
    # Past findings do not wait for the worker: at a round limit none starts, and no other report says what became of them.
    if waiting and not past_findings(data):
        return f"{len(waiting)} finding(s) wait for a worker, and record-round publishes the report then"
    standing = standing_findings(artifacts[0], artifacts[1:])
    if trust_records and standing and all(f in recorded_here for f in standing):
        return "the findings were recorded on this commit, and the record commands published the report"
    return None


def _published(state):
    return (state_files.read_json(state.triage_reports) or {}).get("prs") or {}


def _remember(writer, state, key, value):
    writer.write_triage_reports({"prs": {**_published(state), key: value}})


def _remember_unless_changed(state, key, before, value):
    """A record command that published meanwhile has changed what was there before, and the next look has to see that."""
    with state_writer.locked(state) as writer:
        if _published(state).get(key) == before:
            _remember(writer, state, key, value)


def _saved(state, to, repo, pr_number, sha):
    """(the lines about questions and the triage records of the PR, what triage-reports.json remembers of its report, and
    what it would remember of one made now). A report that went elsewhere before is none where reports go to now."""
    with state_writer.locked(state):
        lines, entries = ([x for x in log if (x["repo"], x["pr_number"]) == (repo, pr_number)] for log in (
            verifier_questions.read_log(state.verifier_questions),
            verifier_triage.read_log(state.verifier_triage)))
        before = _published(state).get(f"{repo}#{pr_number}")
    logs = json.dumps([lines, entries], sort_keys=True, ensure_ascii=False).encode()
    return lines, entries, before, {"to": to, "sha": sha, "logs": hashlib.sha256(logs).hexdigest()}


def queue(state, artifacts_dir, repo, pr_number, sha, by_hand=False):
    """Makes the page of the report on commit sha due, for the same commits as publish. Returns (QUEUED, CURRENT, NOTHING,
    or FAILED, why), or (WAITING, why) when it is due and may not be written yet (report_queue.ready). What
    triage-reports.json remembers may be from before the reports went to Notion, so it counts only for a commit that is in
    reports.json, and with by_hand not at all."""
    key = report_queue.key_of(repo, pr_number, sha)
    try:
        lines, entries, before, made_from = _saved(state, NOTION, repo, pr_number, sha)
        remembers = not by_hand and key in state_files.read_json(state.reports, {})
        if remembers and before == made_from:
            return CURRENT, f"the page of {sha} says all the logs do, or is on its way"
        why = _why_nothing(artifacts_dir, repo, pr_number, sha, lines, entries,
                           trust_records=remembers and before is None)
        if why:
            return NOTHING, why
        with state_writer.locked(state) as writer:
            reports = report_queue.add(state_files.read_json(state.reports, {}), key)
            writer.write_reports(reports)
            _remember(writer, state, f"{repo}#{pr_number}", made_from)
    except state_writer.LockBusy as e:
        return FAILED, str(e)
    until = report_queue.waits_until(reports, key, state_files.now_iso())
    if until:
        error = reports[key]["error"]
        return WAITING, (f"the last try to write the page of {sha} has not succeeded{f' ({error})' if error else ''}, and "
                         f"Notion may still carry it out: run this again after {until}, unless a precheck has written it by then")
    return QUEUED, f"scripts/send_reports.py writes the page of {sha} to Notion"


def publish(state, artifacts_dir, repo, pr_number, sha, seconds, ask_github=False):
    """Publishes the report on commit sha when it has past findings, or findings of which none waits for a worker, in at
    most seconds.
    Returns (PUBLISHED, CURRENT, NOTHING, or FAILED, why). The report GitHub has is replaced only when its
    text differs from what the logs say.

    triage-reports.json remembers the logs the report of a PR was made from, so a run every minute asks GitHub once. It also
    remembers for the rest of the day that the repository is not private. ask_github does not trust it."""
    try:
        return _publish(state, artifacts_dir, repo, pr_number, sha, seconds, ask_github)
    except state_writer.LockBusy as e:
        return FAILED, str(e)  # what it may have published by then is compared again by the next call


def _publish(state, artifacts_dir, repo, pr_number, sha, seconds, ask_github):
    stop_at = time.monotonic() + seconds
    key, result = f"{repo}#{pr_number}", None
    for _ in range(MAX_ROUNDS):
        lines, entries, before, made_from = _saved(state, GITHUB, repo, pr_number, sha)
        if before == made_from and (result or not ask_github):
            return result or CURRENT, f"the report on {sha} says all the logs do"
        refused = {**made_from, "refused_on": state_files.now_iso()[:10]}
        if before == refused and not ask_github:
            return NOTHING, f"{repo} is not private, and it is asked about again tomorrow"
        # What this call may have sent over a newer text is put right, whatever else changed meanwhile.
        why = None if result else _why_nothing(artifacts_dir, repo, pr_number, sha, lines, entries,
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
            if isinstance(e, NotPrivateError):
                _remember_unless_changed(state, key, before, refused)
            return FAILED, str(e)
        _remember_unless_changed(state, key, before, made_from)
    return FAILED, f"the logs changed {MAX_ROUNDS} times meanwhile; run it again"


def _left(stop_at):
    left = stop_at - time.monotonic()
    if left <= 0:
        raise PrArtifactError("no time left in this run")
    return left


@contextlib.contextmanager
def _or_warn():
    try:
        yield
    except state_writer.LockBusy as e:
        print(f"warning: triage-reports.json stays as it is: {e}", file=sys.stderr)


def record_command_published(state, repo, pr_number):
    """Makes the next publish ask GitHub again, and the next queue make the page due again. Call it after a record
    command's own publish: that one may have been slow and have landed over a newer report. The records of the command are
    saved by then, so a busy lock is no failure of the command."""
    with _or_warn(), state_writer.locked(state) as writer:
        _remember(writer, state, f"{repo}#{pr_number}", {"ask_again": uuid.uuid4().hex})


def forget(state, open_prs):
    """Drops the PRs that are no longer open from triage-reports.json."""
    with _or_warn(), state_writer.locked(state) as writer:
        published = _published(state)
        kept = {key: value for key, value in published.items() if key in open_prs}
        if kept != published:
            writer.write_triage_reports({"prs": kept})
