"""What the jobs.py of a station is built on: the shape in which it tells the factory its work, and its command line.

A station is an Automation whose work the factory hands out. `scan` prints every job there is now, and `take` writes the
pending.json of the jobs that the factory chose. When a job starts, and which one goes first, is up to the factory.
Python standard library only.
"""
from __future__ import annotations

import contextlib
import dataclasses
import datetime
import json
import sys

import reminders

READY, RUNNING, ASKING, BLOCKED = "ready", "running", "asking", "blocked"
TELL = "tell"  # the action of a job that needs the owner told, and changes nothing
# What an id has after TELL: a stop, and a reminder of the questions that the owner has not answered
STOP, QUESTIONS = "stop", "questions"
# An agent that was handed a stop and has not said by then that it told the owner is dead.
STOP_TOLD_WITHIN = datetime.timedelta(minutes=15)
REFUSED = 3


@dataclasses.dataclass(frozen=True)
class Job:
    id: str
    action: str
    subject: dict             # {"repository"}, with "pr" and "sha", "issue", or "ticket"
    state: str
    since: str                # ISO time
    priority: int             # the smallest goes first
    needs_worker: bool = False
    pr_access: str = "none"   # changes | reads | none
    below: tuple = ()         # the open PRs that the one of the job is stacked on
    reason: str = None        # a running job that needs a worker has one until its worker has started, and none after that
    waits_for_owner: bool = False  # an asking job always does

    def to_dict(self):
        out = dataclasses.asdict(self)
        out["since_seconds"] = int(datetime.datetime.fromisoformat(out.pop("since").replace("Z", "+00:00")).timestamp())
        return dict(out, below=list(self.below), waits_for_owner=self.waits_for_owner or self.state == ASKING)


class Refused(Exception):
    """A job of `take` cannot start any more. Nothing was written."""


def pr_job_id(station, action, pr):
    return f"{station}.{action}/{pr.replace('#', '/pr-')}"


def pr_job(station, action, pr, state, since, priority, *, sha=None, part="", below=(), **more):
    """The job of a PR "OWNER/REPO#N". part ends the id when the PR has two jobs of the action, below are PRs written in the
    same way, and without a sha nobody knows the head."""
    repository, number = pr.rsplit("#", 1)
    return Job(pr_job_id(station, action, pr) + part, action,
               {"repository": repository, "pr": int(number), **({"sha": sha} if sha else {})}, state, since, priority,
               below=tuple(sorted(int(key.rsplit("#", 1)[1]) for key in below)), **more)


def hold(jobs, reason):
    """The jobs, with none that can start, for a reason of the station's own."""
    return [dataclasses.replace(j, state=BLOCKED, reason=reason) if j.state == READY else j for j in jobs]


def check_ready(jobs, ids):
    """Raises Refused unless each id is of a job that can start."""
    by_id = {j.id: j for j in jobs}
    for wanted in ids:
        job = by_id.get(wanted)
        if job is None:
            raise Refused(f"{wanted} is no job any more")
        if job.state != READY:
            raise Refused(f"{wanted} is {job.state}" + (f": {job.reason}" if job.reason else ""))


def file_id(station, what):
    return f"{station}.{TELL}/{what}"


def stop_id(station):
    return file_id(station, STOP)


def stop_job(station, stop, repository, pending_waits):
    return file_job(station, STOP, stop, repository, pending_waits)


def file_job(station, what, told, repository, pending_waits):
    """The job to tell the owner of a file such as stop.json. The agent looks at it only when there is no pending.json, so it
    waits for one that another agent is about to claim. Once the owner was told, the job can start again each day
    (reminders.py). repository is None when the config cannot be read."""
    taken = told.get("taken_at")
    if told["reported"] and not reminders.is_due(told):
        state = ASKING
    elif taken and datetime.datetime.now(datetime.timezone.utc) - datetime.datetime.fromisoformat(taken) < STOP_TOLD_WITHIN:
        state = RUNNING
    else:
        state = BLOCKED if pending_waits else READY
    return Job(file_id(station, what), TELL, {"repository": repository} if repository else {}, state, told["since"], 0,
               reason=told["message"])


def main(argv, usage, home_arg, scan, take):
    """scan(home, look) returns (max_workers, [Job]), and take(home, ids) writes pending.json or raises Refused. Only the
    JSON goes to stdout; what the code of a precheck prints goes to stderr."""
    home, rest = home_arg(argv)
    try:
        if rest in (["scan"], ["scan", "--look"]):
            with contextlib.redirect_stdout(sys.stderr):
                max_workers, jobs = scan(home, len(rest) == 2)
            print(json.dumps({"max_workers": max_workers, "jobs": [j.to_dict() for j in jobs]}, ensure_ascii=False))
            return 0
        if rest[:1] == ["take"] and rest[1:] and not any(a.startswith("-") for a in rest):
            with contextlib.redirect_stdout(sys.stderr):
                take(home, list(dict.fromkeys(rest[1:])))
            return 0
    except Refused as e:
        print(f"nothing was taken: {e}", file=sys.stderr)
        return REFUSED
    print(usage, file=sys.stderr)
    return 2
