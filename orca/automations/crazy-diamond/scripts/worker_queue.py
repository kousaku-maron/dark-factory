"""workers.json: the states of a worker's record, and how the PR of a lost or a stopped worker gets back in the queue.
It changes the records it is given and writes no file. Python standard library only.
"""
from __future__ import annotations

import model
import round_counts
import worker_runs

# workers.json record["state"]. MOVED: the worker stopped because someone else pushed to the PR, and no precheck has
# read the new head yet.
QUEUED, RUNNING, MOVED = "queued", "running", "moved"


def live_workers(workers, seen_prs):
    """{key: record} of workers whose PR is still open (in seen.json)."""
    return {k: r for k, r in workers.items() if k in seen_prs}


def has_event(record, ev):
    return any(e["key"] == ev["key"] for e in record["events"])


def without_run(record, state, now):
    """The record of a worker that ended with its work open: in this state, in its old place in the queue."""
    kept = {k: v for k, v in record.items()
            if k not in ("run", "started_at", "asked_at", "silent_since", "ended_at", "start_head_sha")}
    return dict(kept, state=state, dispatch=None, queued_at=now.isoformat())


def queue_again(record, why, now):
    """The record of a lost worker, back in its place in the queue."""
    return dict(without_run(record, QUEUED, now),
                lost=[*record.get("lost", []), {"dispatch": record["dispatch"], "at": now.isoformat(), "why": why}])


def still_stands(ev, pr):
    """True when an event of a worker that stopped is still there on the head this precheck read."""
    if ev["kind"] == "conflict":
        return pr.mergeable != "MERGEABLE"  # UNKNOWN: GitHub works it out again after a push
    return ev["kind"] == "comment" or ev["detail"]["sha"] == pr.head_sha


def queue_moved(cfg, workers, prs, before):
    """Queues the PR of each worker that stopped because someone else pushed, in workers, with the changes that still
    stand. before is workers.json from before prs were read: a worker that stopped later may have seen a newer head than
    prs has."""
    for pr in prs:
        record = workers.get(pr.key)
        if (not record or record["state"] != MOVED
                or (before.get(pr.key) or {}).get("moved") != record["moved"]):
            continue
        events = [ev for ev in record["events"] if still_stands(ev, pr)]
        if not events and record.get("lost"):
            events = record["events"]  # the next worker still has to carry up what the lost one may have pushed
        excluded = model.is_excluded(cfg, pr)
        if excluded or not events:
            del workers[pr.key]
            print(f"nothing left to do: {pr.key}: {'excluded' if excluded else 'someone else pushed'}")
            continue
        workers[pr.key] = dict(record, state=QUEUED, events=[dict(ev, pr=pr.to_dict()) for ev in events])
        print(f"queued again: {pr.key}: someone else pushed while its worker ran")


def check_workers(cfg, workers, rounds_prs, answers, now):
    """Puts the PR of each lost worker back in the queue, in workers and rounds_prs."""
    for key, record in workers.items():
        if record["state"] != RUNNING:
            continue
        workers[key], why = worker_runs.check(record, answers, now)
        if why is None:
            continue
        workers[key] = queue_again(record, why, now)
        # As after `state.py done` without a head: reconcile_rounds_for_pr counts the round if the worker pushed.
        rounds_prs[key] = round_counts.record_worker_completion(
            rounds_prs.get(key), record.get("start_head_sha"), None,
            round_counts.record_buckets(cfg.round_limits, record))
        print(f"queued again: {key}: {why}")
