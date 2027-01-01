#!/usr/bin/env python3
"""The work moody-blues has now, for the factory, which says when each job starts (orca/lib/station_jobs.py).

    jobs.py [--home DIR] scan [--look]
    jobs.py [--home DIR] take <id>...

scan reads and saves what a precheck does, also the artifact of a PR that needs no worker. It writes no pending.json, and asks
neither machine_gate.py nor how many workers run. Of what crazy-diamond does it reads only which findings somebody decided
on: whether one PR waits for the work of another Automation is for dark-factory to say. While an agent run is about to start
workers, and with --look, it saves nothing.

take looks once more and writes pending.json with the PRs it was given.

    verify    a worker is to verify the PR
    tell      only the owner has to hear of something
"""
from __future__ import annotations

import sys
import time

import cli_args
import facts
import moody_blues
import pr_stack
import precheck
import state_files
import state_writer
import station_jobs
import turns
from station_jobs import BLOCKED, READY, RUNNING, Refused

STATION = "moody-blues"
VERIFY, PRIORITY = "verify", 2
STOP, COLUMNS, MISSING_SKILLS = "stop", "columns", "missing-skills"
AT_WORK = "an agent run of moody-blues is at work"
WAITS_FOR_CHOICE = "waits until dark-factory chooses it"


def _decided_only(cfg):
    def outlook_of(now):
        _, decided = facts.read_outlook(cfg.crazy_diamond_outlook, now)
        return None, decided or {}  # when nobody can say, a worker looks at the findings again
    return outlook_of


def _judge(cfg, state, seen, *, dry_run, compare):
    """(the Judged of now, the answer in which every PR that may be verified waits for a choice)"""
    judged = precheck.judge(cfg, state, seen[1], turns.decide, dry_run=dry_run, compare=compare,
                            outlook_of=_decided_only(cfg))
    slots = len(judged.records) + len(judged.prs) + 1  # how many run is for dark-factory to say
    return judged, turns.decide({**judged.facts, "memory": {"waits": WAITS_FOR_CHOICE},
                                 "settings": {**judged.facts["settings"], "max_parallel_workers": slots}})


def _verify(key, sha, state, since, **more):
    return station_jobs.pr_job(STATION, VERIFY, key, state, since, PRIORITY, sha=sha, needs_worker=True, pr_access="reads",
                               **more)


def _running(cfg, workers, below):
    return [_verify(key, record["head_sha"], RUNNING, record["started_at"], below=below.get(key, ()))
            for key, record in workers.items()
            if record["state"] == state_files.RUNNING and key.rsplit("#", 1)[0] in cfg.repositories]


def _jobs_of(cfg, judged, answer, starting, at_work):
    """The verify jobs. starting are the PRs that an agent run is about to start."""
    below = pr_stack.below({key: (None if pr.is_fork else pr.head_ref, pr.base_ref) for key, pr in judged.prs.items()})
    jobs = _running(cfg, judged.records, below)
    for key, standing in answer["standings"].items():
        head = answer["heads"][key]
        if standing == turns.READY and head["waiting"] == f"ready: {WAITS_FOR_CHOICE}":
            how = (RUNNING, "an agent run of moody-blues has it") if key in starting else (
                (BLOCKED, AT_WORK) if at_work else (READY, None))
        elif standing in (turns.READY, turns.CI_RUNS):
            how = BLOCKED, head["waiting"]
        else:
            continue  # its worker is above, or there is nothing to verify at this head
        if key.rsplit("#", 1)[0] in cfg.repositories:
            jobs.append(_verify(key, head["head_sha"], how[0], head["seen_at"], reason=how[1], below=below.get(key, ())))
    return jobs


def _tells(cfg, state, stop, columns, missing=None):
    """The jobs of stop.json, columns.json, and missing_skills.json. The agent reads them itself when there is no
    pending.json, but for the first time that it tells of missing skills."""
    return [station_jobs.file_job(STATION, what, told, cfg.repositories[0] if cfg else None, precheck.busy(state))
            for what, told in ((STOP, stop), (COLUMNS, columns), (MISSING_SKILLS, missing)) if told]


# ---------------------------------------------------------------- scan

def _missing_skills(cfg, state, home, dry_run):
    """The record of missing_skills.json as it is now, or None."""
    missing = precheck.find_missing_skills(cfg, precheck.check_config(cfg, home), None)
    with state_writer.locked(state, dry_run=dry_run) as writer:
        record = precheck.missing_skills_record(state, missing) if missing else None
        writer.write_missing_skills(record)
    return record


def _find_jobs(cfg, state, home, look):
    """(the jobs, the Outcome of this run)"""
    at_work = precheck.busy(state)
    dry_run = look or at_work
    seen = precheck.read_seen(state)
    if seen is None:
        precheck.record_baseline(cfg, state, dry_run=dry_run)
        return [], precheck.Outcome(1, busy=at_work)
    judged, answer = _judge(cfg, state, seen, dry_run=dry_run, compare=True)
    with state_writer.locked(state, dry_run=dry_run) as writer:
        precheck.save_heads(writer, judged, answer, seen)
        writer.write_outlook_unreadable(None)  # nothing here waits for it
    starting = {pr["key"] for pr in (state_files.read_json(state.pending) or {}).get("prs", [])} if at_work else set()
    return _jobs_of(cfg, judged, answer, starting, at_work), precheck.Outcome(
        1, None if at_work else judged, busy=at_work)


def scan(home, look):
    started, found = time.monotonic(), {}
    state = state_files.State.from_dir(moody_blues.resolve_state_dir(home))

    def run(cfg, state):
        found["cfg"] = cfg
        missing = _missing_skills(cfg, state, home, look or precheck.busy(state))
        if missing:
            found["missing"] = missing
            return precheck.Outcome(1, cannot_start=True)
        found["jobs"], outcome = _find_jobs(cfg, state, home, look)
        return outcome
    if look:
        stop = precheck.stop_of(state, lambda: run(*precheck.load(home)))
    else:
        precheck.run_and_record(home, started, run)
        stop = state_files.read_json(state.stop)
    cfg = found.get("cfg")
    if cfg is None:
        return 0, _tells(None, state, stop, None)
    jobs = _tells(cfg, state, stop, precheck.wrong_columns(cfg, state), found.get("missing"))
    jobs += found["jobs"] if "jobs" in found else _running(cfg, state_files.read_json(state.workers) or {}, {})
    return cfg.max_parallel_workers, jobs


# ---------------------------------------------------------------- take

def take(home, ids):
    state = state_files.State.from_dir(moody_blues.resolve_state_dir(home))
    missing = state_files.read_json(state.missing_skills)
    missing = missing if missing and missing["reported"] else None  # the first time, pending.json has them
    files = [name for name in ids if name in (
        station_jobs.file_id(STATION, what) for what in (STOP, COLUMNS, *([MISSING_SKILLS] if missing else [])))]
    asked = [name for name in ids if name not in files]  # with these, the owner hears of the files in a later run
    if precheck.busy(state):
        raise Refused(AT_WORK)
    station_jobs.check_ready(_tells(None, state, state_files.read_json(state.stop), state_files.read_json(state.columns),
                                    missing), files)
    try:
        payload = _pending(home, asked) if asked else None
        with state_writer.locked(state) as writer:
            if payload is None:
                return _take_files(writer, state, files)
            if precheck.busy(state):
                raise Refused(AT_WORK)
            writer.write_pending(payload)
    except precheck.Stop as e:
        raise Refused(f"stopped ({e.code} {e.kind}): {e.message}") from None
    except state_writer.LockBusy as e:
        raise Refused(str(e)) from None


def _take_files(writer, state, files):
    """An agent without a pending.json tells the owner of these."""
    if precheck.busy(state):
        raise Refused(AT_WORK)
    writer.write_pending(None)
    for what, path, write in ((STOP, state.stop, writer.write_stop), (COLUMNS, state.columns, writer.write_columns),
                              (MISSING_SKILLS, state.missing_skills, writer.write_missing_skills)):
        told = state_files.read_json(path)
        if told and station_jobs.file_id(STATION, what) in files:
            write(dict(told, taken_at=state_files.now_iso()))


def _pending(home, asked):
    """The pending.json for the jobs with these ids, or raises Refused."""
    cfg, state = precheck.load(home)
    missing = precheck.find_missing_skills(cfg, precheck.check_config(cfg, home), None)
    tells = [name for name in asked if name == station_jobs.file_id(STATION, MISSING_SKILLS)]
    if missing:
        if tells != asked or precheck.missing_skills_record(state, missing)["reported"]:
            raise Refused(f"{missing['agent']} lacks skills: {', '.join(missing['skills'])}")
        return precheck.pending_data(cfg, [], precheck.resolve_launch(cfg, home, None, check_quota=False),
                                     missing_skills=missing)
    if tells:
        raise Refused(f"{tells[0]}: every skill is there now")
    seen = precheck.read_seen(state)
    if seen is None:
        raise Refused("moody-blues has not looked at the PRs yet")
    # The scan compared the PRs with their verified heads. One that it did not get to is not ready.
    judged, answer = _judge(cfg, state, seen, dry_run=True, compare=False)
    station_jobs.check_ready(_jobs_of(cfg, judged, answer, (), False), asked)
    running = sum(r["state"] == state_files.RUNNING for r in judged.records.values())
    if running + len(asked) > cfg.max_parallel_workers:
        raise Refused(f"{running} of {cfg.max_parallel_workers} workers run, so {len(asked)} more cannot start")
    keys = [key for key in judged.prs if station_jobs.pr_job_id(STATION, VERIFY, key) in asked]
    return precheck.pending_data(cfg, precheck.pending_prs(cfg, judged, answer, keys),
                                 precheck.resolve_launch(cfg, home, None, check_quota=True))


def main(argv):
    try:
        return station_jobs.main(argv, __doc__.split("\n\n")[1], cli_args.home_arg, scan, take)
    except state_writer.LockBusy as e:
        print(f"busy: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
