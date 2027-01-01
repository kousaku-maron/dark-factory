#!/usr/bin/env python3
"""Finds changes on your open PRs without running a model, and writes <state>/pending.json.

    precheck.py [--home DIR] [--agent ID]

One `gh api graphql` call reads the newest open PRs of the configured `authors` (default: you) in the configured
repositories. A PR from a fork counts only when it is yours. When a PR has more than 100 checks, further calls read the
rest. A commit status that an Automation wrote is no check here. A conflict, a CI failure not reported yet for the head
commit, a new or edited comment, and (when `verifier_artifacts_dir` is configured) a verifier artifact for the head
commit with blocking findings or suggestions left to triage each become an event with the action the config names.
Only comments that replies' include and exclude let through count, and each carries the replies its worker may make; a
second call checks team membership only when an org/team override needs it. The first run records what is there now and
wakes nobody.

At a round limit the owner is told once, except when only suggestions are waiting: those go to
verifier-triage.jsonl as not_triaged. When a verified head has past findings, or has findings but nothing for a
worker, it publishes the verification-triage on that commit (standing_triage.py). With `report_to: notion`, that is a page in
Notion: each run first starts send_reports.py when one is due, or while the columns in Notion are wrong, and never waits
for it.

With `only_suggestions: issue`, a head whose verification has suggestions and nothing that blocks wakes nobody either. Its
suggestions are recorded in the same way. When the PR is merged and some of them are left, that is one event for a worker,
which sorts them (merged_suggestions.py). Each run first starts suggestion_issues.py when an issue that a worker recorded is
not on GitHub yet, and never waits for it.

A PR that is held (state.py hold) wakes nobody: its changes stay unrecorded and fire on the first run after the hold.
A hold that has run out becomes a hold_expired event. While checks run on a head, its CI failures wait in the same way,
for 6 hours at most, so that one event has them all. Those of a head that a running worker made wait for its end.

A reply that is decided and still not on GitHub becomes a replies_left event, once while the PR is open and once after it
was merged or closed (reply_leftovers.py). It is looked up in the call that asks what became of a PR the search no longer
returns; only when there is no such PR does the lookup cost a call, one for all replies that turned up in that run.

With `ci_reruns`, a run of GitHub Actions in which only the setup failed is started again once, and its failures wait for
the result (ci_reruns.py). That takes a call for each run with a new failure, and for each that failed only because jobs
were cancelled, until it is decided.

It asks Orca about the workers that workers.json says run (worker_runs.py). The PR of a worker that ended without its
report handled is queued again, and after too many of them it goes to the owner as a worker_lost event. The PR of a
worker that stopped because someone else pushed is queued again too, with the changes that are still there.

A queued PR that may start wakes an agent only when this machine has room for one more worker
(machine_gate.py, which writes in a folder of its own under /tmp).

It writes outlook.json for moody-blues once all its other files are written (outlook.py).

With `publish_commit_status`, the last thing it does is to write a commit status on the head of each PR where GitHub has
another one (pr_statuses.py). It reads all comments of the PRs for that, in further calls when there are many, and saves the
unfinished ones as `open_comments` in seen.json. While an agent run keeps the precheck busy, it still reads GitHub, and only takes back
a success that no longer holds.

Exit codes: 0 wrote pending.json; 1 nothing to do, busy, or baseline recorded; 2 usage; 10 config;
11 gh auth; 12 GitHub API or gh failure; 13 a commit status cannot be written, and nothing else is to do. A stop
(10 and up) is printed as `stopped (<code> <kind>): <message>` and written to <state>/stop.json. 14 is no stop and not in
stop.json: it takes the place of 1 while <state>/columns.json says that the columns in Notion are wrong, and
`columns (14): <message>` says what the owner has to change.
"""
from __future__ import annotations

import dataclasses
import datetime
import os
import random
import sys
import time
from collections.abc import Callable

import ci_reruns
import cli_args
import crazy_diamond
import github
import machine_gate
import merged_suggestions
import model
import outlook
import pr_events
import pr_heads
import pr_holds
import pr_search
import pr_statuses
import reply_ledger
import reply_leftovers
import round_counts
import send_reports
import standing_triage
import state_files
import state_writer
import suggestion_issues
import verification_text
import verifier_findings
import verifier_log
import verifier_questions
import verifier_triage
import worker_queue
import worker_runs
from report_to import NONE, NOTION, public_problem

BUSY_PROCESSING_SECONDS = 60 * 60
BUSY_PENDING_SECONDS = 15 * 60
PUBLISH_TIMEOUT_SECONDS = 10
STOP_CODES = {"config": 10, "auth": 11, "api": 12, "status": 13}
WRONG_COLUMNS = 14


class Stop(Exception):
    def __init__(self, kind, message, *, cannot_start=False):
        super().__init__(message)
        self.kind = kind
        self.code = STOP_CODES[kind]
        self.message = message
        self.cannot_start = cannot_start  # no worker can start with this config


@dataclasses.dataclass(frozen=True)
class Outcome:
    """How a run ended that did not stop."""
    code: int  # 0 or 1
    busy: bool = False
    judged: pr_statuses.Judged | None = None  # when the run judged the PRs


def leftover_entries(cfg, state, artifacts, prs, leftovers, rounds_prs):
    """A not_triaged entry for each suggestion of the PRs in leftovers (pr_events.plan) that has no entry yet, or that was
    found again after the fix or the question its latest one is about, so a run every minute writes it once. A suggestion
    left at a round limit gets another when the setting now leaves it for an issue, and the reverse, because the report
    tells the owner the reason of the latest."""
    entries = verifier_triage.read_log(state.verifier_triage) if leftovers else []
    latest, new = {(e["repo"], e["pr_number"], e["fingerprint"]): e for e in entries}, []
    for pr in prs:
        bucket = leftovers.get(pr.key)
        if bucket is None:
            continue
        if bucket == crazy_diamond.ISSUE:
            reason = verification_text.LEFT_FOR_ISSUE
        else:
            count = round_counts.bucket_count(rounds_prs[pr.key]["rounds"], bucket)
            limit = cfg.round_limits.limit_for(bucket)
            if count < limit:
                continue  # reset since plan read the counts: the suggestions fire on the next run
            reason = f"round limit reached before a worker looked at it: {bucket} {count}/{limit}"
        artifact = artifacts[pr.key]
        for finding in artifact["suggestions"]:
            key = (pr.repo, pr.number, finding["fingerprint"])
            known = latest.get(key)
            if known and known["disposition"] == verifier_triage.NOT_TRIAGED:
                if (known["reason"] == verification_text.LEFT_FOR_ISSUE) == (bucket == crazy_diamond.ISSUE):
                    continue
            elif known and known["recorded_at"] != (
                    finding.get("fixed_before") or finding.get("asked_before") or {}).get("recorded_at"):
                continue  # decided since the artifacts were read
            latest[key] = verifier_triage.validate_entry({
                "schema_version": verifier_log.TRIAGE_SCHEMA_VERSION,
                "recorded_at": state_files.now_iso(),
                "repo": pr.repo,
                "pr_number": pr.number,
                "target_sha": artifact["sha"],
                "artifact": os.path.basename(artifact["artifact"]),
                "fingerprint": finding["fingerprint"],
                "severity": verifier_log.SUGGESTION,
                "disposition": verifier_triage.NOT_TRIAGED,
                "actor": verifier_triage.PRECHECK,
                "reason": reason,
                "commit_sha": None,
            })
            new.append(latest[key])
    return new


def publish_standing(cfg, state, prs, new_seen):
    """Publishes the report of each PR whose head has past findings, or findings but none for a worker. Call it once the
    state files are written: the Automation kills a precheck that runs too long, and a kill must not lose an event."""
    if cfg.report_to.to == NONE or not cfg.verifier_artifacts_dir or cfg.actions["verifier"] == crazy_diamond.IGNORE:
        return
    standing_triage.forget(state, new_seen)
    stop_at = time.monotonic() + PUBLISH_TIMEOUT_SECONDS
    for pr in random.sample(prs, len(prs)):  # so that one PR GitHub is slow on does not keep the others out
        left = stop_at - time.monotonic()
        if left <= 0:
            return  # a later run goes on
        if model.is_excluded(cfg, pr):
            continue
        if cfg.report_to.to == NOTION:
            standing_triage.queue(state, cfg.verifier_artifacts_dir, pr.repo, pr.number, pr.head_sha)
        else:
            standing_triage.publish(state, cfg.verifier_artifacts_dir, pr.repo, pr.number, pr.head_sha, left)


def add_replies(replies, events):
    """Puts on each comment of each comment event the replies its worker may make, {kind: value}."""
    comments = [c for e in events if e["kind"] == "comment" for c in e["detail"]["comments"]]
    policies = github.reply_policies(replies, comments)
    for c in comments:
        c["replies"] = policies[c["id"]]


def age(path):
    try:
        return time.time() - os.path.getmtime(path)
    except FileNotFoundError:
        return None


def agent_works(state):
    """True while an agent works on processing.json. One that did not touch it for an hour is dead."""
    processing = age(state.processing)
    return processing is not None and processing < BUSY_PROCESSING_SECONDS


def busy(state):
    """True while an agent works on processing.json or is about to claim pending.json."""
    if agent_works(state):
        return True
    pending = age(state.pending)
    return pending is not None and pending < BUSY_PENDING_SECONDS


def check_can_start(cfg, home, agent=None):
    """Raises Stop when no worker can start with this config."""
    try:
        crazy_diamond.resolve_worker_launch(cfg, home, (), agent=agent, check_quota=False)
    except crazy_diamond.ConfigError as e:
        raise Stop("config", str(e), cannot_start=True) from None
    problem = public_problem(cfg.report_to, cfg.repositories)
    if problem:
        raise Stop("config", problem, cannot_start=True)


@dataclasses.dataclass(frozen=True)
class Read:
    """What GitHub, Orca, and the state files said before the run took the lock to save, and what plan made of it."""
    now: datetime.datetime
    searched: pr_search.Found  # the open PRs
    seen: dict | None  # seen.json; None on the first run, which only has new_seen, heads, and prev_heads besides
    prev_heads: dict
    heads: dict
    new_seen: dict
    holds: dict = dataclasses.field(default_factory=dict)
    blocked: set = dataclasses.field(default_factory=set)
    held_changes: set = dataclasses.field(default_factory=set)
    events: list = dataclasses.field(default_factory=list)
    new_notified: dict = dataclasses.field(default_factory=dict)
    leftovers: dict = dataclasses.field(default_factory=dict)
    artifacts: dict = dataclasses.field(default_factory=dict)
    triage: list = dataclasses.field(default_factory=list)
    questions: list = dataclasses.field(default_factory=list)  # verifier_questions.fold
    replies: dict = dataclasses.field(default_factory=dict)
    quiet: set = dataclasses.field(default_factory=set)
    found_replies: dict = dataclasses.field(default_factory=dict)
    merged: list = dataclasses.field(default_factory=list)  # the nodes of the PRs that were merged since the last run
    workers_before: dict = dataclasses.field(default_factory=dict)
    rounds_before: dict = dataclasses.field(default_factory=dict)
    answers: dict = dataclasses.field(default_factory=dict)
    plan: Callable | None = None  # plan(blocked): pr_events.plan of the same PRs


def read_all(cfg, state, *, dry_run=False):
    """The Read of now, or raises Stop. It saves nothing but which CI runs it started again, and with dry_run it starts none."""
    now = state_files.utcnow()
    # Read before GitHub: a head it gives may be from before the push of a worker whose end is recorded after this.
    workers_before = state_files.read_json(state.workers, {}) or {}
    rounds_before = read_rounds(state)
    running_records = [r for r in workers_before.values() if r["state"] == worker_queue.RUNNING]
    answers = worker_runs.ask_orca(running_records, now)
    try:
        read = pr_search.read_open(cfg)
        prs = read.prs
        seen = state_files.read_json(state.seen)
        prev_heads = (state_files.read_json(state.heads) or {}).get("prs") or {}
        holds = (state_files.read_json(state.holds) or {}).get("holds") or {}
        triage_entries = verifier_triage.read_log(state.verifier_triage)
        questions = verifier_questions.fold(verifier_questions.read_log(state.verifier_questions), triage_entries)
        verifier_artifacts = verifier_findings.load_verifier_artifacts(cfg, prs, triage_entries, questions)
        if seen is None:
            _, new_seen, _, _ = pr_events.plan(cfg, read.viewer, {}, prs, verifier_artifacts=verifier_artifacts)
            return Read(now=now, searched=read, seen=None, prev_heads=prev_heads, new_seen=new_seen,
                        heads=pr_heads.track_heads(prev_heads, prs, now))
        with state_writer.locked(state, dry_run=dry_run):
            workers_now = state_files.read_json(state.workers, {}) or {}
            rounds_now = read_rounds(state)
            ended = round_counts.ended_since(rounds_before, rounds_now)
            reconciled_snapshot, old_reads = {}, set(ended)
            for pr in prs:
                reconciled_snapshot[pr.key], did = round_counts.reconcile_rounds_for_pr(
                    rounds_now.get(pr.key),
                    pr.head_sha,
                    pr.key in ended or (workers_now.get(pr.key) or {}).get("state") == worker_queue.RUNNING,
                    now,
                )
                if did == "github_lags":
                    old_reads.add(pr.key)
        blocked = {pr.key for pr in prs if pr_holds.blocked(pr.key, pr.head_ref, holds, now)}
        # The head of a PR in old_reads may be from before a worker's push, so the work that was read there waits for a
        # later run. A conflict that is gone is recorded: the next one must be news.
        known_prs = [dataclasses.replace(pr, mergeable="UNKNOWN")
                     if pr.key in old_reads and pr.mergeable == "CONFLICTING" else pr for pr in prs]
        heads = pr_heads.track_heads(prev_heads, known_prs, now)
        ci_waits = pr_events.ci_failures_wait(cfg, prs, heads, workers_now, answers, now) | old_reads
        ci_waits |= ci_reruns.rerun(cfg, state, [pr for pr in prs if pr.key not in ci_waits | blocked],
                                    seen.get("prs") or {}, now, dry_run=dry_run)
        known_artifacts = {key: found for key, found in verifier_artifacts.items() if key not in old_reads}

        def planned(blocked):
            return pr_events.plan(cfg, read.viewer, seen.get("prs") or {}, known_prs, blocked, ci_waits,
                                  round_limits=cfg.round_limits, rounds_prs=reconciled_snapshot,
                                  verifier_artifacts=known_artifacts)

        events, new_seen, new_notified, leftovers = planned(blocked)
        held_changes = blocked & {e["pr"]["key"] for e in planned(frozenset())[0] if outlook.starts_worker(e)}
        pr_heads.add_due(cfg, known_prs, heads, new_seen, ci_waits, held_changes, reconciled_snapshot, now)
        add_replies(cfg.replies, events)
        replies = reply_ledger.load(state)
        quiet = blocked | {pr.key for pr in prs if model.is_excluded(cfg, pr)}
        found, merged = pr_search.confirm_missing(cfg, seen.get("prs") or {}, new_seen, reply_leftovers.to_check(
            replies, state_files.read_json(state.reply_notices, {}), {pr.key for pr in prs}, quiet, now))
    except github.GhError as e:
        raise Stop(e.kind, e.message) from None
    # A PR the search missed that is still open keeps its entry, but no precheck turns a change on it into an event.
    heads = {**{key: dict(head, excluded=True, due=None, may_conflict=False, held_change=False)
                for key, head in prev_heads.items()}, **heads}
    events += pr_events.expired_holds(holds, now)
    events += merged_suggestions.events(cfg, merged, triage_entries)
    return Read(now=now, searched=read, seen=seen, prev_heads=prev_heads, heads=heads, new_seen=new_seen, holds=holds,
                blocked=blocked, held_changes=held_changes, events=events, new_notified=new_notified,
                leftovers=leftovers, artifacts=verifier_artifacts, triage=triage_entries, questions=questions, replies=replies,
                quiet=quiet, found_replies=found, merged=merged, workers_before=workers_before, rounds_before=rounds_before,
                answers=answers, plan=planned)


@dataclasses.dataclass(frozen=True)
class Settled:
    """What a Read makes of the records as they are under the lock."""
    events: list
    notices: dict
    workers: dict
    dropped: set         # the PRs whose old CI failures left the queue
    rounds: dict
    told_before: dict    # {pr key: limit_notified without what events tell of}
    not_triaged: list    # new entries of verifier-triage.jsonl


def settle(cfg, state, read):
    """The Settled of now. Call it with the lock held, and save in the same block. It saves nothing itself."""
    now, prs, open_keys = read.now, read.searched.prs, {pr.key for pr in read.searched.prs}
    notices = state_files.read_json(state.reply_notices, {})
    reply_leftovers.check(read.replies, notices, read.found_replies, now)
    events = read.events + reply_leftovers.events(read.replies, notices, open_keys, read.quiet, now)
    raw_workers = state_files.read_json(state.workers, {}) or {}
    rounds_prs = read_rounds(state)
    ended = round_counts.ended_since(read.rounds_before, rounds_prs)
    worker_queue.check_workers(cfg, raw_workers, rounds_prs, read.answers, now)
    worker_queue.queue_moved(cfg, raw_workers, prs, read.workers_before)
    dropped = worker_queue.drop_old_failures(cfg, raw_workers, prs)
    reconciled_prs = dict(rounds_prs)
    reconcile_actions = {}
    for pr in prs:
        was_running = pr.key in ended or (raw_workers.get(pr.key) or {}).get("state") == worker_queue.RUNNING
        updated, reason = round_counts.reconcile_rounds_for_pr(rounds_prs.get(pr.key), pr.head_sha, was_running, now)
        reconciled_prs[pr.key] = updated
        reconcile_actions[pr.key] = reason
    told_before = {key: dict(entry.get("limit_notified") or {}) for key, entry in reconciled_prs.items()}
    dropped_limit_events = set()
    for pr_key, bucket_map in read.new_notified.items():
        entry = reconciled_prs.get(pr_key)
        if not entry or pr_key in ended or reconcile_actions.get(pr_key) == "auto_reset":
            dropped_limit_events.update((pr_key, bucket) for bucket in bucket_map)
            continue
        rounds = entry.get("rounds") or {}
        notified = entry.setdefault("limit_notified", {})
        for bucket, head_sha in bucket_map.items():
            limit = cfg.round_limits.limit_for(bucket)
            count = round_counts.bucket_count(rounds, bucket)
            if limit is not None and count >= limit:
                notified[bucket] = head_sha
            else:
                dropped_limit_events.add((pr_key, bucket))
    may_tell = [pr for pr in prs if pr.key not in read.blocked and not read.heads[pr.key]["excluded"]]
    events += pr_events.limited_in_queue(cfg, raw_workers, may_tell, reconciled_prs)
    reconciled_prs = {k: v for k, v in reconciled_prs.items() if k in read.new_seen}
    if dropped_limit_events:
        events = [
            ev for ev in events
            if not (
                ev.get("kind") == "limit_reached"
                and ((ev.get("pr") or {}).get("key"), (ev.get("detail") or {}).get("bucket")) in dropped_limit_events
            )
        ]
    return Settled(
        events=events, notices=notices, workers=worker_queue.live_workers(raw_workers, read.new_seen), dropped=dropped,
        rounds=reconciled_prs, told_before=told_before,
        not_triaged=leftover_entries(cfg, state, read.artifacts, prs, read.leftovers, reconciled_prs))


def save(writer, read, settled, left=frozenset()):
    """Saves what does not depend on the events. left are the PRs whose events nobody gets now: their round limits do not
    count as told."""
    writer.write_outlook(None)
    # Before the PRs of lost and moved workers are queued again: state.py next must not start one on its old head.
    write_heads(writer, read.heads, read.new_seen)
    if read.found_replies:
        writer.write_reply_notices(settled.notices)
    if settled.dropped:  # before workers.json: a crash in between must not leave a failure as told that no record has
        writer.write_seen(dict(read.seen, prs={key: dict(entry, ci={}) if key in settled.dropped else entry
                                               for key, entry in read.seen["prs"].items()}))
    writer.write_rounds({"prs": {key: dict(entry, limit_notified=settled.told_before[key]) if key in left else entry
                                 for key, entry in settled.rounds.items()}})
    writer.write_workers(settled.workers)
    for entry in settled.not_triaged:
        writer.append_triage([entry])


@dataclasses.dataclass(frozen=True)
class Found:
    """What there is to do now."""
    events: list     # all that no agent has handled, with those in stale
    stale: list      # also those of a run that died between its claim and its last route or ack-event
    given_up: dict   # {pr key: the event about its lost workers, which takes the place of its record}
    board: outlook.Outlook


def find_work(cfg, state, read, settled):
    """The Found of now. A Read before a run starts an agent gives the same work again and again."""
    events = list(settled.events)
    stale = outlook.unrouted_events(state)
    # A new change gives the PR new tries, with the events of the lost workers.
    with_new = {e["pr"]["key"] for e in [*events, *stale] if outlook.starts_worker(e)}
    given_up = {key: pr_events.worker_lost_event(key, r) for key, r in settled.workers.items()
                if key not in with_new and outlook.given_up(cfg, r, settled.rounds.get(key))}
    events += given_up.values()
    keys = {e["key"] for e in events}

    def keep_stale(ev):
        if ev["key"] in keys:
            return False
        if ev.get("kind") == "limit_reached":
            pr_key = (ev.get("pr") or {}).get("key")
            bucket = (ev.get("detail") or {}).get("bucket")
            notified = (settled.rounds.get(pr_key) or {}).get("limit_notified") or {}
            return bool(pr_key and bucket and bucket in notified)
        return True

    events = [e for e in stale if keep_stale(e)] + events
    return Found(events=events, stale=stale, given_up=given_up, board=outlook.Outlook(
        cfg=cfg, workers=settled.workers, heads=read.heads, seen=read.new_seen, holds=read.holds, rounds=settled.rounds,
        events=events, triage=read.triage, questions=read.questions, now=read.now))


def with_launches(cfg, home, agent, workers, events):
    """The events, each that starts a worker with how to start it. The kinds of what is queued on its PR count too."""
    kinds = {}
    for ev in events:
        if outlook.starts_worker(ev):
            kinds.setdefault(ev["pr"]["key"], []).append(ev["kind"])

    def queued_kinds(key):
        record = workers.get(key) or {}
        return [e["kind"] for e in record.get("events", [])] if record.get("state") == worker_queue.QUEUED else []
    try:
        launches = {key: crazy_diamond.resolve_worker_launch(cfg, home, queued_kinds(key) + new, agent=agent)
                    for key, new in kinds.items()}
    except crazy_diamond.ConfigError as e:
        raise Stop("config", str(e), cannot_start=True) from None
    return [
        {
            **{k: v for k, v in ev.items() if k not in ("worker_model", "worker_start_args")},
            **(launches[ev["pr"]["key"]] if outlook.starts_worker(ev) else {}),
        }
        for ev in events
    ]


def pending_data(cfg, board, events, startable):
    queued = sum(r["state"] == worker_queue.QUEUED for r in board.workers.values())
    return {"generated_at": state_files.now_iso(), "events": events,
            "workers": {"running": board.running(), "queued": queued, "max": cfg.max_parallel_workers,
                        "startable": startable}}


def remove_given_up(writer, state, found):
    """Takes the records of the lost workers away that the events now tell of, unless they changed."""
    if found.given_up:
        kept = state_files.read_json(state.workers, {})
        writer.write_workers({k: r for k, r in kept.items()
                              if not (k in found.given_up and r == found.board.workers[k])})


def save_baseline(cfg, state, read):
    with state_writer.locked(state) as writer:
        writer.write_outlook(None)
        write_heads(writer, read.heads, read.new_seen)
        writer.write_seen({"baseline_at": read.now.isoformat(), "prs": read.new_seen})
        outlook.create(writer, cfg, state, read.now)
    print(f"baseline: recorded {len(read.new_seen)} PRs; only changes from now on wake the agent")


def run(cfg, state, home, agent=None):
    """Returns the Outcome, or raises Stop."""
    if busy(state):
        print("busy: a run is in progress or about to start")
        return Outcome(1, busy=True)
    check_can_start(cfg, home, agent)
    read = read_all(cfg, state)
    if read.seen is None:
        save_baseline(cfg, state, read)
        return Outcome(1)
    with state_writer.locked(state) as writer:
        settled = settle(cfg, state, read)
        save(writer, read, settled)
        writer.write_chosen(None)
    found = find_work(cfg, state, read, settled)
    events, board, now, prs = found.events, found.board, read.now, read.searched.prs
    judged = pr_statuses.Judged(board, read.searched, read.prev_heads)
    running, ready = board.running(), [key for key, blocker in board.queue() if blocker is None]
    startable = min(len(ready), max(0, cfg.max_parallel_workers - running))
    if startable:
        gate = machine_gate.ask_for_worker(machine_gate.RESERVE, cfg.state_dir, idle=not running)
        if not gate.start:
            print(f"{len(ready)} queued PRs stay in the queue: {gate}")
            startable = 0
    seen = dict(read.seen, prs=read.new_seen)
    if not events and not startable:
        with state_writer.locked(state) as writer:
            began = agent_works(state)
            writer.write_seen(seen)
            writer.write_pending(None)
            if not began:
                writer.write_processing(None)
            outlook.create(writer, cfg, state, now)
        publish_standing(cfg, state, prs, read.new_seen)
        print("nothing to do")
        return Outcome(1, busy=began, judged=judged)
    keys = {e["key"] for e in [*settled.events, *found.given_up.values()]}
    events = with_launches(cfg, home, agent, board.workers, events)
    with state_writer.locked(state) as writer:
        # An agent may have claimed or routed some of the stale ones since this run looked. One that works now keeps its
        # processing.json, and routes the rest of it.
        began = agent_works(state)
        still_open = outlook.pending_events(state) if began else outlook.unrouted_events(state)
        taken = {e["key"] for e in found.stale} - {e["key"] for e in still_open} - keys
        events = [e for e in events if e["key"] not in taken]
        pending = pending_data(cfg, board, events, startable)
        writer.write_pending(pending if events or not began else None)
        writer.write_seen(seen)  # after pending.json: a crash in between repeats events, never loses them
        if not began:
            writer.write_processing(None)
        remove_given_up(writer, state, found)
        outlook.create(writer, cfg, state, now)
    publish_standing(cfg, state, prs, read.new_seen)
    if began:
        print(f"busy: an agent began while this run read; {len(events)} events wait in {state.pending} for a later run")
        return Outcome(1, busy=True)
    print(f"pending: {len(events)} events, {startable} queued to start -> {state.pending}")
    return Outcome(0, judged=judged)


def read_rounds(state):
    return (state_files.read_json(state.rounds) or {}).get("prs") or {}


def write_heads(writer, heads, new_seen):
    writer.write_heads({"prs": {k: heads[k] for k in new_seen if k in heads}})


def stop_record(state, stop):
    """What stop.json says about the Stop. One that goes on keeps its time, whether the owner has heard of it, and when
    jobs.py handed it to an agent."""
    previous = state_files.read_json(state.stop) or {}
    same = previous.get("code") == stop.code and previous.get("message") == stop.message
    return {"code": stop.code, "kind": stop.kind, "message": stop.message,
            "since": previous["since"] if same else state_files.now_iso(),
            "reported": bool(previous.get("reported")) if same else False,
            **({"taken_at": previous["taken_at"]} if same and "taken_at" in previous else {})}


def record_stop(state, stop):
    with state_writer.locked(state) as writer:
        writer.write_stop(stop_record(state, stop))


def stop_of(state, look):
    """What stop.json would say after look(), which saves nothing, or None."""
    try:
        look()
    except Stop as e:
        return stop_record(state, e)
    saved = state_files.read_json(state.stop)
    return saved if saved and saved["kind"] == "status" else None  # only a run that writes the statuses knows better


def main(argv):
    started = time.monotonic()
    home, rest = cli_args.home_arg(argv)
    agent, rest = cli_args.agent_arg(rest)
    if rest:
        return cli_args.usage_exit("usage: precheck.py [--home DIR] [--agent ID]")
    try:
        return run_and_record(home, started, lambda cfg, state: run(cfg, state, home, agent=agent))
    except state_writer.LockBusy as e:
        print(f"busy: {e}")
        return 1


def report_stop(state, stop):
    """Records and prints the Stop, and returns its exit code."""
    record_stop(state, stop)
    line = f"stopped ({stop.code} {stop.kind}): {stop.message}"
    print(line)
    print(line, file=sys.stderr)
    return stop.code


def clear_stop(state, *, keep_status):
    with state_writer.locked(state) as writer:
        if not (keep_status and (state_files.read_json(state.stop) or {}).get("kind") == "status"):
            writer.write_stop(None)


def end(cfg, state, outcome):
    """The exit code of a run without a Stop."""
    columns = send_reports.wrong_columns(cfg, state)
    if outcome.code != 1 or outcome.busy or not columns:
        return outcome.code
    line = f"columns ({WRONG_COLUMNS}): {columns['message']}"
    print(line)
    print(line, file=sys.stderr)
    return WRONG_COLUMNS


def load(home):
    """(the config, the State), or raises Stop."""
    try:
        cfg = crazy_diamond.load_config(home)
    except crazy_diamond.ConfigError as e:
        raise Stop("config", str(e)) from None
    return cfg, state_files.State(cfg.state_dir)


def run_and_record(home, started, run):
    """The exit code of run(cfg, state), which returns an Outcome. A Stop is in stop.json, which goes away with the next run
    that has none. The commit statuses come last, so that nothing waits for them."""
    state = state_files.State(os.path.join(home, crazy_diamond.DEFAULT_STATE_DIR))
    try:
        cfg, state = load(home)
        send_reports.start_if_due(cfg, state, home)
        suggestion_issues.start_if_due(cfg, state, home)
        outcome = run(cfg, state)
    except Stop as e:
        code = report_stop(state, e)
        if e.cannot_start and cfg.publish_commit_status:
            for problem in pr_statuses.publish_from_saved(cfg, state, started, can_start=False)[0]:
                print(f"warning: commit statuses: {problem}", file=sys.stderr)
        return code
    if not cfg.publish_commit_status:
        clear_stop(state, keep_status=False)
        return end(cfg, state, outcome)
    problems, judged = [], False
    if outcome.busy:
        problems, _ = pr_statuses.publish_from_saved(cfg, state, started, only_lower=True)
    elif outcome.judged:
        problems, judged = pr_statuses.publish_judged(cfg, state, outcome.judged, started)
    if not problems:
        clear_stop(state, keep_status=not judged)
        return end(cfg, state, outcome)
    stop = Stop("status", "; ".join(problems))
    if outcome.code == 1 and not outcome.busy:
        return report_stop(state, stop)
    # The agent of this run goes on all the same. A later run with nothing to do tells the owner.
    record_stop(state, stop)
    print(f"warning: commit statuses: {stop.message}", file=sys.stderr)
    return outcome.code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
