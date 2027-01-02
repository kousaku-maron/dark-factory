#!/usr/bin/env python3
"""The work of aerosmith for the factory, which says when each job starts (orca/lib/station_jobs.py).

    jobs.py [--home DIR] scan [--look]   reads and records what precheck.py does, and prints every job there is now, but
                                         writes no pending.json and does not ask machine_gate.py. --look writes nothing
    jobs.py [--home DIR] take <id>...    writes the pending.json that precheck.py would write for these jobs alone, and names
                                         the bundles that start before older ones; exit 3 when one of them cannot start
                                         any more. It reads the issues of these jobs from GitHub for that, and when one is
                                         no longer one to work on, forgets only its saved read in issue_reads so the next
                                         scan reads it again
    jobs.py [--home DIR] retry <id>      opens an issue of `stuck` again, as state.py reopen-task does, also while an agent
                                         is at work; exit 3 and no change when it is not stuck any more

The jobs: label, a ticket whose tasks need a label or a goal; repair, a goal whose tasks need a worker; tell, everything
that the owner or a running worker has to hear of, as one job, a stop as another, and a reminder of questions without an
answer as a third. An agent does one batch at a time, so nothing else can start while one is at work.

`stuck` in the output of scan: the issues from GitHub with which nothing goes on though nobody told the owner so
(work_ledger.is_stuck). It is missing while aerosmith is stopped.
"""
import contextlib
import dataclasses
import re
import sys

import aerosmith
import github
import issue_source
import issue_trust
import issues
import owner_questions
import pr_stack
import routing
import state_files
import state_writer
import station_jobs
import survey
import work_ledger
from station_jobs import ASKING, BLOCKED, READY, RUNNING, Job, Refused
from stops import Stop

STATION = "aerosmith"
LABEL, REPAIR = "label", "repair"
PRIORITY = {station_jobs.TELL: 0, LABEL: 2, REPAIR: 4}
AT_WORK = "an agent of aerosmith is at work"
TAKEN = "an agent of aerosmith has it"
NEEDS_WORKER = (routing.NEW, routing.QUEUE, routing.REOPEN)  # the other routes that are not quiet only tell somebody
WAITS_FOR_OWNER = {routing.ASKED: "the owner has not said whether its tasks go into the open pull request",
                   routing.TARGET_CLOSED: "its goal pull request closed, and the owner has not named another goal"}


@dataclasses.dataclass(frozen=True)
class Work:
    """A job, and its part of pending.json."""
    job: Job
    triage: tuple = ()     # ticket ids
    route: tuple = ()      # goals
    idle: tuple = ()       # ticket ids
    untold: bool = False   # the `changed` and `events` entries
    startable: int = 0     # queued bundles
    bundle: str = None     # the id of the repair's bundle, also before `state.py route` makes it
    pr: int = None         # the PR its worker adds to
    base: str = None       # or the branch its worker opens one on; None is the default branch


def goal_subject(cfg, goal):
    """({"repository", ...}, the goal's part of an id). A goal is pr#N, an issue OWNER/REPO#N, a ticket, or its body. The
    subject leaves out pr#N, which caused the work and which its worker may leave alone."""
    number = work_ledger.goal_pr(goal)
    issue = re.fullmatch(r".+/.+#(\d+)", goal)
    kind, value = (("pr", number) if number else ("issue", int(issue.group(1))) if issue
                   else ("ticket", goal.partition("#")[0]))
    name = goal.replace("#", "-") if kind == "ticket" else value
    return dict({"repository": cfg.repository}, **({} if number else {kind: value})), f"{kind}-{name}"


def label_work(cfg, ledger):
    def work(ticket, state, since, reason=None, triage=()):
        subject, name = goal_subject(cfg, ticket)
        return Work(Job(f"{STATION}.{LABEL}/{cfg.repository}/{name}", LABEL, subject, state, since, PRIORITY[LABEL],
                        reason=reason), triage=triage)

    out = {}
    for entry in survey.triage_view(ledger):
        tid = entry["ticket"]["id"]
        out[tid] = work(tid, READY, added(ledger, [t["id"] for t in entry["tasks"]]), triage=(tid,))
    for entry in routing.awaiting_target(ledger):
        tid = entry["ticket"]
        asked = [q["asked_at"] for q in (ledger["tasks"][t].get("goal_question") for t in entry["tasks"]) if q]
        if tid not in out and asked:
            out[tid] = work(tid, ASKING, min(asked), "the owner has not said which pull request caused it")
    return list(out.values())


def repair_work(cfg, ledger):
    """One job per bundle that waits for a worker or has one, and per goal whose open tasks get a bundle next, under the
    number that `state.py route` will give that bundle."""
    out = {}

    def put(goal, tasks, number, state, since, pr=None, base=None, reason=None, **part):
        subject, name = goal_subject(cfg, goal)
        if work_ledger.goal_pr(goal):
            subject = goal_subject(cfg, tasks[0])[0]
        if pr is not None:
            subject["pr"] = pr
        jid = f"{STATION}.{REPAIR}/{cfg.repository}/{name}/b{number}"
        part["startable"] = max(part.get("startable", 0), out[jid].startable if jid in out else 0)
        out[jid] = Work(Job(jid, REPAIR, subject, state, since, PRIORITY[REPAIR], needs_worker=True, pr_access="changes",
                            reason=reason), pr=pr, base=base, bundle=f"{goal}-b{number}", **part)

    startable = {bid for bid, _ in routing.startable_bundles(ledger)}
    for bid, b in work_ledger.bundles(ledger, (work_ledger.RUNNING, work_ledger.QUEUED)):
        at = dict(goal=b["goal"], tasks=b["tasks"], number=bid.rpartition("-b")[2], pr=routing.pr_number(b), base=b["base"])
        if b["state"] == work_ledger.RUNNING:
            put(state=RUNNING, since=b["started_at"], **at)
        elif bid in startable:
            put(state=READY, since=b["queued_at"], startable=1, **at)
        else:
            put(state=BLOCKED, since=b["queued_at"], reason="a running worker has its pull request", **at)
    for plan in routing.route_plans(cfg, ledger):
        if plan["to"] not in NEEDS_WORKER and plan["to"] not in WAITS_FOR_OWNER:
            continue
        goal, joins = plan["goal"], plan.get("bundle") if plan["to"] in NEEDS_WORKER else None
        number = joins.rpartition("-b")[2] if joins else 1 + sum(b["goal"] == goal for b in ledger["bundles"].values())
        at = dict(goal=goal, tasks=plan["tasks"], number=number, pr=github.pr_number(plan.get("pr")), base=plan.get("base"),
                  since=added(ledger, plan["tasks"]))
        if joins:
            b = ledger["bundles"][joins]
            at.update(pr=routing.pr_number(b), base=b["base"])
        if plan["to"] in NEEDS_WORKER:
            put(state=READY, route=(goal,), **at)
        else:
            put(state=ASKING, reason=WAITS_FOR_OWNER[plan["to"]], **at)
    return list(out.values())


def tell_work(cfg, state, ledger):
    changed, events = survey.untold(state, ledger, "changed"), survey.untold(state, ledger, "events")
    idle = survey.idle_view(ledger)
    route = [p for p in routing.route_plans(cfg, ledger)
             if p["to"] not in routing.QUIET_ROUTES and p["to"] not in NEEDS_WORKER]
    if not (changed or events or idle or route):
        return []
    batches = [ledger.get(survey.UNTOLD, {}).get("since")] + [
        (state_files.read_json(path) or {}).get("generated_at") for path in (state.processing, state.pending)]
    since = min([at for at in batches if at and (changed or events)]
                + [added(ledger, e["tasks"]) for e in idle + route])
    return [Work(Job(f"{STATION}.{station_jobs.TELL}/{cfg.repository}", station_jobs.TELL, {"repository": cfg.repository},
                     READY, since, PRIORITY[station_jobs.TELL]),
                 untold=bool(changed or events), idle=tuple(e["ticket"] for e in idle),
                 route=tuple(p["goal"] for p in route))]


def stuck_issues(cfg, ledger):
    """{the id of an issue's task: its Stuck}"""
    out = {}
    for tid, task in sorted(ledger["tasks"].items()):
        if work_ledger.is_stuck(ledger, tid):
            subject, name = goal_subject(cfg, tid)
            # Only work_ledger.retry ends a stop, with a new asked_until, and a merge is the end of a bundle of its own.
            # The time of the last reopening is a part only when there is one, so that the version of any other issue stays as
            # the owner was asked about it.
            version = "/".join([task["state"], task["bundle"] or "", task.get("asked_until") or ""]
                               + [at for at in [task.get("reopened_at")] if at])
            out[tid] = station_jobs.Stuck(f"{STATION}.stuck/{cfg.repository}/{name}", subject, version,
                                          issues.stuck_text(ledger, tid))
    return out


def added(ledger, tasks):
    return min(ledger["tasks"][t]["added_at"] for t in tasks)


def open_work(cfg, state, ledger):
    """Every Work there is by the ledger and the batches in the state dir."""
    found = tell_work(cfg, state, ledger) + label_work(cfg, ledger) + repair_work(cfg, ledger)
    batch = survey.at_hand(state)
    if batch is None:
        return found
    # `state.py next` starts the bundles that `take` chose, and after a precheck, which chooses none, the oldest
    oldest = [w.bundle for w in found if w.startable][:batch.get("workers", {}).get("startable", 0)]
    starts = batch.get("first") or oldest
    told = batch.get("changed", []) + batch.get("events", [])

    def in_hand(w):
        return (w.bundle in starts or bool(set(w.route) & set(batch.get("route", [])))
                or bool(set(w.triage) & {t["ticket"]["id"] for t in batch.get("triage", [])})
                or bool(set(w.idle) & {e["ticket"] for e in batch.get("idle", [])}) or w.untold and bool(told))

    out = []
    for w in found:
        if w.job.state == READY and in_hand(w):
            w = dataclasses.replace(w, job=dataclasses.replace(w.job, state=RUNNING, reason=TAKEN))
        out.append(dataclasses.replace(w, job=station_jobs.hold([w.job], AT_WORK)[0]))
    return out


def with_pulls(cfg, found):
    """The jobs of `found`, with the head of each one's PR, and the open PRs that it is stacked on, or will be."""
    if not any(w.pr or w.base for w in found):
        return [w.job for w in found]
    try:
        pulls = {p["number"]: p for p in github.gh_json(
            ["pr", "list", "--repo", cfg.repository, "--state", "open", "--limit", "1000", "--json",
             "number,headRefName,headRefOid,baseRefName,isCrossRepository"])}
    except github.GhError as e:
        raise Stop("github", str(e)) from None
    refs = {f"{cfg.repository}#{n}": (None if p["isCrossRepository"] else p["headRefName"], p["baseRefName"])
            for n, p in pulls.items()}
    out = []
    for w in found:
        subject, new = w.job.subject, f"{cfg.repository}#new"
        if w.pr:
            subject = dict(subject, sha=pulls.get(w.pr, {}).get("headRefOid"))
        under = pr_stack.below(dict(refs, **{new: (None, w.base)})).get(f"{cfg.repository}#{w.pr}" if w.pr else new, ())
        out.append(dataclasses.replace(w.job, subject=subject,
                                       below=tuple(sorted(int(key.rpartition("#")[2]) for key in under))))
    return out


def read(home, cfg, state, look):
    """([Job], [Stuck])"""
    def found(ledger):
        return with_pulls(cfg, open_work(cfg, state, ledger)), list(stuck_issues(cfg, ledger).values())

    setup = survey.check_setup(home, cfg)
    with contextlib.nullcontext() if look else state_writer.locked(state):
        saved, is_busy = survey.saved_ledger(cfg, state), survey.busy(state)
    if not is_busy:
        now = state_files.now_iso()
        ledger, changed, events, given_up = survey.survey(home, cfg, setup, saved, now)
        kept = ledger.get(survey.UNTOLD, {})
        survey.keep_untold(ledger, kept.get("changed", []) + changed, kept.get("events", []) + events, now)
        said = found(ledger)
        if look:
            return said
        with state_writer.locked(state) as writer:
            if not survey.overtaken(state, saved):
                writer.write_ledger(ledger)
                for line in given_up:
                    print(line)
                return said
        saved = work_ledger.read_ledger(state)
    return found(saved) if saved else ([], [])


def scan(home, look):
    try:
        def found(cfg, state):
            jobs, stuck = read(home, cfg, state, look)
            return cfg.max_parallel_workers, jobs + file_jobs(cfg, state, None), stuck
        return survey.recorded(home, found, look)
    except Stop as e:
        cfg, state = survey.settings(home)
        jobs = file_jobs(cfg, state, survey.stop_entry(state, e))
        saved = work_ledger.read_ledger(state)
        if cfg and saved and saved["source"] == cfg.source:
            jobs += station_jobs.hold([w.job for w in open_work(cfg, state, saved)], f"aerosmith stopped: {e.message}")
        return cfg.max_parallel_workers if cfg else 0, jobs


def file_jobs(cfg, state, stop):
    """The jobs that need no pending.json: of stop.json, and to remind the owner of questions."""
    waits, questions = survey.age(state.pending), owner_questions.of(state).questions_record()
    return [station_jobs.file_job(STATION, what, told, cfg and cfg.repository,
                                  waits is not None and waits < survey.BUSY_PENDING_SECONDS)
            for what, told in ((station_jobs.STOP, stop), (station_jobs.QUESTIONS, questions)) if told]


def take(home, ids):
    cfg, state = survey.settings(home)
    if {station_jobs.file_id(STATION, what) for what in (station_jobs.STOP, station_jobs.QUESTIONS)}.issuperset(ids):
        return take_files(cfg, state, ids)
    if cfg is None:
        raise Refused("the config cannot be read")
    try:
        launch = aerosmith.resolve_worker_launch(cfg, home)
    except aerosmith.ConfigError as e:
        raise Refused(str(e)) from None
    check_issues_anew(cfg, state, ids)
    with state_writer.locked(state) as writer:
        saved = work_ledger.read_ledger(state)
        if state_files.read_json(state.stop):
            raise Refused("aerosmith stopped meanwhile")
        if saved is None:
            raise Refused("there is no state.json")
        found = open_work(cfg, state, saved)
        # the questions need nothing in pending.json: every agent reminds the owner of them before it claims that
        station_jobs.check_ready([w.job for w in found] + file_jobs(cfg, state, None), ids)
        chosen = [w for w in found if w.job.id in ids]
        running = len(work_ledger.bundles(saved, (work_ledger.RUNNING,)))
        if sum(w.job.needs_worker for w in chosen) > cfg.max_parallel_workers - running:
            raise Refused(f"{running} of {cfg.max_parallel_workers} workers are at work")
        write_batch(writer, cfg, state, saved, launch, chosen)


def check_issues_anew(cfg, state, ids):
    """Raises Refused unless each issue from GitHub that these jobs start work on is still one to take. It is read here,
    because `scan` may have gone by an earlier read. When any issue is no longer one to take, forgets its unchanged
    `issue_reads` entry before refusing so the next `scan` reads it again instead of waiting for READ_AGAIN_AFTER."""
    saved = work_ledger.read_ledger(state)
    if cfg.source != aerosmith.GITHUB or saved is None or state_files.read_json(state.stop):
        return
    numbers = {w.job.subject["issue"] for w in open_work(cfg, state, saved)
               if w.job.id in ids and w.job.state == READY and "issue" in w.job.subject}
    try:
        verdicts = issue_source.verdicts_now(cfg, saved, sorted(numbers))
    except github.GhError as e:
        raise Refused(f"GitHub gave no complete answer about the issues: {e}") from None
    refused = [(number, verdict) for number, verdict in verdicts.items() if verdict.action != issue_trust.TAKE]
    if refused:
        forget_issue_reads(cfg, state, saved, [number for number, _ in refused])
        number, verdict = refused[0]
        raise Refused(f"issue {number} is no longer one to work on: {issues.reasons_text(verdict)}")


def forget_issue_reads(cfg, state, before, numbers):
    """Deletes the `issue_reads` entries of these issues when they still equal what `before` held, leaving the rest of
    state.json alone."""
    before_reads = before.get("issue_reads")
    if not isinstance(before_reads, dict):
        return
    tids = {}
    for number in numbers:
        tid = work_ledger.issue_id(cfg.repository, number)
        if tid in before_reads:
            tids[tid] = before_reads[tid]
    if not tids:
        return
    with state_writer.locked(state) as writer:
        latest = work_ledger.read_ledger(state)
        if latest is None or latest.get("source") != cfg.source:
            return
        reads = latest.get("issue_reads")
        if not isinstance(reads, dict):
            return
        drop = [tid for tid, old in tids.items() if tid in reads and reads[tid] == old]
        if drop:
            for tid in drop:
                del reads[tid]
            writer.write_ledger(latest)


def write_batch(writer, cfg, state, ledger, launch, chosen):
    """pending.json with these jobs. The entries of the two batches it replaces that nobody was told of are in the ledger
    before that, and those that it has leave the ledger after, so a run that dies in between may tell one twice."""
    now = state_files.now_iso()
    triage, route, idle = ({x for w in chosen for x in getattr(w, part)} for part in ("triage", "route", "idle"))
    changed, events = survey.untold(state, ledger, "changed"), survey.untold(state, ledger, "events")
    tells = any(w.untold for w in chosen)
    survey.keep_untold(ledger, changed, events, now)
    writer.write_ledger(ledger)
    writer.write_pending(survey.batch(
        cfg, ledger, now, launch, triage=[t for t in survey.triage_view(ledger) if t["ticket"]["id"] in triage],
        route=[p["goal"] for p in routing.route_plans(cfg, ledger) if p.get("goal") in route],
        changed=changed if tells else [], events=events if tells else [],
        idle=[e for e in survey.idle_view(ledger) if e["ticket"] in idle], startable=sum(w.startable for w in chosen),
        first=[w.bundle for w in chosen if w.bundle]))
    if tells:
        survey.keep_untold(ledger, [], [], now)
        writer.write_ledger(ledger)
    writer.write_processing(None)


def take_files(cfg, state, ids):
    """An agent tells the owner of stop.json when there is no pending.json, so one that no agent claimed goes away, and
    the ledger keeps what it had to tell."""
    with state_writer.locked(state) as writer:
        stop = state_files.read_json(state.stop)
        station_jobs.check_ready(file_jobs(cfg, state, stop), ids)
        unclaimed, ledger = state_files.read_json(state.pending), work_ledger.read_ledger(state)
        if unclaimed and ledger:
            kept = ledger.get(survey.UNTOLD, {})
            survey.keep_untold(ledger, *(unclaimed[key] + [e for e in kept.get(key, []) if e not in unclaimed[key]]
                                         for key in ("changed", "events")), unclaimed["generated_at"])
            writer.write_ledger(ledger)
        writer.write_pending(None)
        if station_jobs.file_id(STATION, station_jobs.STOP) in ids:
            writer.write_stop(dict(stop, taken_at=state_files.now_iso()))
        if station_jobs.file_id(STATION, station_jobs.QUESTIONS) in ids:
            owner_questions.of(state).take_questions(writer)


def retry(home, wanted):
    cfg, state = survey.settings(home)
    if cfg is None:
        raise Refused("the config cannot be read")
    with state_writer.locked(state) as writer:
        ledger = work_ledger.read_ledger(state)
        stuck = stuck_issues(cfg, ledger) if ledger and ledger["source"] == cfg.source else {}
        tid = next((tid for tid, s in stuck.items() if s.id == wanted), None)
        if tid is None:
            raise Refused(f"{wanted} is not stuck any more")
        work_ledger.retry(ledger, tid, state_files.now_iso("microseconds"))
        writer.write_ledger(ledger)
        owner_questions.of(state).prune(writer)


def main(argv):
    try:
        return station_jobs.main(argv, __doc__.split("\n\n")[1], aerosmith.home_arg, scan, take, retry)
    except state_writer.LockBusy as e:
        print(f"busy: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
