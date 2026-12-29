"""The verification-triage: the report about a PR out of every triage entry and question, on the PR or as a page in Notion.
Python standard library only.
"""
from __future__ import annotations

import re
import sys

import crazy_diamond  # noqa: F401  (puts orca/lib on sys.path)
import report_page_text
import report_queue
import state_files
import verification_text
from pr_artifact import PrArtifactError, publish_pr_artifact
from report_pages import Report
from verification_artifacts import parse_iso_timestamp
from verifier_findings import question_context, read_verified_pr

PR_ARTIFACT_IDENTIFIER = "verification-triage"
FULL_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")


def select_triage_commit_oid(entry):
    """Returns commit_sha if 40-char hex, else target_sha if 40-char hex, else None."""
    for key in ("commit_sha", "target_sha"):
        value = entry.get(key)
        if isinstance(value, str) and FULL_SHA_RE.fullmatch(value):
            return value.lower()
    return None


def _triage_sort_key(item):
    index, entry = item
    dt = parse_iso_timestamp(entry.get("recorded_at"))
    ts = dt.timestamp() if dt is not None else float("-inf")
    return (ts, index)


def _about(entries, questions, artifacts_dir, repo, pr_number):
    """(its VerifiedPr, its entries, its questions) of the PR, newest first."""
    def of_pr(items):
        return [item for item in items if item["repo"] == repo and item["pr_number"] == pr_number]

    newest_first = [e for _, e in sorted(enumerate(of_pr(entries)), key=_triage_sort_key, reverse=True)]
    return read_verified_pr(artifacts_dir, repo, pr_number), newest_first, of_pr(questions)[::-1]


def _render(about, artifacts_dir, repo, pr_number):
    verified, entries, questions = about
    return verification_text.render_verification_triage(
        repo, pr_number, verified.title, entries,
        [(q, question_context(artifacts_dir, q, verified.numbers)) for q in questions],
        verified.label_of, verified.artifacts,
    )


def render_verification_triage(entries, questions, artifacts_dir, repo, pr_number):
    """The report of the PR out of every entry and question."""
    return _render(_about(entries, questions, artifacts_dir, repo, pr_number), artifacts_dir, repo, pr_number)


def publish_verification_triage(entries, questions, written, artifacts_dir):
    """Publishes the report of the PR of written, the triage entry or question that changed it, out of every entry
    and question. Returns None, or the error it warned about."""
    repo, pr_number = written["repo"], written["pr_number"]
    markdown = render_verification_triage(entries, questions, artifacts_dir, repo, pr_number)
    try:
        publish_pr_artifact(
            repo,
            pr_number,
            PR_ARTIFACT_IDENTIFIER,
            markdown,
            commit_oid=select_triage_commit_oid(written),
        )
    except PrArtifactError as e:
        print(f"warning: failed to publish PR artifact: {e}", file=sys.stderr)
        return str(e)
    return None


def queue_page(writer, state, written, *, answers=False):
    """Makes the page of the report due that written, a triage entry or question, changes. Call it in the block that saves
    what changed, and before that: a process that dies in between then only makes a page due that is written already.

    What answers a question changes every page of the PR, because the one the owner reads may be about a later commit."""
    reports = state_files.read_json(state.reports, {})
    repo, pr_number = written["repo"], written["pr_number"]
    keys = report_queue.of_pr(reports, repo, pr_number) if answers else []
    for key in keys or [report_queue.key_of(repo, pr_number, select_triage_commit_oid(written) or written["target_sha"])]:
        reports = report_queue.add(reports, key)
    writer.write_reports(reports)


def page(entries, questions, artifacts_dir, key):
    """The Report for that key of reports.json, or None when nothing is saved about its PR."""
    repo, pr_number, sha = report_queue.split_key(key)
    about = _about(entries, questions, artifacts_dir, repo, pr_number)
    verified, records, asked = about
    if not (records or asked or verified.artifacts):
        return None
    result, blocking = verification_text.triage_result(records, asked, verified.artifacts)
    return Report(repo, pr_number, sha, report_page_text.TRIAGE, f"#{pr_number} {verified.title}".rstrip(), result, blocking,
                  _render(about, artifacts_dir, repo, pr_number))
