"""workers.json: the states of a worker's record, and how the PR of a lost or a stopped worker gets back in the queue.
It changes the records it is given and writes no file. Python standard library only.
"""
from __future__ import annotations

import crazy_diamond
import model
import round_counts
import worker_runs

# workers.json record["state"]. MOVED: the worker stopped because someone else pushed to the PR, and no precheck has
# read the new head yet.
QUEUED, RUNNING, MOVED = "queued", "running", "moved"


def live_workers(workers, seen_prs):
    """{key: record} of workers whose PR is still open (in seen.json), or that sort the suggestions left on a merged one.
    Nothing else is left to do on a merged PR."""
    live = {}
    for key, record in workers.items():
        events = record["events"] if key in seen_prs else [e for e in record["events"] if is_merged_event(e)]
        if key in seen_prs or events:
            live[key] = dict(record, events=events)
    return live


def is_merged_event(event):
    return event["action"] == crazy_diamond.OPEN_ISSUES


def has_event(record, ev):
    return any(e["key"] == ev["key"] for e in record["events"])


def add_event(workers, ev, now_iso):
    """Puts an event that starts a worker in the record of its PR in workers, and gives the record."""
    pr = ev["pr"]
    record = workers.get(pr["key"])
    if record is None:
        seq = 1 + max((r.get("seq", 0) for r in workers.values()), default=0)
        record = workers[pr["key"]] = {"state": QUEUED, "seq": seq, "url": pr["url"], "title": pr["title"],
                                       "head_ref": pr["head_ref"], "base_ref": pr["base_ref"], "events": [],
                                       "item": None, "dispatch": None, "queued_at": now_iso}
    if not has_event(record, ev):
        record["events"].append(ev)
        if "lost" in record:
            record["lost"] = record["lost"][-1:]  # new tries, and the next worker still knows that one was lost
    return record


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


def drop_old_failures(cfg, workers, prs):
    """Takes the CI failures of another commit than the head that was read out of the queued records in workers, and the
    records with nothing else too. Returns the keys of their PRs. While a check fails on the head too, they stay, and so
    they do on an excluded PR, whose failures are no events. As in queue_moved, the record of a lost worker stays."""
    dropped = set()
    for pr in prs:
        record = workers.get(pr.key)
        if not record or record["state"] != QUEUED or record.get("lost") or pr.failing or model.is_excluded(cfg, pr):
            continue
        events = [ev for ev in record["events"] if ev["kind"] != "ci_failed" or still_stands(ev, pr)]
        if len(events) == len(record["events"]):
            continue
        dropped.add(pr.key)
        if events:
            record["events"] = events
        else:
            del workers[pr.key]
            print(f"nothing left to do: {pr.key}: its CI failure was of an earlier commit")
    return dropped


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
