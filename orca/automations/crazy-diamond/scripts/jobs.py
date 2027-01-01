#!/usr/bin/env python3
"""The work crazy-diamond has now, for the factory, which says when each job starts (orca/lib/station_jobs.py).

    jobs.py [--home DIR] scan [--look]
    jobs.py [--home DIR] take <id>...

scan reads and saves what a precheck does, with one difference: the changes on a PR that has work stay unrecorded, as those
of a held PR do, so that each scan and each precheck finds them again until somebody takes them. It writes no
pending.json, and asks neither machine_gate.py nor how many workers run. While an agent run is at work, and with --look, it
saves nothing. Nor does it when a take of PRs came while it read: what that take saved is newer.

take finds the work once more and writes pending.json with all changes of the PRs whose jobs it was given. What an agent run
that died left there stays in it. chosen.json says which PRs `state.py next` may start, each once: a PR whose work comes
back waits for another take. The next precheck that runs deletes it, and decides itself again.

For a stop, wrong columns, or questions to remind the owner of, and nothing else, take reads no GitHub, which may be what
stopped, and leaves no pending.json. What an agent run that died left waits in processing.json for the next take.

    fix       a worker is to change the PR. ".../pr-41/more" is news for the worker that runs on it
    triage    a worker is to sort the suggestions left on a merged PR
    tell      only the owner has to hear of something
"""
from __future__ import annotations

import copy
import dataclasses
import sys
import time
import uuid

import asked_prs
import cli_args
import crazy_diamond
import open_comments
import outlook
import owner_questions
import pr_holds
import pr_statuses
import precheck
import reply_ledger
import reply_leftovers
import send_reports
import state_files
import state_writer
import station_jobs
import verifier_questions
import verifier_triage
import worker_queue
from station_jobs import ASKING, BLOCKED, READY, RUNNING, TELL, Job, Refused

STATION = "crazy-diamond"
FIX, TRIAGE = "fix", "triage"
PRIORITY = {TELL: 0, FIX: 1, TRIAGE: 3}
STOP, COLUMNS, HOLDS = "stop", "columns", "holds"
AT_WORK = "an agent run of crazy-diamond is at work"
TAKEN = "an agent run of crazy-diamond has it"


@dataclasses.dataclass(frozen=True)
class Work:
    """All that one look found."""
    cfg: crazy_diamond.Config
    read: precheck.Read
    settled: precheck.Settled
    found: precheck.Found
    at_work: bool  # an agent run has pending.json or processing.json
    chosen: list   # the PRs of chosen.json

    def since(self, key):
        """When a scan first saw the work that is still not recorded."""
        return (self.read.prev_heads.get(key) or {}).get("work_since") or self.read.now.isoformat()

    def left(self, taken=frozenset()):
        """The PRs whose changes stay unrecorded, because nobody takes them now."""
        recorded = {e["key"] for e in self.found.stale}
        return {e["pr"]["key"] for e in self.found.events if "pr" in e and e["key"] not in recorded} - set(taken)

    def save(self, writer, left):
        """Saves what a precheck does, but for the changes of the PRs in left."""
        starting = {e["pr"]["key"] for e in self.found.events if outlook.starts_worker(e)}
        for key in left & self.read.heads.keys():
            head = self.read.heads[key]
            head.update(work_since=self.since(key), held_change=head["held_change"] or key in starting)
        precheck.save(writer, self.read, self.settled, left)

    def save_seen(self, writer, left):
        seen, held = self.read.seen, self.read.plan(self.read.blocked | left)[1]
        merged = {key: seen["prs"][key] for key in left - self.read.new_seen.keys() if key in seen["prs"]}
        writer.write_seen(dict(seen, prs={
            **{key: held.get(key, entry) if key in left else entry for key, entry in self.read.new_seen.items()},
            **merged}))


def look_at(cfg, state, read, at_work):
    """The Work of now. Call it with the lock held when something is saved in the same block."""
    settled = precheck.settle(cfg, state, read)
    return Work(cfg, read, settled, precheck.find_work(cfg, state, read, settled), at_work,
                (state_files.read_json(state.chosen) or {"prs": []})["prs"])


# ---------------------------------------------------------------- the jobs

def jobs_of(work, state):
    """Every job but those about no PR and no hold."""
    cfg, read, board, now = work.cfg, work.read, work.found.board, work.read.now
    workers, handed, told, holds = copy.deepcopy(board.workers), {}, {}, {}
    for ev in work.found.events:
        if "pr" not in ev:
            holds.setdefault(ev["hold"]["repo"], []).append(ev)
        elif not outlook.starts_worker(ev):
            told.setdefault(ev["pr"]["key"], []).append(ev)
        elif (workers.get(ev["pr"]["key"]) or {}).get("state") == worker_queue.RUNNING:
            handed[ev["pr"]["key"]] = ev
        else:
            worker_queue.add_event(workers, ev, now.isoformat())
    board = dataclasses.replace(board, workers=workers, events=[])
    in_flight = {e["pr"]["key"] if "pr" in e else e["hold"]["repo"] for e in work.found.stale} if work.at_work else set()

    def sha_of(key, pr=None):
        return (read.heads.get(key) or {}).get("head_sha") or (pr or {}).get("head_sha")

    def may_start(key):
        """(state, reason) of a job that waits for nothing of its own."""
        if key in in_flight:
            return RUNNING, TAKEN
        return (BLOCKED, AT_WORK) if work.at_work else (READY, None)

    def owner_decides(key, head_ref):
        return pr_holds.blocked(key, head_ref or "", read.holds, now) or outlook.round_limit(cfg, board.rounds.get(key))

    def worker_job(key, action, sha, state, reason, since, *, head_ref=""):
        return _worker_job(key, action, sha, state, since, reason=reason, below=board.below.get(key, ()),
                           waits_for_owner=state == BLOCKED and bool(owner_decides(key, head_ref)))

    def of_record(key, record):
        action = _action(record)
        sha = sha_of(key, record["events"][0]["pr"] if record["events"] else None)
        if record["state"] == worker_queue.RUNNING:
            return worker_job(key, action, sha, RUNNING, None, record["started_at"])
        since = record["queued_at"] if key in work.found.board.workers else _merged_at(read, key) or work.since(key)
        if record["state"] == worker_queue.MOVED:
            how = BLOCKED, "somebody else pushed to the PR; the next look reads the new head"
        elif work.at_work and key in work.chosen:
            how = RUNNING, TAKEN
        else:
            blocker = board.start_blocker(key)
            how = (BLOCKED, blocker) if blocker else may_start(key)
        return worker_job(key, action, sha, *how, since, head_ref=record["head_ref"])

    jobs = [of_record(key, record) for key, record in workers.items() if key not in work.found.given_up]
    for key, ev in handed.items():
        starting = workers[key]["dispatch"] is None
        state_now, reason = (BLOCKED, "its worker is only just starting") if starting else may_start(key)
        jobs.append(station_jobs.pr_job(STATION, FIX, key, state_now, work.since(key), PRIORITY[FIX],
                                        sha=sha_of(key, ev["pr"]), part="/more", reason=reason))
    for key, events in told.items():
        state_now, reason = may_start(key)
        jobs.append(station_jobs.pr_job(
            STATION, TELL, key, state_now, min(_told_since(work, key, e) for e in events), PRIORITY[TELL],
            sha=sha_of(key, events[0]["pr"]), reason=reason or ", ".join(sorted({e["kind"] for e in events}))))
    for repo, events in holds.items():
        state_now, reason = may_start(repo)
        jobs.append(Job(f"{STATION}.{TELL}/{repo}/{HOLDS}", TELL, {"repository": repo}, state_now,
                        min(e["hold"]["until"] for e in events), PRIORITY[TELL], reason=reason or "hold_expired"))

    waiting = {pr.key: pr for pr in read.searched.prs if pr.key not in workers and not read.heads[pr.key]["excluded"]}
    questions = _questions(state, read.replies, waiting)
    for key, pr in waiting.items():
        head = read.heads[key]
        if key in read.held_changes or head["due"] == outlook.CI_FAILED:
            jobs.append(worker_job(
                key, FIX, pr.head_sha, BLOCKED,
                owner_decides(key, pr.head_ref) or "a check failed, and other checks of this head still run",
                head["checks_since"] or work.since(key), head_ref=pr.head_ref))
        elif key in questions:
            count, since = len(questions[key]), min(questions[key])
            jobs.append(worker_job(key, FIX, pr.head_sha, ASKING, f"{count} question{'s' * (count > 1)} to the owner",
                                   since))
    listed = {j.id for j in jobs}
    for pr in read.searched.prs:  # whoever holds a PR works on it, also when crazy-diamond has nothing to do there
        hold = pr_holds.hold_on(pr.key, pr.head_ref, read.holds, now)
        if hold and station_jobs.pr_job_id(STATION, FIX, pr.key) not in listed:
            jobs.append(worker_job(pr.key, FIX, pr.head_sha, BLOCKED, owner_decides(pr.key, pr.head_ref),
                                   hold["held_at"], head_ref=pr.head_ref))
    return [j for j in jobs if j.subject["repository"] in cfg.repositories]


def running_jobs(cfg, state):
    """The jobs that a run knows of which had to stop before it saw the others."""
    heads = (state_files.read_json(state.heads) or {}).get("prs") or {}
    return [_worker_job(key, _action(record), (heads.get(key) or {}).get("head_sha"), RUNNING, record["started_at"])
            for key, record in (state_files.read_json(state.workers) or {}).items()
            if record["state"] == worker_queue.RUNNING and key.rsplit("#", 1)[0] in cfg.repositories]


def _action(record):
    return TRIAGE if record["events"] and all(map(worker_queue.is_merged_event, record["events"])) else FIX


def _worker_job(key, action, sha, state, since, **more):
    return station_jobs.pr_job(STATION, action, key, state, since, PRIORITY[action], sha=sha, needs_worker=True,
                               pr_access="changes" if action == FIX else "none", **more)


def _tells(cfg, state, stop, columns):
    """The jobs of stop.json and columns.json, which the agent reads itself when there is no pending.json, and of the
    questions that the owner is reminded of."""
    questions = owner_questions.of(state).questions_record()
    return [station_jobs.file_job(STATION, what, told, cfg.repositories[0] if cfg else None, precheck.busy(state))
            for what, told in ((STOP, stop), (COLUMNS, columns), (station_jobs.QUESTIONS, questions)) if told]


def _merged_at(read, key):
    return next((node.get("mergedAt") for node in read.merged
                 if f"{node['repository']['nameWithOwner']}#{node['number']}" == key), None)


def _told_since(work, key, ev):
    if ev["kind"] == "worker_lost":
        return ev["detail"]["lost"][-1]["at"]
    if ev["kind"] == reply_leftovers.KIND:
        return min(r["note"].rsplit("@", 1)[1] for r in ev["detail"]["replies"])
    return work.since(key)


def _questions(state, replies, prs):
    """{pr key: when each question was asked that the owner has not answered}"""
    asked = {}
    triage = verifier_triage.read_log(state.verifier_triage)
    for q in verifier_questions.fold(verifier_questions.read_log(state.verifier_questions), triage):
        if q["state"] == verifier_questions.OPEN:
            asked.setdefault(f"{q['repo']}#{q['pr_number']}", []).append(q["recorded_at"])
    for key, pr in replies["prs"].items():
        for record in pr["comments"].values():
            if reply_ledger.step(record) == reply_ledger.WAITING:
                asked.setdefault(key, []).append(record["changed_at"])
    for key, pr in prs.items():
        since = asked_prs.since(state, key, pr.head_sha)
        if since:
            asked.setdefault(key, []).append(since)
    return {key: times for key, times in asked.items() if key in prs}


# ---------------------------------------------------------------- scan

def find_jobs(cfg, state, home, look):
    """(the jobs, the Outcome of this run)"""
    precheck.check_can_start(cfg, home)
    with state_writer.locked(state, dry_run=look):  # so that no take is halfway through its files
        at_work, last_take = precheck.busy(state), _last_take(state)
    dry_run = look or at_work
    read = precheck.read_all(cfg, state, dry_run=dry_run)
    if read.seen is None:
        if not dry_run:
            precheck.save_baseline(cfg, state, read)
        return [], precheck.Outcome(1, busy=at_work)
    with state_writer.locked(state, dry_run=dry_run) as writer:
        if not dry_run and _last_take(state) != last_take:
            at_work = dry_run = True  # its agent may have ended since, and only the next scan reads what it left
        work = look_at(cfg, state, read, at_work)
        if not dry_run:
            left = work.left()
            work.save(writer, left)
            if state_files.read_json(state.chosen) is None:
                writer.write_chosen({"prs": []})
            work.save_seen(writer, left)
            outlook.create(writer, cfg, state, read.now)
    if not dry_run:
        precheck.publish_standing(cfg, state, read.searched.prs, read.new_seen)
    return jobs_of(work, state), precheck.Outcome(
        1, busy=at_work, judged=pr_statuses.Judged(work.found.board, read.searched, read.prev_heads))


def _last_take(state):
    """The id of the last take of PRs, or None. Each has its own, so that a scan sees that one came while it read."""
    return (state_files.read_json(state.chosen) or {}).get("take")


def scan(home, look):
    started, found = time.monotonic(), {}
    state = state_files.State(crazy_diamond.resolve_state_dir(home))

    def run(cfg, state):
        found["cfg"] = cfg
        found["jobs"], outcome = find_jobs(cfg, state, home, look)
        return outcome
    if look:
        stop = precheck.stop_of(state, lambda: run(*precheck.load(home)))
    else:
        precheck.run_and_record(home, started, run)
        stop = state_files.read_json(state.stop)
    cfg = found.get("cfg")
    if cfg is None:
        return 0, _tells(None, state, stop, None)
    jobs = found["jobs"] if "jobs" in found else running_jobs(cfg, state)
    return cfg.max_parallel_workers, _tells(cfg, state, stop, send_reports.wrong_columns(cfg, state)) + jobs


# ---------------------------------------------------------------- take

def take(home, ids):
    state = state_files.State(crazy_diamond.resolve_state_dir(home))
    files = [name for name in ids
             if name in (station_jobs.file_id(STATION, what) for what in (STOP, COLUMNS, station_jobs.QUESTIONS))]
    asked = [name for name in ids if name not in files]  # with these, the owner hears of the files in a later run
    if precheck.busy(state):
        raise Refused(AT_WORK)
    station_jobs.check_ready(_tells(None, state, state_files.read_json(state.stop), state_files.read_json(state.columns)),
                             files)
    try:
        if not asked:
            with state_writer.locked(state) as writer:
                return _take_files(writer, state, files)
        cfg, state = precheck.load(home)
        precheck.check_can_start(cfg, home)
        crazy_diamond.read_quota(cfg, home)
        read = precheck.read_all(cfg, state)
        if read.seen is None:
            raise Refused("crazy-diamond has not looked at the PRs yet")
        with state_writer.locked(state) as writer:
            if precheck.busy(state):
                raise Refused(AT_WORK)
            _take(writer, look_at(cfg, state, read, False), state, home, asked)
    except precheck.Stop as e:
        raise Refused(f"stopped ({e.code} {e.kind}): {e.message}") from None
    except (crazy_diamond.ConfigError, state_writer.LockBusy) as e:
        raise Refused(str(e)) from None


def _take_files(writer, state, files):
    """An agent without a pending.json tells the owner of these. The events that an earlier agent left wait for the next
    take: nobody would find them again."""
    if precheck.busy(state):
        raise Refused(AT_WORK)
    left = outlook.unrouted_events(state)
    writer.write_abandoned({"generated_at": state_files.now_iso(), "events": left} if left else None)
    writer.write_pending(None)  # after processing.json: a crash in between repeats events, never loses them
    for what, path, write in ((STOP, state.stop, writer.write_stop), (COLUMNS, state.columns, writer.write_columns)):
        told = state_files.read_json(path)
        if told and station_jobs.file_id(STATION, what) in files:
            write(dict(told, taken_at=state_files.now_iso()))
    if station_jobs.file_id(STATION, station_jobs.QUESTIONS) in files:
        owner_questions.of(state).take_questions(writer)


def _take(writer, work, state, home, asked):
    """Writes what the agent run needs for the jobs with these ids, or raises Refused before it writes anything."""
    cfg, board = work.cfg, work.found.board
    found = jobs_of(work, state)
    station_jobs.check_ready(found, asked)
    jobs = [j for j in found if j.id in asked]
    starts = [_pr_key(j) for j in jobs if j.needs_worker]
    if board.running() + len(starts) > cfg.max_parallel_workers:
        raise Refused(f"{board.running()} of {cfg.max_parallel_workers} workers run, so {len(starts)} more cannot start")
    prs = {_pr_key(j) for j in jobs if "pr" in j.subject}
    held_in = {j.subject["repository"] for j in jobs if "pr" not in j.subject}
    left = work.left(prs)
    events = precheck.with_launches(cfg, home, None, board.workers, [
        e for e in work.found.events if e in work.found.stale
        or (e["pr"]["key"] in prs if "pr" in e else e["hold"]["repo"] in held_in)])
    work.save(writer, left)
    writer.write_chosen({"prs": starts, "take": uuid.uuid4().hex})
    writer.write_pending(precheck.pending_data(cfg, board, events, len(starts)))
    work.save_seen(writer, left)  # after pending.json: a crash in between repeats events, never loses them
    writer.write_processing(None)
    precheck.remove_given_up(writer, state, dataclasses.replace(
        work.found, given_up={key: ev for key, ev in work.found.given_up.items() if key in prs}))
    outlook.create(writer, cfg, state, work.read.now)


def _pr_key(job):
    return f"{job.subject['repository']}#{job.subject['pr']}"


def main(argv):
    try:
        return station_jobs.main(argv, __doc__.split("\n\n")[1], cli_args.home_arg, scan, take)
    except state_writer.LockBusy as e:
        print(f"busy: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
