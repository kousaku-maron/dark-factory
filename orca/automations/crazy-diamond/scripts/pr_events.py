"""Turns what the precheck read into events: what changed on a PR since the last run, and what the owner has to hear of a
round limit, a lost worker, or a hold that ran out. No I/O. Python standard library only.
"""
from __future__ import annotations

import hashlib

import crazy_diamond
import model
import outlook
import pr_stack
import round_counts
import state_files
import worker_queue
import worker_runs


def event(pr, kind, action, discriminator, detail):
    return {"key": f"{pr.key}:{kind}:{discriminator}", "kind": kind, "action": action, "pr": pr.to_dict(),
            "detail": detail}


def ci_failures_wait(cfg, prs, heads, workers, answers, now):
    """The keys of the PRs whose CI failures wait: for the checks that still run, or for the end of a worker that is on
    another head. That worker fixes only the head it started from, so a failure handed to it would be lost."""
    action = cfg.actions["ci_failed"]

    def worker_on_another_head(pr):
        record = workers.get(pr.key)
        return (action != crazy_diamond.NOTIFY and record is not None and record["state"] == worker_queue.RUNNING
                and record.get("start_head_sha") != pr.head_sha and worker_runs.check(record, answers, now)[1] is None)

    def others_run(pr):
        return pr.ci_running and now < state_files.parse_iso(heads[pr.key]["checks_since"]) + pr_stack.WAIT_LIMIT

    return {pr.key for pr in prs if action != crazy_diamond.IGNORE and not model.is_excluded(cfg, pr)
            and (others_run(pr) or worker_on_another_head(pr))}


def reported_failures(seen_pr, pr):
    """The names of the failed checks on the head of the PR that an event had already."""
    ci = seen_pr.get("ci") or {}
    return set(ci.get("reported", [])) if ci.get("sha") == pr.head_sha else set()


def limited_in_queue(cfg, workers, prs, rounds_prs):
    """The limit_reached events of queued PRs that reached the total limit after their changes were routed, which plan
    never sees again. The record keeps its place until the limit is reset. Notes each in rounds_prs as told. As in plan,
    suggestions alone tell nobody."""
    events = []
    for pr in prs:
        record, entry = workers.get(pr.key), rounds_prs[pr.key]
        if (not record or record["state"] != worker_queue.QUEUED or record.get("lost")
                or "total" in entry["limit_notified"] or not outlook.round_limit(cfg, entry)):
            continue
        if all(e["kind"] == "verifier" and not e["detail"]["blocking"] for e in record["events"]):
            continue
        entry["limit_notified"]["total"] = pr.head_sha
        events.append(event(pr, "limit_reached", crazy_diamond.NOTIFY, f"total:{pr.head_sha}", {
            "bucket": "total", "count": round_counts.bucket_count(entry["rounds"], "total"),
            "limit": cfg.round_limits.total, "head_sha": pr.head_sha,
            "blocked_kinds": sorted({e["kind"] for e in record["events"]})}))
    return events


def worker_lost_event(key, record):
    return {"key": f"{key}:worker_lost:{record['lost'][-1]['at']}", "kind": "worker_lost",
            "action": crazy_diamond.NOTIFY, "pr": record["events"][0]["pr"],
            "detail": {"lost": record["lost"], "kinds": sorted({e["kind"] for e in record["events"]})}}


def expired_holds(holds, now):
    return [{"key": f"hold_expired:{hid}@{hold['until']}", "kind": "hold_expired", "action": crazy_diamond.NOTIFY,
             "hold": {k: hold[k] for k in ("repo", "target", "until", "held_at")}}
            for hid, hold in sorted(holds.items()) if state_files.parse_iso(hold["until"]) <= now]


def plan(cfg, viewer, seen_prs, prs, blocked=frozenset(), ci_waits=frozenset(), round_limits=None, rounds_prs=None,
         verifier_artifacts=None):
    """(events, new seen prs, new limit notifications, leftovers) from the last seen state and the PRs the search
    returned. leftovers is {pr key: bucket} of the PRs whose suggestions a round limit kept from a worker, which
    is not a limit notification, and {pr key: crazy_diamond.ISSUE} of those whose suggestions go into an issue. A PR key
    in blocked fires nothing and leaves what would have fired unrecorded, and one in ci_waits does so with its CI failures.
    Pure: no I/O."""
    round_limits = round_limits if round_limits is not None else cfg.round_limits
    rounds_prs = rounds_prs or {}
    verifier_artifacts = verifier_artifacts or {}
    me = crazy_diamond.norm_login(viewer)
    events, new_seen, new_notified, leftovers = [], {}, {}, {}
    for pr in prs:
        prev = seen_prs.get(pr.key) or {}
        found = []

        mergeable = pr.mergeable if pr.mergeable != "UNKNOWN" else prev.get("mergeable", "UNKNOWN")
        if mergeable == "CONFLICTING" and prev.get("mergeable") != "CONFLICTING":
            found.append(("conflict", pr.head_sha, {}))

        reported = reported_failures(prev, pr)
        failing = [c.name for c in pr.failing] if pr.key not in ci_waits else []
        new = [name for name in failing if name not in reported]
        if new:
            found.append(("ci_failed", f"{pr.head_sha}:{','.join(failing)}",
                          {"sha": pr.head_sha, "failed": [{"name": c.name, "url": c.url} for c in pr.failing],
                           "new": new}))

        prev_comments = prev.get("comments") or {}
        comments, targets = dict(prev_comments), []
        for c in pr.comments:
            known = prev_comments.get(c.id)
            author_class = crazy_diamond.MACHINE if c.machine else crazy_diamond.HUMAN
            if cfg.counts(me, c) and (known is None or c.updated_at > known):
                entry = {"id": c.id, "type": c.type, "author": c.author, "class": author_class, "url": c.url,
                         "updated_at": c.updated_at, "edited": known is not None}
                entry.update({k: v for k, v in (("thread_id", c.thread_id), ("path", c.path)) if v})
                targets.append(entry)
            comments[c.id] = max(c.updated_at, known or "")
        if targets:
            digest = hashlib.sha1(",".join(f"{t['id']}@{t['updated_at']}" for t in targets).encode()).hexdigest()
            found.append(("comment", digest[:12], {"comments": targets}))

        prev_verifier_sha = (prev.get("verifier") or {}).get("sha")
        verifier_sha = prev_verifier_sha
        artifact = verifier_artifacts.get(pr.key)
        only_suggestions = bool(artifact) and not artifact["blocking"]
        to_issue = (only_suggestions and cfg.only_suggestions == crazy_diamond.ISSUE
                    and cfg.actions["verifier"] != crazy_diamond.IGNORE)
        if to_issue or (only_suggestions and cfg.actions["verifier"] == crazy_diamond.NOTIFY):
            artifact = None
        if artifact and prev_verifier_sha != pr.head_sha:
            found.append(("verifier", pr.head_sha, artifact))
            verifier_sha = pr.head_sha

        excluded = model.is_excluded(cfg, pr)
        if not excluded and pr.key in blocked:
            if mergeable == "CONFLICTING":
                mergeable = prev.get("mergeable", "UNKNOWN")
            failing, comments, verifier_sha = [], prev_comments, prev_verifier_sha
        elif not excluded:
            if to_issue:
                leftovers[pr.key] = crazy_diamond.ISSUE
            round_entry = rounds_prs.get(pr.key) or {}
            rounds = round_entry.get("rounds") or round_counts.empty_round_counts()
            notified = round_entry.get("limit_notified") or {}
            pr_new_notified = {}
            worker_found = [item for item in found
                            if cfg.actions[item[0]] not in (crazy_diamond.IGNORE, crazy_diamond.NOTIFY)]
            total_count = round_counts.bucket_count(rounds, "total")
            if worker_found and total_count >= round_limits.total:
                blocked_kinds = []
                for kind, disc, detail in found:
                    action = cfg.actions[kind]
                    if action == crazy_diamond.IGNORE:
                        continue
                    if action == crazy_diamond.NOTIFY:
                        events.append(event(pr, kind, action, disc, detail))
                        continue
                    blocked_kinds.append(kind)
                    if kind == "conflict":
                        mergeable = prev.get("mergeable", "UNKNOWN")
                    elif kind == "ci_failed":
                        failing = []
                    elif kind == "verifier":
                        verifier_sha = prev_verifier_sha
                        if only_suggestions:
                            leftovers[pr.key] = "total"
                    elif kind == "comment":
                        for t in detail["comments"]:
                            if t["id"] in prev_comments:
                                comments[t["id"]] = prev_comments[t["id"]]
                            else:
                                comments.pop(t["id"], None)
                if "total" not in notified and not (only_suggestions and blocked_kinds == ["verifier"]):
                    events.append(event(
                        pr,
                        "limit_reached",
                        crazy_diamond.NOTIFY,
                        f"total:{pr.head_sha}",
                        {
                            "bucket": "total",
                            "count": total_count,
                            "limit": round_limits.total,
                            "head_sha": pr.head_sha,
                            "blocked_kinds": sorted(blocked_kinds),
                        },
                    ))
                    pr_new_notified["total"] = pr.head_sha
            else:
                for kind, disc, detail in found:
                    action = cfg.actions[kind]
                    if action == crazy_diamond.IGNORE:
                        continue
                    if action == crazy_diamond.NOTIFY:
                        events.append(event(pr, kind, action, disc, detail))
                        continue
                    if kind == "conflict":
                        count = round_counts.bucket_count(rounds, "conflict")
                        limit = round_limits.limit_for("conflict")
                        if limit is not None and count >= limit:
                            mergeable = prev.get("mergeable", "UNKNOWN")
                            if "conflict" not in notified and "conflict" not in pr_new_notified:
                                events.append(event(
                                    pr,
                                    "limit_reached",
                                    crazy_diamond.NOTIFY,
                                    f"conflict:{pr.head_sha}",
                                    {
                                        "bucket": "conflict",
                                        "count": count,
                                        "limit": limit,
                                        "head_sha": pr.head_sha,
                                        "blocked_kinds": ["conflict"],
                                    },
                                ))
                                pr_new_notified["conflict"] = pr.head_sha
                        else:
                            events.append(event(pr, kind, action, disc, detail))
                    elif kind == "ci_failed":
                        count = round_counts.bucket_count(rounds, "ci_failed")
                        limit = round_limits.limit_for("ci_failed")
                        if limit is not None and count >= limit:
                            failing = []
                            if "ci_failed" not in notified and "ci_failed" not in pr_new_notified:
                                events.append(event(
                                    pr,
                                    "limit_reached",
                                    crazy_diamond.NOTIFY,
                                    f"ci_failed:{pr.head_sha}",
                                    {
                                        "bucket": "ci_failed",
                                        "count": count,
                                        "limit": limit,
                                        "head_sha": pr.head_sha,
                                        "blocked_kinds": ["ci_failed"],
                                    },
                                ))
                                pr_new_notified["ci_failed"] = pr.head_sha
                        else:
                            events.append(event(pr, kind, action, disc, detail))
                    elif kind == "verifier":
                        count = round_counts.bucket_count(rounds, "verifier")
                        limit = round_limits.limit_for("verifier")
                        if limit is not None and count >= limit:
                            verifier_sha = prev_verifier_sha
                            if only_suggestions:
                                leftovers[pr.key] = "verifier"
                            elif "verifier" not in notified and "verifier" not in pr_new_notified:
                                events.append(event(
                                    pr,
                                    "limit_reached",
                                    crazy_diamond.NOTIFY,
                                    f"verifier:{pr.head_sha}",
                                    {
                                        "bucket": "verifier",
                                        "count": count,
                                        "limit": limit,
                                        "head_sha": pr.head_sha,
                                        "blocked_kinds": ["verifier"],
                                    },
                                ))
                                pr_new_notified["verifier"] = pr.head_sha
                        else:
                            events.append(event(pr, kind, action, disc, detail))
                    elif kind == "comment":
                        allowed_targets, blocked_by_bucket = [], {}
                        for t in detail["comments"]:
                            bucket = round_counts.comment_bucket(round_limits, t["author"], t["class"])
                            count = round_counts.bucket_count(rounds, bucket)
                            limit = round_limits.limit_for(bucket)
                            if limit is not None and count >= limit:
                                blocked_by_bucket.setdefault(bucket, []).append(t)
                                if t["id"] in prev_comments:
                                    comments[t["id"]] = prev_comments[t["id"]]
                                else:
                                    comments.pop(t["id"], None)
                            else:
                                allowed_targets.append(t)
                        if allowed_targets:
                            digest = hashlib.sha1(
                                ",".join(f"{t['id']}@{t['updated_at']}" for t in allowed_targets).encode()
                            ).hexdigest()
                            events.append(event(pr, "comment", action, digest[:12], {"comments": allowed_targets}))
                        for bucket, b_targets in sorted(blocked_by_bucket.items()):
                            if bucket not in notified and bucket not in pr_new_notified:
                                count = round_counts.bucket_count(rounds, bucket)
                                limit = round_limits.limit_for(bucket)
                                events.append(event(
                                    pr,
                                    "limit_reached",
                                    crazy_diamond.NOTIFY,
                                    f"{bucket}:{pr.head_sha}",
                                    {
                                        "bucket": bucket,
                                        "count": count,
                                        "limit": limit,
                                        "head_sha": pr.head_sha,
                                        "blocked_kinds": ["comment"],
                                        "blocked_comments": [
                                            {"id": t["id"], "author": t["author"], "class": t["class"], "url": t["url"]}
                                            for t in b_targets
                                        ],
                                    },
                                ))
                                pr_new_notified[bucket] = pr.head_sha
            if pr_new_notified:
                new_notified[pr.key] = pr_new_notified
        seen_entry = {"url": pr.url, "title": pr.title, "head_sha": pr.head_sha, "mergeable": mergeable,
                      "ci": {"sha": pr.head_sha, "reported": sorted(reported | set(failing))},
                      "comments": comments}
        if verifier_sha is not None:
            seen_entry["verifier"] = {"sha": verifier_sha}
        new_seen[pr.key] = seen_entry
    return events, new_seen, new_notified, leftovers
