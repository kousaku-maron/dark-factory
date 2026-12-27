"""What the two verifier logs share, verifier-triage.jsonl and verifier-questions.jsonl: what each line starts with, and
how lines are read and appended. Python standard library only.
"""
from __future__ import annotations

import json
import os
import re
import sys

from crazy_diamond import REPO_RE
from record_fields import TriageError
from state_files import parse_iso

SAFE_PATH_PART_RE = r"[A-Za-z0-9._-]+"
TRIAGE_SCHEMA_VERSION = 1
BLOCKING, SUGGESTION = "blocking", "suggestion"
FINGERPRINT_RE = re.compile(r"^[0-9a-f]{16,64}$")


def safe_path_part(value):
    return isinstance(value, str) and value not in ("", ".", "..") and bool(re.fullmatch(SAFE_PATH_PART_RE, value))


def check_log_head(raw):
    """Checks what every line of a verifier log starts with, or raises TriageError."""
    schema_version = raw["schema_version"]
    if isinstance(schema_version, bool) or not isinstance(schema_version, int) or schema_version != TRIAGE_SCHEMA_VERSION:
        raise TriageError(f"schema_version must be {TRIAGE_SCHEMA_VERSION}, got {schema_version!r}")

    recorded_at = raw["recorded_at"]
    if not isinstance(recorded_at, str) or not recorded_at.strip():
        raise TriageError(f"recorded_at must be a non-empty ISO timestamp, got {recorded_at!r}")
    try:
        parse_iso(recorded_at)
    except (ValueError, TypeError):
        raise TriageError(f"recorded_at is not a valid ISO timestamp: {recorded_at!r}") from None

    repo = raw["repo"]
    if not isinstance(repo, str) or not re.fullmatch(REPO_RE, repo):
        raise TriageError(f"repo must be OWNER/REPO, got {repo!r}")
    owner, repo_name = repo.split("/", 1)
    if owner in (".", "..") or repo_name in (".", ".."):
        raise TriageError(f"repo segments must not be '.' or '..', got {repo!r}")

    pr_number = raw["pr_number"]
    if isinstance(pr_number, bool) or not isinstance(pr_number, int) or pr_number < 1:
        raise TriageError(f"pr_number must be an integer >= 1, got {pr_number!r}")


def check_log_source(raw):
    """Checks which verifier artifact a line of a verifier log is about, or raises TriageError."""
    if not safe_path_part(raw["target_sha"]):
        raise TriageError(f"target_sha is not a safe identifier: {raw['target_sha']!r}")
    if not safe_path_part(raw["artifact"]):
        raise TriageError(f"artifact must be a safe basename without path separators: {raw['artifact']!r}")


def read_jsonl(path, what, parse):
    """Reads parse(value) of each line, warning about and skipping a line that is not JSON or that parse rejects."""
    entries = []
    try:
        with open(path, "rb") as f:
            for lineno, raw_line in enumerate(f, 1):
                try:
                    text = raw_line.decode("utf-8").strip()
                    if text:
                        entries.append(parse(json.loads(text)))
                except (ValueError, TriageError) as e:
                    print(f"warning: skipping invalid {what} at line {lineno}: {e}", file=sys.stderr)
    except FileNotFoundError:
        return []
    return entries


def append_jsonl(path, entries):
    """Appends the entries as JSONL lines in one flushed, fsynced write. A line a crash cut off stays a line of
    its own, so it does not swallow the first entry."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    text = "".join(json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
                   for entry in entries)
    with open(path, "ab+") as f:
        if f.tell():
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                text = "\n" + text
        f.write(text.encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())
