"""rounds.json: how many rounds workers made on a PR, by what woke them, and when the counts start again.
No I/O. Python standard library only.
"""
from __future__ import annotations

import datetime
import re

from crazy_diamond import LOGIN_RE, MACHINE, OVERRIDE_BUCKET_PREFIX, norm_login
from state_files import now_iso, parse_iso

# How long GitHub may still give the head from before a push.
GITHUB_LAG = datetime.timedelta(minutes=5)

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
    if entry.get("worker_push"):
        out["worker_push"] = dict(entry["worker_push"])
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
    if end_head_sha and end_head_sha == updated["last_worker_head_sha"]:
        return updated  # nothing new was pushed, or this push is counted and `state.py done` died before it was through
    if end_head_sha and start_head_sha and end_head_sha != start_head_sha:
        updated, _ = _settle(updated, start_head_sha)  # it pushed onto this head, so the PR was there
        increment_rounds(updated, buckets)
        updated.update(last_worker_head_sha=end_head_sha, worker_push={"from": start_head_sha, "at": now_iso()})
    elif end_head_sha:
        # A worker that pushed nothing may have started on a head from before the last push.
        if not updated["last_worker_head_sha"] and "pending_round" not in updated:
            updated["last_worker_head_sha"] = end_head_sha
    elif start_head_sha:
        updated["pending_round"] = {
            "start_head_sha": start_head_sha,
            "buckets": sorted(set(buckets)),
            "finished_at": now_iso(),
        }
    return updated


def ended_since(before, entries):
    """The keys of the PRs whose entry is another one than in before, which was read before GitHub was: a worker ended in
    between, so the head that GitHub gave may be from before its push."""
    return {key for key, entry in entries.items() if entry != before.get(key)}


def push_unread(entry, head_sha, now):
    """True while head_sha, the head that a precheck read, may be from before the last worker's push, because no precheck
    has read the PR since `state.py done` recorded that push."""
    push = (entry or {}).get("worker_push")
    return bool(push) and head_sha != entry["last_worker_head_sha"] and now < parse_iso(push["at"]) + GITHUB_LAG


def reconcile_rounds_for_pr(entry, head_sha, was_running, now):
    """(the entry after this precheck, what it did). was_running: a worker was on the PR when its head was read."""
    current = _copy_round_entry(entry)
    if was_running:
        return current, "running"
    push = current.get("worker_push")
    if push and head_sha == push["from"] and now < parse_iso(push["at"]) + GITHUB_LAG:
        return current, "github_lags"
    return _settle(current, head_sha)


def _settle(current, head_sha):
    """(the entry, what changed) once it is certain that the PR is on this head and no worker is on the PR."""
    current.pop("worker_push", None)
    pending = current.pop("pending_round", None)
    last_sha = current["last_worker_head_sha"]
    if head_sha == last_sha:
        return current, "none"
    start_sha = pending["start_head_sha"] if pending else head_sha
    action = "none"
    if last_sha and start_sha != last_sha:
        current, action = empty_round_entry(), "auto_reset"
    if pending:
        if head_sha != start_sha:
            increment_rounds(current, pending["buckets"])
        current["last_worker_head_sha"] = head_sha
    return current, action
