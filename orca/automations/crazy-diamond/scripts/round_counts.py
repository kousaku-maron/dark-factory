"""rounds.json: how many rounds workers made on a PR, by what woke them, and when the counts start again.
No I/O. Python standard library only.
"""
from __future__ import annotations

import re

from crazy_diamond import LOGIN_RE, MACHINE, OVERRIDE_BUCKET_PREFIX, norm_login
from state_files import now_iso

FIXED_BUCKETS = ("conflict", "ci_failed", "comment.machine", "comment.human", "verifier", "total")


def empty_round_counts():
    return {
        "conflict": 0,
        "ci_failed": 0,
        "comment_machine": 0,
        "comment_human": 0,
        "comment_authors": {},
        "verifier": 0,
        "total": 0,
    }


def empty_round_entry():
    return {
        "rounds": empty_round_counts(),
        "last_worker_head_sha": None,
        "limit_notified": {},
    }


def _copy_round_entry(entry):
    if not isinstance(entry, dict):
        return empty_round_entry()
    raw_rounds = entry.get("rounds") or {}
    rounds = empty_round_counts()
    for key in ("conflict", "ci_failed", "comment_machine", "comment_human", "verifier", "total"):
        rounds[key] = int(raw_rounds.get(key, 0))
    rounds["comment_authors"] = {
        str(k): int(v) for k, v in (raw_rounds.get("comment_authors") or {}).items()
    }
    out = {
        "rounds": rounds,
        "last_worker_head_sha": entry.get("last_worker_head_sha"),
        "limit_notified": dict(entry.get("limit_notified") or {}),
    }
    pending = entry.get("pending_round")
    if isinstance(pending, dict):
        out["pending_round"] = {
            "start_head_sha": pending.get("start_head_sha"),
            "buckets": list(pending.get("buckets") or []),
            "finished_at": pending.get("finished_at"),
        }
    return out


def comment_bucket(round_limits, author, author_class):
    login = norm_login(author)
    if login in round_limits.comment_overrides:
        return f"{OVERRIDE_BUCKET_PREFIX}{login}"
    return "comment.machine" if author_class == MACHINE else "comment.human"


def event_buckets(round_limits, event):
    kind = event.get("kind")
    if kind == "conflict":
        return {"conflict"}
    if kind == "ci_failed":
        return {"ci_failed"}
    if kind == "verifier":
        return {"verifier"}
    if kind == "comment":
        detail = event.get("detail") or {}
        return {
            comment_bucket(round_limits, c.get("author"), c.get("class"))
            for c in detail.get("comments") or []
        }
    return set()


def record_buckets(round_limits, record):
    """The round buckets of every event in a workers.json record."""
    return {bucket for event in record.get("events") or [] for bucket in event_buckets(round_limits, event)}


def bucket_count(rounds, bucket):
    if bucket == "conflict":
        return int(rounds.get("conflict", 0))
    if bucket == "ci_failed":
        return int(rounds.get("ci_failed", 0))
    if bucket == "comment.machine":
        return int(rounds.get("comment_machine", 0))
    if bucket == "comment.human":
        return int(rounds.get("comment_human", 0))
    if bucket == "verifier":
        return int(rounds.get("verifier", 0))
    if bucket == "total":
        return int(rounds.get("total", 0))
    if isinstance(bucket, str) and bucket.startswith(OVERRIDE_BUCKET_PREFIX):
        return int((rounds.get("comment_authors") or {}).get(bucket[len(OVERRIDE_BUCKET_PREFIX):], 0))
    return 0


def increment_rounds(entry, buckets):
    unique = set(buckets)
    if not unique:
        return entry
    rounds = entry.setdefault("rounds", empty_round_counts())
    authors = rounds.setdefault("comment_authors", {})
    for bucket in unique:
        if bucket == "conflict":
            rounds["conflict"] = int(rounds.get("conflict", 0)) + 1
        elif bucket == "ci_failed":
            rounds["ci_failed"] = int(rounds.get("ci_failed", 0)) + 1
        elif bucket == "comment.machine":
            rounds["comment_machine"] = int(rounds.get("comment_machine", 0)) + 1
        elif bucket == "comment.human":
            rounds["comment_human"] = int(rounds.get("comment_human", 0)) + 1
        elif bucket == "verifier":
            rounds["verifier"] = int(rounds.get("verifier", 0)) + 1
        elif bucket.startswith(OVERRIDE_BUCKET_PREFIX):
            login = bucket[len(OVERRIDE_BUCKET_PREFIX):]
            authors[login] = int(authors.get(login, 0)) + 1
    rounds["total"] = int(rounds.get("total", 0)) + 1
    return entry


def parse_bucket(text):
    if not isinstance(text, str) or not text:
        return None
    if text in FIXED_BUCKETS:
        return text
    if text.startswith(OVERRIDE_BUCKET_PREFIX):
        raw_login = text[len(OVERRIDE_BUCKET_PREFIX):]
        if not re.fullmatch(LOGIN_RE, raw_login):
            return None
        return f"{OVERRIDE_BUCKET_PREFIX}{norm_login(raw_login)}"
    return None


def reset_round_entry(entry, bucket=None):
    if bucket is None:
        return empty_round_entry()
    updated = _copy_round_entry(entry)
    rounds = updated["rounds"]
    if bucket == "conflict":
        rounds["conflict"] = 0
    elif bucket == "ci_failed":
        rounds["ci_failed"] = 0
    elif bucket == "comment.machine":
        rounds["comment_machine"] = 0
    elif bucket == "comment.human":
        rounds["comment_human"] = 0
    elif bucket == "verifier":
        rounds["verifier"] = 0
    elif bucket == "total":
        rounds["total"] = 0
    elif bucket.startswith(OVERRIDE_BUCKET_PREFIX):
        rounds["comment_authors"].pop(bucket[len(OVERRIDE_BUCKET_PREFIX):], None)
    updated["limit_notified"].pop(bucket, None)
    return updated


def record_worker_completion(entry, start_head_sha, end_head_sha, buckets):
    updated = _copy_round_entry(entry)
    if end_head_sha:
        updated.pop("pending_round", None)
        if start_head_sha and end_head_sha != start_head_sha:
            increment_rounds(updated, buckets)
        updated["last_worker_head_sha"] = end_head_sha
    elif start_head_sha:
        updated["pending_round"] = {
            "start_head_sha": start_head_sha,
            "buckets": sorted(set(buckets)),
            "finished_at": now_iso(),
        }
    return updated


def reconcile_rounds_for_pr(entry, head_sha, is_running):
    current = _copy_round_entry(entry)
    if is_running:
        return current, "running"
    pending = current.get("pending_round")
    if pending:
        start_sha = pending.get("start_head_sha")
        buckets = pending.get("buckets") or []
        current.pop("pending_round", None)
        if start_sha and head_sha != start_sha:
            increment_rounds(current, buckets)
            action = "resolved_pending_push"
        else:
            action = "resolved_pending_no_push"
        current["last_worker_head_sha"] = head_sha
        return current, action
    last_sha = current.get("last_worker_head_sha")
    if last_sha and head_sha != last_sha:
        return empty_round_entry(), "auto_reset"
    return current, "none"
