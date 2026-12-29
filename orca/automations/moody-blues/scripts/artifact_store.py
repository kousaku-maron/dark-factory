"""The saved verification artifacts of moody-blues: one immutable file per PR head, and where its report goes. Beside them,
the original of each review: the JSON the review ended with, as the worker got it. Nothing here opens one, so no report
has anything of it.
Python standard library only.
"""
from __future__ import annotations

import os
import sys

import state_files
from artifact_fields import ArtifactError, validate_pr_number, validate_repo, validate_sha
from artifact_input import normalize_artifact
from moody_blues import REVIEWS
from pr_artifact import PrArtifactError, publish_pr_artifact
from report_queue import add, key_of
from report_to import NOTION
from verification_artifacts import earlier_findings, list_pr_artifacts, standing_findings
from verification_text import render_verification_report

PR_ARTIFACT_IDENTIFIER = "verification-report"


def artifact_filename(repo, pr_number, target_sha):
    validate_repo(repo)
    validate_pr_number(pr_number)
    sha = validate_sha(target_sha)
    owner, name = repo.split("/", 1)
    return f"{owner}__{name}__{pr_number}__{sha}.json"


def _path_in(folder, filename, what):
    base_real = os.path.realpath(folder)
    dest = os.path.join(folder, filename)
    target_real = os.path.realpath(os.path.join(base_real, filename))
    if os.path.commonpath([base_real, target_real]) != base_real or os.path.dirname(target_real) != base_real:
        raise ArtifactError(f"{what} path escapes its folder: {filename!r}")
    if os.path.islink(dest):
        raise ArtifactError(f"{what} path must not be a symlink: {filename!r}")
    return dest


def artifact_path(artifacts_dir, repo, pr_number, target_sha):
    return _path_in(artifacts_dir, artifact_filename(repo, pr_number, target_sha), "artifact")


def original_path(originals_dir, repo, pr_number, target_sha, review):
    if review not in REVIEWS:
        raise ArtifactError(f"review: must be one of {', '.join(REVIEWS)}, got {review!r}")
    stem = artifact_filename(repo, pr_number, target_sha).removesuffix(".json")
    return _path_in(originals_dir, f"{stem}__{review}.json", "original")


def resolve_previous_artifact(artifacts_dir, repo, pr_number, current_head_sha):
    current_lower = current_head_sha.lower()
    for data in list_pr_artifacts(artifacts_dir, repo, pr_number):
        if data["target_sha"].lower() != current_lower:
            return data
    return None


def resolve_review_mode(artifacts_dir, repo, pr_number, current_head_sha):
    prev = resolve_previous_artifact(artifacts_dir, repo, pr_number, current_head_sha)
    if prev is None:
        return ("full", None)
    return ("incremental", prev["target_sha"].lower())


def artifacts_until(artifacts_dir, repo, pr_number, head_sha):
    """The artifacts of the PR from the one of that commit back, newest first, or [] when the commit has none."""
    artifacts = list_pr_artifacts(artifacts_dir, repo, pr_number)
    at = next((i for i, a in enumerate(artifacts) if a["target_sha"].lower() == head_sha.lower()), len(artifacts))
    return artifacts[at:]


def standing_severities(artifacts):
    """The severity of each finding that may still be wrong at the newest of these artifacts. Its own verdict is not
    enough: a clean base merge has no findings while an earlier one still stands."""
    standing = standing_findings(artifacts[0], artifacts[1:])
    return [e.finding.get("severity") for e in earlier_findings(artifacts) if e.fingerprint in standing]


def _require_originals(originals_dir, artifact):
    head = (artifact["repo"], artifact["pr_number"], artifact["target_sha"])
    missing = [skill for skill in artifact["skills_run"]
               if skill in REVIEWS and not os.path.lexists(original_path(originals_dir, *head, skill))]
    if missing:
        raise ArtifactError("\n".join(
            f"skills_run: the original of {review} is not saved for this head; save the JSON the review ended with first: "
            f"state.py write-original {' '.join(map(str, head))} {review}" for review in missing))


def save_artifact(writer, state, artifacts_dir, originals_dir, raw, *, base_sha, report_to):
    """Normalizes and saves an artifact, and returns it. Its finding numbers depend on the artifacts saved so far, so both
    happen under the lock of the writer. When reports go to Notion, its page is due from now on, and also when report_to is
    None: the config cannot be read, and send_reports.py looks at the one that is there when it runs."""
    artifact = normalize_artifact(raw, artifacts_dir, base_sha)
    _require_originals(originals_dir, artifact)
    repo, pr_number, sha = artifact["repo"], artifact["pr_number"], artifact["target_sha"]
    path = artifact_path(artifacts_dir, repo, pr_number, sha)
    if report_to is None or report_to.to == NOTION:
        # Before the artifact: a run that dies in between leaves a report of nothing, which is dropped, and none is lost.
        reports = state_files.read_json(state.reports) or {}
        writer.write_reports(add(reports, key_of(repo, pr_number, sha)))
    writer.write_artifact(path, artifact)
    return artifact


def publish_artifact(artifacts_dir, artifact, *, seconds=30):
    """Publishes a saved artifact on its PR, and returns it with whether that worked. It waits for GitHub, so call it
    without the lock."""
    markdown = render_verification_report(
        artifact, history=list_pr_artifacts(artifacts_dir, artifact["repo"], artifact["pr_number"]))
    try:
        publish_pr_artifact(artifact["repo"], artifact["pr_number"], PR_ARTIFACT_IDENTIFIER, markdown,
                            commit_oid=artifact["target_sha"], timeout=seconds)
    except PrArtifactError as e:
        print(f"warning: failed to publish PR artifact: {e}", file=sys.stderr)
        return dict(artifact, pr_artifact_published=False, pr_artifact_error=str(e))
    return dict(artifact, pr_artifact_published=True)
