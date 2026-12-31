#!/usr/bin/env python3
"""The work of sticky-fingers for the factory, which says when each job starts (orca/lib/station_jobs.py).

    jobs.py [--home DIR] scan [--look]   prints every job there is now, and saves since when each PR could be merged.
                                         --look saves nothing
    jobs.py [--home DIR] take <id>...    writes the pending.json of these jobs; exit 3 and no change when one of them
                                         cannot start any more

    ask      a PR waits for nothing but the owner's word. After the question, the job is `asking`
    merge    the owner answered on the item that this commit shall be merged
    close    the PR is merged or closed, and its item is still open
    tell     the config or the login of gh is wrong
"""
from __future__ import annotations

import concurrent.futures
import contextlib
import copy
import dataclasses
import datetime
import os
import sys
import time

import github
import ledger
import merge_question
import orca_items
import readiness
import state_writer
import sticky_fingers
from sticky_fingers import ConfigError, State, now, read_json

import pr_stack
import station_jobs
from station_jobs import ASKING, BLOCKED, READY, RUNNING, Refused

STATION = "sticky-fingers"
ASK, MERGE, CLOSE = "ask", "merge", "close"
PRIORITY = {MERGE: 1, ASK: 2, CLOSE: 3}
PR_ACCESS = {MERGE: "changes", ASK: "reads", CLOSE: "none"}
MAX_AGENTS = 1
READERS = 8
ITEMS_WITHIN_SECONDS = 10  # no read of an item begins later, because the factory stops a scan after 60 seconds by default
BUSY_PENDING_SECONDS = 15 * 60
BUSY_PROCESSING_SECONDS = 60 * 60
RETRY_AFTER = datetime.timedelta(minutes=10)
AT_WORK = "an agent of sticky-fingers is at work"
COMPUTING = "GitHub still computes whether it can be merged"


@dataclasses.dataclass(frozen=True)
class Found:
    """What GitHub and Orca say now."""
    looks: dict  # {ledger key: readiness.Look} of every open PR
    items: dict  # {ledger key: (is open, events) of the item, or None when Orca did not give it}


def find(cfg, state):
    entries = ledger.read(state)
    with concurrent.futures.ThreadPoolExecutor(READERS) as pool:
        looks = {ledger.key_of(k.pr.name): k for k in pool.map(readiness.look, github.open_prs(cfg.repositories))}
        asked = [key for key, k in looks.items()
                 if key in entries and entries[key]["item"] and ledger.asked_at(entries[key], k.pr)]
        until = time.monotonic() + ITEMS_WITHIN_SECONDS
        return Found(looks, dict(zip(asked, pool.map(lambda key: _item(entries[key]["item"], until), asked))))


def _item(number, until):
    if time.monotonic() > until:
        return None
    try:
        return orca_items.show(number)
    except orca_items.OrcaError as e:
        print(e, file=sys.stderr)
        return None


# ---------------------------------------------------------------- the jobs

def plan(cfg, found, entries, batch, at):
    """([Job], the ledger with what this look found). batch holds the ids that an agent has, or is None without one."""
    entries, jobs = copy.deepcopy(entries), []
    below = pr_stack.below({key: (look.pr.head, look.pr.base) for key, look in found.looks.items()})
    for key, look in found.looks.items():
        entry = entries.setdefault(key, ledger.new_entry())
        if ledger.asked_at(entry, look.pr):
            entry["ready"] = None
            job = _asked_job(look, entry, found.items.get(key), at)
        else:
            job = _new_job(cfg, look, entry, below[key], at)
        jobs += [_not_again(job, entry, look.pr.sha, at)] if job else []
    for key, entry in entries.items():
        repository = _configured(cfg, key.rpartition("#")[0])
        if key not in found.looks and repository:
            entry["ready"] = None
            if entry["item"]:
                job = _job(CLOSE, f"{repository}#{key.rpartition('#')[2]}", READY, at.isoformat())
                jobs.append(_not_again(job, entry, None, at))
    if batch is not None:
        jobs = station_jobs.hold([dataclasses.replace(j, state=RUNNING, reason=None)
                                  if j.id in batch and j.state != ASKING else j for j in jobs], AT_WORK)
    return jobs, {key: entry for key, entry in entries.items() if entry != ledger.new_entry()}


def _new_job(cfg, look, entry, below, at):
    """The question about a commit that nobody was asked about since the PR was opened last, or None."""
    this = {"sha": look.pr.sha, "base": look.pr.base, "reopened": look.pr.reopened}
    ready = entry["ready"] if entry["ready"] and entry["ready"].items() >= this.items() else None
    if look.verdict == readiness.READY:
        ready = ready or {**this, "since": at.isoformat()}
    elif look.verdict != readiness.UNKNOWN:
        ready = None
    entry["ready"] = ready
    if ready is None:
        return None
    ask_at = datetime.datetime.fromisoformat(ready["since"]) + datetime.timedelta(minutes=cfg.wait_minutes)
    if look.verdict == readiness.UNKNOWN:
        why = COMPUTING
    elif below:
        why = f"PR #{min(int(low.rpartition('#')[2]) for low in below)} below it goes first"
    elif at < ask_at:
        why = f"asks at {ask_at.isoformat()}, unless something turns auto-merge on before"
    else:
        why = None
    return _job(ASK, look.pr.name, BLOCKED if why else READY, ready["since"], sha=look.pr.sha, below=below, reason=why)


def _asked_job(look, entry, item, at):
    """What the question about the head leads to, or None while only a new commit or a reopening changes that."""
    pr, since = look.pr, ledger.asked_at(entry, look.pr)
    if entry["item"] is None:
        return None
    if item is None:
        return _job(ASK, pr.name, ASKING, since, sha=pr.sha, reason="the Orca item with the question cannot be read now")
    is_open, events = item
    choice = merge_question.read_answer(events, pr.name, pr.number, pr.sha, pr.reopened).choice
    if not is_open or choice in (merge_question.LATER, merge_question.REFUSED, merge_question.NOT_ASKED):
        return None
    if choice == merge_question.MERGE:
        computing = look.verdict == readiness.UNKNOWN
        return _job(MERGE, pr.name, BLOCKED if computing else READY, since, sha=pr.sha, reason=COMPUTING if computing else None)
    return _job(ASK, pr.name, ASKING, since, sha=pr.sha,
                reason=None if choice == merge_question.NOTHING else "the owner has picked no option yet")


def _job(action, name, state, since, **more):
    return station_jobs.pr_job(STATION, action, name, state, since, PRIORITY[action], pr_access=PR_ACCESS[action], **more)


def _not_again(job, entry, sha, at):
    """A job that the last agent could not finish waits, so that one that always fails does not wake an agent each minute."""
    taken = entry["taken"]
    if job.state != READY or not taken or (taken["action"], taken["sha"]) != (job.action, sha):
        return job
    again = datetime.datetime.fromisoformat(taken["at"]) + RETRY_AFTER
    return job if at >= again else dataclasses.replace(
        job, state=BLOCKED, reason=f"the last agent did not finish it; tries again at {again.isoformat()}")


def _configured(cfg, repository):
    return next((r for r in cfg.repositories if r.lower() == repository.lower()), None)


def _batch(state):
    """The ids of the jobs that an agent works on or is about to claim, or None without such an agent."""
    for path, limit in ((state.processing, BUSY_PROCESSING_SECONDS), (state.pending, BUSY_PENDING_SECONDS)):
        try:
            waits = time.time() - os.path.getmtime(path)
        except FileNotFoundError:
            continue
        if waits < limit:
            return [j["id"] for j in (read_json(path) or {"jobs": []})["jobs"]]
    return None


# ---------------------------------------------------------------- what the owner has to put right

def _stop_entry(state, kind, message):
    """stop.json for this. The same stop as the one there keeps its times."""
    before = read_json(state.stop)
    if before and (before["kind"], before["message"]) == (kind, message):
        return before
    return {"kind": kind, "message": message, "since": now().isoformat(), "reported": False}


def _stop_job(home, state, stop):
    try:
        repository = sticky_fingers.load_config(home).repositories[0]
    except ConfigError:
        repository = None
    return station_jobs.stop_job(STATION, stop, repository, os.path.exists(state.pending) and _batch(state) is not None)


# ---------------------------------------------------------------- scan and take

def scan(home, look):
    state = State(home)
    try:
        cfg = sticky_fingers.load_config(home)
        found = find(cfg, state)
    except (ConfigError, github.GhError) as e:
        kind = e.kind if isinstance(e, github.GhError) else "config"
        if kind == "api":  # it may work in a minute, and the factory shows it until then
            raise
        stop = _stop_entry(state, kind, str(e))
        if not look:
            with state_writer.locked(state) as writer:
                writer.write_stop(stop)
        return MAX_AGENTS, [_stop_job(home, state, stop)]
    with contextlib.nullcontext() if look else state_writer.locked(state) as writer:
        before = ledger.read(state)
        jobs, entries = plan(cfg, found, before, _batch(state), now())
        if not look:
            if entries != before:
                writer.write_ledger(entries)
            writer.write_stop(None)
    return MAX_AGENTS, jobs


def take(home, ids):
    state = State(home)
    if station_jobs.stop_id(STATION) in ids:
        return _take_stop(home, state, ids)
    try:
        cfg = sticky_fingers.load_config(home)
        found = find(cfg, state)
    except (ConfigError, github.GhError) as e:
        raise Refused(str(e)) from None
    with state_writer.locked(state) as writer:
        at = now()
        jobs, entries = plan(cfg, found, ledger.read(state), _batch(state), at)
        station_jobs.check_ready(jobs, ids)
        chosen = [j for j in jobs if j.id in ids]
        for job in chosen:
            entries[_key(job)]["taken"] = {"action": job.action, "sha": job.subject.get("sha"), "at": at.isoformat()}
        writer.write_pending({"generated_at": at.isoformat(), "jobs": [_handed(job, found) for job in chosen]})
        writer.write_processing(None)
        writer.write_ledger(entries)


def _take_stop(home, state, ids):
    """An agent tells the owner of stop.json when there is no pending.json."""
    with state_writer.locked(state) as writer:
        stop = read_json(state.stop)
        station_jobs.check_ready([_stop_job(home, state, stop)] if stop else [], ids)
        writer.write_pending(None)
        writer.write_stop(dict(stop, taken_at=now().isoformat()))


def _key(job):
    return ledger.key_of(f"{job.subject['repository']}#{job.subject['pr']}")


def _handed(job, found):
    """The job as the agent reads it."""
    name = f"{job.subject['repository']}#{job.subject['pr']}"
    look = found.looks.get(_key(job))
    return {"id": job.id, "action": job.action, "pr": name, **({
        "sha": look.pr.sha, "url": look.pr.url, "title": look.pr.title, "base": look.pr.base} if look else {})}


def main(argv):
    try:
        return station_jobs.main(argv, __doc__.split("\n\n")[1], sticky_fingers.home_arg, scan, take)
    except (github.GhError, state_writer.LockBusy) as e:
        print(e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
