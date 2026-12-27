"""The saved verification artifacts of moody-blues: one immutable file per PR head, and its report on the PR.
Python standard library only.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

from artifact_fields import ArtifactError, validate_pr_number, validate_repo, validate_sha
from artifact_input import normalize_artifact
from pr_artifact import PrArtifactError, publish_pr_artifact
from state_files import fsync_dir, remove
from verification_artifacts import list_pr_artifacts
from verification_text import render_verification_report

PR_ARTIFACT_IDENTIFIER = "verification-report"


class ArtifactExistsError(ArtifactError):
    pass


def artifact_filename(repo, pr_number, target_sha):
    validate_repo(repo)
    validate_pr_number(pr_number)
    sha = validate_sha(target_sha)
    owner, name = repo.split("/", 1)
    return f"{owner}__{name}__{pr_number}__{sha}.json"


def artifact_path(artifacts_dir, repo, pr_number, target_sha):
    filename = artifact_filename(repo, pr_number, target_sha)
    base_real = os.path.realpath(artifacts_dir)
    dest = os.path.join(artifacts_dir, filename)
    target_real = os.path.realpath(os.path.join(base_real, filename))
    if os.path.commonpath([base_real, target_real]) != base_real or os.path.dirname(target_real) != base_real:
        raise ArtifactError(f"artifact path escapes artifacts_dir: {filename!r}")
    if os.path.islink(dest):
        raise ArtifactError(f"artifact path must not be a symlink: {filename!r}")
    return dest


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


def write_artifact_atomic(artifacts_dir, artifact):
    """Writes an immutable artifact JSON atomically; raises ArtifactExistsError if already present."""
    os.makedirs(artifacts_dir, exist_ok=True)
    dest = artifact_path(artifacts_dir, artifact["repo"], artifact["pr_number"], artifact["target_sha"])
    if os.path.lexists(dest):
        raise ArtifactExistsError(f"artifact already exists: {os.path.basename(dest)}")
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=artifacts_dir,
            prefix=".tmp-",
            delete=False,
        ) as f:
            tmp = f.name
            json.dump(artifact, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, dest)
        tmp = None
        fsync_dir(artifacts_dir)
    finally:
        if tmp is not None:
            remove(tmp)
    return dest


def save_artifact(artifacts_dir, raw, *, base_sha, publish, publish_seconds=30):
    """Normalizes, saves, and, with publish, publishes an artifact. Returns it with whether it was published."""
    artifact = normalize_artifact(raw, artifacts_dir, base_sha)
    write_artifact_atomic(artifacts_dir, artifact)
    if not publish:
        return artifact
    markdown = render_verification_report(
        artifact, history=list_pr_artifacts(artifacts_dir, artifact["repo"], artifact["pr_number"]))
    try:
        publish_pr_artifact(artifact["repo"], artifact["pr_number"], PR_ARTIFACT_IDENTIFIER, markdown,
                            commit_oid=artifact["target_sha"], timeout=publish_seconds)
    except PrArtifactError as e:
        print(f"warning: failed to publish PR artifact: {e}", file=sys.stderr)
        return dict(artifact, pr_artifact_published=False, pr_artifact_error=str(e))
    return dict(artifact, pr_artifact_published=True)
