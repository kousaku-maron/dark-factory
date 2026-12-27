"""heads.json: what the precheck saw on the head of each PR, for outlook.py. No I/O. Python standard library only."""
from __future__ import annotations

import crazy_diamond
import model
import outlook
import pr_stack
import round_counts
import state_files


def track_heads(prev_heads, prs, now):
    """heads.json's prs for the PRs the search returned: checks_since is when checks were first seen running on this
    head, and unknown_since when GitHub first did not know whether it has a conflict, both without a break until now."""
    heads = {}
    for pr in prs:
        prev = prev_heads.get(pr.key) or {}

        def since(field, on):
            return ((prev.get("head_sha") == pr.head_sha and prev.get(field)) or now.isoformat()) if on else None

        heads[pr.key] = {"head_sha": pr.head_sha, "base_ref": pr.base_ref, "base_sha": pr.base_sha,
                         "head_ref": None if pr.is_fork else pr.head_ref,
                         "checks_since": since("checks_since", pr.ci_running),
                         "unknown_since": since("unknown_since", pr.mergeable == "UNKNOWN")}
    return heads


def add_due(cfg, prs, heads, new_seen, ci_waits, held_changes, rounds_prs, now):
    """Puts on each heads.json entry what outlook.py cannot see in the other files: whether the PR is excluded, whether
    a failed check starts a worker later, whether a conflict that GitHub still works out would, and whether a change that
    a hold keeps unrecorded would."""
    for pr in prs:
        excluded = model.is_excluded(cfg, pr)
        rounds = (rounds_prs.get(pr.key) or {}).get("rounds") or {}

        def starts_worker(kind):
            return (not excluded and cfg.actions[kind] not in (crazy_diamond.IGNORE, crazy_diamond.NOTIFY)
                    and round_counts.bucket_count(rounds, kind) < cfg.round_limits.limit_for(kind))

        head, now_seen = heads[pr.key], new_seen[pr.key]
        due = None
        if starts_worker("ci_failed"):
            if pr.key in ci_waits and any(c.name not in now_seen["ci"]["reported"] for c in pr.failing):
                due = outlook.CI_FAILED
            elif pr.ci_running:
                due = outlook.CI
        may_conflict = (pr.mergeable == "UNKNOWN" and now_seen["mergeable"] != "CONFLICTING" and starts_worker("conflict")
                        and now < state_files.parse_iso(head["unknown_since"]) + pr_stack.WAIT_LIMIT)
        head.update(excluded=excluded, due=due, may_conflict=may_conflict, held_change=pr.key in held_changes)
