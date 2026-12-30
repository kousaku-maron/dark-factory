#!/usr/bin/env python3
"""The state of aerosmith, for the Automation agent: tickets, their tasks, and the bundles workers settle.

    state.py [--home DIR] claim                          pending.json -> processing.json, printed; exit 1 while there is
                                                         a processing.json, which the precheck takes away when its
                                                         agent is dead
    state.py [--home DIR] label <task> [<label>]         labels an unlabeled task: fix and improve open it for a
                                                         bundle, repair for one of its own, skip records it
                                                         skipped. <label> only when Jev left it unlabeled
    state.py [--home DIR] stop-task <task> <reason>      a task not to work on (a stop condition holds)
    state.py [--home DIR] reopen-task <task>             a stopped task, open again (the owner asked)
    state.py [--home DIR] target <task> <N|none> --source candidates|inferred|owner --evidence TEXT [--before N]...
                                                         the task's goal: the PR #N that caused it, or none (its
                                                         ticket); --before names a PR this one must merge before
    state.py [--home DIR] ask-target <task> [N]...       the owner has been asked for the task's goal; without it, a
                                                         later run triages the task again
    state.py [--home DIR] route                          puts every goal's open tasks in a bundle; prints where. Tasks
                                                         for a running worker, and a question to the owner, come again
                                                         until ack-handoff or ack-ask
    state.py [--home DIR] ack-ask <goal> <task>...       the owner has been asked what route's ask for this goal says,
                                                         about these tasks. Exit 1 when it asks about others by now
    state.py [--home DIR] ack-handoff <bundle> <dispatch> <task>...
                                                         the running worker route named has been handed these tasks,
                                                         which join its bundle. Exit 1 and no change when route would
                                                         not hand them to it by now: run route again
    state.py [--home DIR] answer <goal> merge|new        the owner's answer to a route's ask (goal: pr#N, or the
                                                         ticket id): join that PR, or make a new bundle and PR
    state.py [--home DIR] next [--agent ID]              starts the oldest queued bundle if a slot is free and
                                                         machine_gate.py says that a worker may start; waits up to
                                                         90 seconds while another one has only just started
    state.py [--home DIR] started <bundle> --run R --dispatch D [--item N]
                                                         records the worker of the run of a bundle `next` started; exit
                                                         1 when that run was given up or has another worker, and this
                                                         one must change nothing
    state.py [--home DIR] done <bundle> --run R --report FILE
                                                         the report of run R's worker: {"pr", "handled", "left", "reason",
                                                         "retarget": {task: why its goal is wrong},
                                                         "fixes": {task: {"commit", "path", "lines", "reason"}}}.
                                                         Records it, then checks that the PR closes the issues it
                                                         fixes, and comments on their fixes when the config says
                                                         so. Exit 3: recorded, and what stderr names must be fixed;
                                                         4: recorded, but GitHub did not answer. After either, run
                                                         it again with the same report, or a corrected one. Exit 1
                                                         and no change when R is not the bundle's run
    state.py [--home DIR] done <bundle> --run R --dispatch D
                                                         run R's worker D ended without a report: the next precheck
                                                         gives the run up, as it does when Orca says that the worker
                                                         ended. Exit 1 and no change when D is not the worker of R
    state.py [--home DIR] ack-idle <task>...             the owner has been asked about these tasks, which `done` named
                                                         in `idle`; without it, a later run is told of them
    state.py [--home DIR] stop <bundle> <reason>         stops a bundle and its tasks
    state.py [--home DIR] release <generated_at>         deletes the processing.json that claim printed with this
                                                         generated_at; exit 1 when another claim replaced it
    state.py [--home DIR] ack-event <generated_at> <id>  the owner or the workers have been told about this event of
                                                         the claim, or about each change of this ticket in it; without
                                                         it, those of an agent that died go to the next one. Exit 1
                                                         when another claim replaced it
    state.py [--home DIR] ack-stop <since>               the owner has been told about the stop.json with this since;
                                                         exit 1 when it is about another stop by now
    state.py [--home DIR] unreported-stop                exit 0 when stop.json is not reported yet
    state.py [--home DIR] show
"""
import json
import os
import sys
import time

import aerosmith
import github
import machine_gate
import pr_links
import routing
import state_files
import state_writer
import work_ledger
import worker_runs
from notion_codex import normalize_id  # aerosmith puts orca/lib on sys.path

USAGE = __doc__.split("\n\n", 1)[1]
# What a report makes of a task of its run is IN_PR, OPEN (for a later bundle), STOPPED, or RETARGET (open, no goal). A
# task the worker did not touch is LEFT (open) or, after MAX_UNTOUCHED such workers, IDLE (stopped).
LEFT, IDLE, RETARGET = "left", "idle", "retarget"
TURN_SECONDS = 90  # for wait_for_turn. An agent may stop a command after 2 minutes
MUST_FIX, TRY_AGAIN = 3, 4  # the exit codes of a `done` that recorded the report and is not finished


def emit(data):
    print(json.dumps(data, ensure_ascii=False))
    return 0


def fail(message):
    print(message, file=sys.stderr)
    return 1


def claim(state):
    with state_writer.locked(state) as writer:
        if not os.path.exists(state.pending):
            return fail("nothing pending")
        if os.path.exists(state.processing):
            return fail("processing.json holds the events of another claim; nothing was claimed")
        writer.claim_pending()
        with open(state.processing, encoding="utf-8") as f:
            batch = f.read()
    sys.stdout.write(batch)
    return 0


def release(state, generated_at):
    """An agent that works for over an hour counts as dead, and the precheck may wake the next one. When it ends after
    all, processing.json is not its own."""
    with state_writer.locked(state) as writer:
        processing = state_files.read_json(state.processing)
        if processing and processing.get("generated_at") != generated_at:
            return fail("processing.json holds the events of another claim; nothing was deleted")
        writer.write_processing(None)
    return 0


def ack_event(state, generated_at, told):
    """Another claim may hold a later change of the same ticket, which this agent did not see."""
    with state_writer.locked(state) as writer:
        processing = state_files.read_json(state.processing) or {}
        if processing.get("generated_at") != generated_at:
            return fail("processing.json does not hold the events of this claim; nothing was acknowledged")
        entries = [e for e in processing.get("changed", []) + processing.get("events", []) if e["id"] == told]
        if not entries:
            return fail(f"{told} is neither an event nor a changed ticket of processing.json")
        for e in entries:
            e["told"] = True
        writer.write_processing(processing)
    print(f"acknowledged: {told}")
    return 0


def task_of(ledger, raw):
    """(id, task) or raises SystemExit."""
    for key in (raw, raw.lower()):
        if key in ledger["tasks"]:
            return key, ledger["tasks"][key]
    raise SystemExit(fail(f"{raw} is not a task (state.py show lists them)"))


def bundle_of(ledger, bid, *states):
    b = ledger["bundles"].get(bid)
    if b is None:
        raise SystemExit(fail(f"{bid} is not a bundle"))
    if states and b["state"] not in states:
        raise SystemExit(fail(f"{bid} is {b['state']}, not {' or '.join(states)}"))
    return b


def label(home, writer, ledger, args):
    if len(args) not in (1, 2):
        return aerosmith.usage_exit(USAGE)
    cfg = aerosmith.load_config(home)
    tid, task = task_of(ledger, args[0])
    given = args[1] if len(args) == 2 else None
    if task["state"] != work_ledger.UNLABELED:
        return fail(f"{tid} is {task['state']}" + (f" and labeled {task['label']}" if task.get("label") else "")
                    + "; only an unlabeled task takes a label")
    lab = cfg.label(given) if given else None
    if lab is None:
        names = ", ".join(lab.name for lab in cfg.labels)
        return fail(f"{tid}: pick one of the labels: {names}" if not given else f"{given} is not a label ({names})")
    work_ledger.give_label(task, tid, lab, state_files.now_iso())
    writer.write_ledger(ledger)
    return {"id": tid, "label": lab.name, "action": task["action"], "state": task["state"]}


def stop_task(writer, ledger, args):
    if len(args) != 2:
        return aerosmith.usage_exit(USAGE)
    tid, task = task_of(ledger, args[0])
    if task["state"] not in (work_ledger.UNLABELED, work_ledger.OPEN):
        return fail(f"{tid} is {task['state']}; stop its bundle instead (state.py stop <bundle> <reason>)")
    task.update(state=work_ledger.STOPPED, reason=args[1])
    writer.write_ledger(ledger)
    return {"id": tid, "state": task["state"]}


def reopen_task(writer, ledger, args):
    if len(args) != 1:
        return aerosmith.usage_exit(USAGE)
    tid, task = task_of(ledger, args[0])
    if task["state"] != work_ledger.STOPPED:
        return fail(f"{tid} is {task['state']}; only a stopped task opens again")
    work_ledger.leave_bundle(ledger, tid)
    task.update(state=work_ledger.OPEN if task.get("action") else work_ledger.UNLABELED, reason=None, untouched=0,
                idle_told=None)
    writer.write_ledger(ledger)
    return {"id": tid, "state": task["state"]}


def goal_arg(raw):
    """A goal from the command line: pr#N, or a ticket id (which is the ticket's goal)."""
    if work_ledger.goal_pr(raw.lower()) is not None:
        return raw.lower()
    return normalize_id(raw)


def takes_goal(ledger, raw, source):
    """(id, task) of an issue task that can take a goal from the source, or raises SystemExit."""
    tid, task = task_of(ledger, raw)
    if task["kind"] != work_ledger.ISSUE or task["state"] not in (work_ledger.UNLABELED, work_ledger.OPEN):
        raise SystemExit(fail(f"{tid} is a {task['kind']} task that is {task['state']}; only an issue task not yet in a "
                              "bundle takes a goal"))
    if task["action"] == aerosmith.REPAIR:
        raise SystemExit(fail(f"{tid} is a repair, which gets a new PR on the default branch; it takes no goal"))
    if source not in (work_ledger.CANDIDATES, work_ledger.INFERRED, work_ledger.OWNER_SOURCE):
        raise SystemExit(fail(f"--source must be candidates, inferred, or owner, not {source}"))
    if task.get("retarget") and source != work_ledger.OWNER_SOURCE:
        raise SystemExit(fail(f"{tid}: a worker found its goal wrong ({task['retarget']}); ask the owner (ask-target), "
                              "and record the answer with --source owner"))
    return tid, task


def joinable_bundle_with_pr(ledger, number):
    """The bundle whose goal a task that PR #number caused takes, or None."""
    return next((b for b in ledger["bundles"].values()
                 if routing.pr_number(b) == number and not work_ledger.is_repair_goal(ledger, b["goal"])), None)


def target(home, state, args):
    """Reads the goal PR from GitHub without the lock, and records the goal in the state.json of after that."""
    if len(args) < 6 or args[2] != "--source" or args[4] != "--evidence":
        return aerosmith.usage_exit(USAGE)
    rest, before = args[6:], []
    while rest:
        if len(rest) < 2 or rest[0] != "--before" or not rest[1].lstrip("#").isdigit():
            return aerosmith.usage_exit(USAGE)
        before.append(int(rest[1].lstrip("#")))
        rest = rest[2:]
    source, evidence = args[3], args[5].strip()
    known = work_ledger.read_ledger(state)
    takes_goal(known, args[0], source)
    if not evidence:
        return fail("--evidence must say why")
    cfg = aerosmith.load_config(home)
    number = read = None
    if args[1].lstrip("#").isdigit():
        number = int(args[1].lstrip("#"))
        if joinable_bundle_with_pr(known, number) is None:
            try:
                read = github.read_target(cfg.repository, number, github.gh_user())
            except github.GhError as e:
                return fail(f"cannot read #{number}: {e}")
    elif args[1].lower() != "none":
        return aerosmith.usage_exit(USAGE)
    try:
        not_prs = [n for n in before if not github.is_pr(known, cfg.repository, n)]
    except github.GhError as e:
        return fail(f"cannot read --before: {e}")
    if not_prs:
        return fail(f"--before must name PRs; not a PR: {', '.join(f'#{n}' for n in not_prs)}")
    with state_writer.locked(state) as writer:
        ledger = work_ledger.read_ledger(state)
        tid, task = takes_goal(ledger, args[0], source)
        own = joinable_bundle_with_pr(ledger, number) if number is not None else None
        key = own["goal"] if own else task["ticket"] if number is None else work_ledger.pr_goal(number)
        if number is not None and own is None:
            if read is None:
                return fail(f"the bundle of #{number} left it meanwhile; nothing was recorded, run this again")
            told = ledger["targets"].get(str(number), {}).get("told_closed")
            ledger["targets"][str(number)] = dict(read, told_closed=told)
        ledger["refs"].update({str(n): known["refs"][str(n)] for n in before})
        task.update(goal={"key": key, "source": source, "evidence": evidence, "at": state_files.now_iso()},
                    before=before, goal_question=None, retarget=None)
        writer.write_ledger(ledger)
    return emit({"id": tid, "goal": task["goal"], "before": before,
                 "target": ledger["targets"].get(str(work_ledger.goal_pr(key)))})


def ask_target(writer, ledger, args):
    if not args or not all(a.lstrip("#").isdigit() for a in args[1:]):
        return aerosmith.usage_exit(USAGE)
    tid, task = task_of(ledger, args[0])
    if task["kind"] != work_ledger.ISSUE or task.get("goal") or task["state"] not in (work_ledger.UNLABELED,
                                                                                      work_ledger.OPEN):
        return fail(f"{tid} has a goal or is {task['state']}; nothing to ask")
    task["goal_question"] = {"candidates": [int(a.lstrip("#")) for a in args[1:]], "asked_at": state_files.now_iso()}
    writer.write_ledger(ledger)
    return {"id": tid, "goal_question": task["goal_question"]}


def route(home, writer, ledger):
    """Puts each goal's open tasks where route_plan says; prints one entry per goal with open tasks, then one per
    ticket whose open tasks wait for a goal. A worker entry carries the running worker's dispatch, to hand it the
    tasks, which stay open until ack_handoff. An ask entry records the question, so that an answer finds it, and
    ack_ask records that the owner was asked. Until then an agent that dies leaves both to the next route."""
    cfg = aerosmith.load_config(home)
    now = state_files.now_iso()
    out = []
    for plan in routing.route_plans(cfg, ledger):
        to = plan["to"]
        if to == routing.AWAITING_TARGET:
            out.append(plan)
            continue
        goal = plan["goal"]
        if to == routing.NEW:
            pr = ({"url": plan["pr"], "state": plan["pr_state"]} if plan["mode"] == work_ledger.JOIN_TARGET
                  else None)
            plan["bundle"] = work_ledger.new_bundle(ledger, goal, plan["tasks"], now, plan["mode"], plan["base"], pr)
        elif to == routing.QUEUE:
            work_ledger.join_bundle(ledger, plan["bundle"], plan["tasks"])
        elif to == routing.REOPEN:
            b = ledger["bundles"][plan["bundle"]]
            b.update(state=work_ledger.QUEUED, run=b["run"] + 1, dispatch=None, queued_at=now)
            work_ledger.join_bundle(ledger, plan["bundle"], plan["tasks"])
        elif to == routing.ASK_OWNER:
            ledger["questions"][goal] = {"bundle": plan.get("bundle"), "pr": plan.get("pr"),
                                         "pr_state": plan["pr_state"], "own": plan["own"], "tasks": plan["tasks"],
                                         "asked_at": None, "answer": None}
        if to in (routing.NEW, routing.QUEUE, routing.REOPEN):
            ledger["questions"].pop(goal, None)
        b = ledger["bundles"].get(plan.get("bundle") or "")
        tickets = b["tickets"] if b else sorted({ledger["tasks"][t]["ticket"] for t in plan["tasks"]})
        if to == routing.WORKER:
            plan["dispatch"] = b["dispatch"]
            tickets = list(dict.fromkeys(tickets + [ledger["tasks"][t]["ticket"] for t in plan["tasks"]]))
        plan.update(ticket=tickets[0], tickets=tickets, item=ledger["tickets"][tickets[0]].get("item"))
        out.append(plan)
    writer.write_ledger(ledger)
    return {"routes": out}


def question_of(ledger, raw):
    """(goal, its open question) or raises SystemExit."""
    goal = goal_arg(raw)
    q = routing.merge_question(ledger, goal) if goal else None
    if q is None:
        raise SystemExit(fail(f"{raw} has no open question; its PR may have merged or closed, and route goes on without "
                              "one"))
    return goal, q


def ack_ask(writer, ledger, args):
    if len(args) < 2:
        return aerosmith.usage_exit(USAGE)
    goal, q = question_of(ledger, args[0])
    if {task_of(ledger, raw)[0] for raw in args[1:]} != set(q["tasks"]):
        return fail(f"the question for {goal} is about {', '.join(q['tasks'])}; nothing was acknowledged, run route again")
    q["asked_at"] = q["asked_at"] or state_files.now_iso()
    writer.write_ledger(ledger)
    return {"goal": goal, "asked_at": q["asked_at"]}


def take_handed(ledger, bid, tids):
    """Puts the tasks that the bundle's worker was handed in the bundle. The owner's answer has done its work once no
    task of the goal is left for it."""
    work_ledger.join_bundle(ledger, bid, tids)
    goal = ledger["bundles"][bid]["goal"]
    if tids and not routing.open_tasks(ledger, goal):
        ledger["questions"].pop(goal, None)


def ack_handoff(home, writer, ledger, args):
    if len(args) < 3:
        return aerosmith.usage_exit(USAGE)
    bid, dispatch = args[:2]
    b, tids = bundle_of(ledger, bid), [task_of(ledger, raw)[0] for raw in args[2:]]
    new = [t for t in tids if (ledger["tasks"][t]["state"], ledger["tasks"][t]["bundle"]) != (work_ledger.BUNDLED, bid)]
    plan = routing.route_plan(aerosmith.load_config(home), ledger, b["goal"])
    if b["dispatch"] != dispatch or new and not (
            (plan["to"], plan.get("bundle")) == (routing.WORKER, bid) and set(new) <= set(plan["tasks"])):
        return fail(f"{', '.join(new or tids)} would not go to the worker {dispatch} of {bid} by now; nothing was "
                    "acknowledged, run route again")
    take_handed(ledger, bid, new)
    writer.write_ledger(ledger)
    return {"bundle": bid, "tasks": {t: ledger["tasks"][t]["state"] for t in tids}}


def ack_idle(writer, ledger, args):
    if not args:
        return aerosmith.usage_exit(USAGE)
    tids = [task_of(ledger, raw)[0] for raw in args]
    other = [t for t in tids if not work_ledger.stopped_idle(ledger["tasks"][t])]
    if other:
        return fail(f"{', '.join(other)} did not stop because no worker touched it; nothing was acknowledged")
    for t in tids:
        ledger["tasks"][t]["idle_told"] = True
    writer.write_ledger(ledger)
    return {"tasks": tids}


def answer(writer, ledger, args):
    if len(args) != 2 or args[1] not in (routing.MERGE, routing.SEPARATE):
        return aerosmith.usage_exit(USAGE)
    goal, q = question_of(ledger, args[0])
    q.update(answer=args[1], answered_at=state_files.now_iso())
    writer.write_ledger(ledger)
    return {"goal": goal, "bundle": q["bundle"], "pr": q["pr"], "answer": args[1]}


def bundle_view(ledger, bid):
    b = ledger["bundles"][bid]
    lead = work_ledger.lead_ticket(b)
    ticket = ledger["tickets"][lead]
    tasks = [dict({k: ledger["tasks"][t][k] for k in ("ticket", "kind", "ref", "title", "label", "action", "goal",
                                                      "before")}, id=t,
                  **({"opened_by_bot": True} if work_ledger.is_bot_issue(ledger["tasks"][t]) else {}))
             for t in b["tasks"] if ledger["tasks"][t]["state"] == work_ledger.BUNDLED]
    return {"bundle": bid, "goal": b["goal"], "mode": b["mode"], "base": b["base"], "before": b["before"],
            "target": ledger["targets"].get(str(work_ledger.goal_pr(b["goal"]))),
            "ticket": lead, "url": ticket.get("url", ""), "title": ticket.get("title", ""), "item": ticket.get("item"),
            "tickets": {t: {"url": ledger["tickets"][t].get("url", ""), "item": ledger["tickets"][t].get("item")}
                        for t in b["tickets"]},
            "run": b["run"], "pr": b["pr"], "tasks": tasks}


def next_bundle(home, state, agent=None):
    """Marks the oldest queued bundle running and prints it; exit 1 when none is queued, no slot is free, a
    running worker has the PR of each, or machine_gate.py says to wait.
    fix_comments says whether `done` will comment on the fixes, which the worker then reports."""
    cfg = aerosmith.load_config(home)
    worker_launch = aerosmith.resolve_worker_launch(cfg, home, agent=agent)
    limit = cfg.max_parallel_workers
    wait_for_turn(cfg, state)
    with state_writer.locked(state) as writer:  # after the resolve: agy takes seconds, and others write meanwhile
        ledger = work_ledger.read_ledger(state)
        running, queued = (work_ledger.bundles(ledger, (work_ledger.RUNNING,)),
                           work_ledger.bundles(ledger, (work_ledger.QUEUED,)))
        if not queued:
            return fail("no bundle is queued")
        if len(running) >= limit:
            return fail(f"all {limit} worker slots are busy; {len(queued)} queued")
        startable = routing.startable_bundles(ledger)
        if not startable:
            return fail(f"{len(queued)} queued: a running worker has the PR of each")
        bid, b = startable[0]
        gate = machine_gate.ask_for_worker(machine_gate.START, cfg.state_dir, idle=not running)
        if not gate.start:
            return fail(f"{len(queued)} queued: {gate}")
        b.update(state=work_ledger.RUNNING, dispatch=None, started_at=state_files.now_iso(), asked_at=None,
                 ended_at=None, silent_since=None)
        writer.write_ledger(ledger)
    return emit(dict(bundle_view(ledger, bid), fix_comments=cfg.post_fix_comments and bool(b["pr"]),
                     **worker_launch))


def wait_for_turn(cfg, state):
    """While a worker that another Automation or this one started keeps the turn, and there is memory. The next precheck
    comes only after half an hour, so that a bundle that waited for it would hardly ever run beside another one."""
    ledger = work_ledger.read_ledger(state)
    running = len(work_ledger.bundles(ledger, (work_ledger.RUNNING,)))
    if not routing.startable_bundles(ledger) or running >= cfg.max_parallel_workers:
        return
    stop_at = time.monotonic() + TURN_SECONDS
    while time.monotonic() < stop_at and machine_gate.ask_for_worker(machine_gate.LOOK, cfg.state_dir).soon:
        time.sleep(1)


def next_cmd(home, state, args):
    agent, args = aerosmith.agent_arg(args)
    if args:
        return aerosmith.usage_exit(USAGE)
    return next_bundle(home, state, agent=agent)


def started(writer, ledger, args):
    """The agent and the worker itself both call this. The first dispatch of a run is its worker, and stays."""
    flags = dict(zip(args[1::2], args[2::2]))
    if (len(args) != 1 + 2 * len(flags) or not {"--run", "--dispatch"} <= set(flags) <= {"--run", "--dispatch", "--item"}
            or not flags["--dispatch"] or not flags["--run"].isdigit() or not flags.get("--item", "1").isdigit()):
        return aerosmith.usage_exit(USAGE)
    bid, run, dispatch = args[0], int(flags["--run"]), flags["--dispatch"]
    b = bundle_of(ledger, bid, work_ledger.RUNNING)
    if b["run"] != run:
        return fail(f"run {run} of {bid} was given up, and run {b['run']} took its place; change nothing")
    if b["dispatch"] not in (None, dispatch):
        return fail(f"run {run} of {bid} has the worker {b['dispatch']}; change nothing")
    b["dispatch"] = dispatch
    ticket = ledger["tickets"][work_ledger.lead_ticket(b)]
    if "--item" in flags:
        ticket["item"] = int(flags["--item"])
    writer.write_ledger(ledger)
    return {"bundle": bid, "item": ticket["item"], "dispatch": dispatch}


def read_report(path):
    """The worker's report with every key, or raises SystemExit."""
    try:
        with open(path, encoding="utf-8") as f:
            report = json.load(f)
    except (OSError, ValueError) as e:
        raise SystemExit(fail(f"cannot read the report {path}: {e}")) from None
    if not isinstance(report, dict):
        raise SystemExit(fail("the report must be a JSON object"))
    pr = report.get("pr") or None
    if pr is not None and not (isinstance(pr, str) and pr_links.PR_URL.match(pr)):
        raise SystemExit(fail(f"the report's pr must be the PR's URL or null, not {pr!r}"))
    handled, left = report.get("handled") or [], report.get("left") or []
    if not all(isinstance(ids, list) and all(isinstance(t, str) for t in ids) for ids in (handled, left)):
        raise SystemExit(fail("the report's handled and left must be lists of task ids"))
    retarget, fixes = report.get("retarget") or {}, report.get("fixes") or {}
    if not isinstance(retarget, dict):
        raise SystemExit(fail("the report's retarget must map a task id to why its goal is wrong"))
    if not isinstance(fixes, dict):
        raise SystemExit(fail("the report's fixes must map a task id to its commit, path, lines, and reason"))
    return {"pr": pr, "handled": set(handled), "left": set(left), "retarget": retarget, "fixes": fixes,
            "reason": report.get("reason") or "the worker opened no PR"}


def outcome_of(tid, task, attempts, untouched, report, pr):
    """What the report makes of a task of its run. A task in left opens again, but the MAX_UNTOUCHED-th time it stops.
    With a PR, a task the report leaves out opens again, but one left out MAX_ATTEMPTS times stops; without one, it
    stops."""
    if tid in report["retarget"] and task["kind"] == work_ledger.ISSUE and task["action"] != aerosmith.REPAIR:
        return RETARGET
    if pr and tid in report["handled"]:
        return work_ledger.IN_PR
    if tid in report["left"]:
        return LEFT if untouched + 1 < work_ledger.MAX_UNTOUCHED else IDLE
    return work_ledger.OPEN if pr and attempts < work_ledger.MAX_ATTEMPTS else work_ledger.STOPPED


def counts_after(outcome, attempts, untouched):
    """A task's counts after the outcome of a run, from those it had when the run ended, with the run in attempts."""
    return {"attempts": attempts - (outcome in (LEFT, IDLE, RETARGET)),
            "untouched": untouched + (outcome in (LEFT, IDLE))}


def apply_outcome(task, tid, outcome, bid, counts, report, pr):
    task.update(counts_after(outcome, *counts), bundle=bid, idle_told=False if outcome == IDLE else None)
    if outcome == work_ledger.IN_PR:
        task.update(state=work_ledger.IN_PR, reason=None)
    elif outcome in (work_ledger.OPEN, LEFT):
        task.update(state=work_ledger.OPEN, reason=None)
    elif outcome == RETARGET:
        task.update(state=work_ledger.OPEN, reason=None, goal=None,
                    retarget=str(report["retarget"][tid]) or "goal is wrong")
    else:
        task.update(state=work_ledger.STOPPED,
                    reason=f"{task['untouched']} workers did no work on it" if outcome == IDLE else
                    report["reason"] if not pr else f"the worker left it out of the PR {task['attempts']} times")


def as_left(b, bid, task, outcome):
    """Whether the bundle and the task are still as `done` left them with that outcome. The task's bundle tells one that
    was in another bundle or was opened again since, and its goal one that `target` gave another goal. A task this
    report sent back never counts: its goal is gone, and only `target` names one."""
    done_state = work_ledger.PR_OPEN if b["reported"]["pr"] else work_ledger.BUNDLE_STOPPED
    if task["bundle"] != bid or (task.get("goal") or {}).get("key") != b["goal"]:
        return False
    return b["state"] == done_state and task["state"] == {
        work_ledger.IN_PR: work_ledger.IN_PR, work_ledger.OPEN: work_ledger.OPEN, LEFT: work_ledger.OPEN,
        work_ledger.STOPPED: work_ledger.STOPPED, IDLE: work_ledger.STOPPED}.get(outcome)


def first_report(b, tasks, report):
    """Frees the running bundle's slot and starts the record of its run's report. `added`: the PR was there before
    the run. `attempts` and `untouched`: the run's tasks, with the counts each had, which a later run changes."""
    of_run = [t for t in b["tasks"] if tasks[t]["state"] == work_ledger.BUNDLED]
    had = (b["pr"] or {}).get("url")
    pr = report["pr"] or had
    b["reported"] = {"run": b["run"], "pr": pr, "outcomes": {},
                     "added": bool(had) and github.pr_number(had) == github.pr_number(pr),
                     "attempts": {t: tasks[t]["attempts"] for t in of_run},
                     "untouched": {t: tasks[t].get("untouched", 0) for t in of_run}}
    if pr:
        b.update(state=work_ledger.PR_OPEN, pr=dict(b["pr"] or {}, url=pr, state=(b["pr"] or {}).get("state")),
                 dispatch=None)
    else:
        b.update(state=work_ledger.BUNDLE_STOPPED, reason=report["reason"], dispatch=None)


def record_report(ledger, bid, run, report):
    """Applies the report of that run to the bundle and the tasks of the run; returns whether that changed the ledger.
    The report of another run than the bundle's present one is refused: it would end the work of a later worker.

    The same report again changes nothing. A corrected one changes only the tasks whose outcome differs, and is
    refused as a whole when one of them has moved on."""
    b, tasks = bundle_of(ledger, bid), ledger["tasks"]
    if b["run"] != run:
        raise SystemExit(fail(f"{bid} is at run {b['run']}, not run {run}; nothing was changed"))
    first = b["state"] == work_ledger.RUNNING
    if first:
        # The worker has these too: the agent that handed them over died before ack_handoff.
        take_handed(ledger, bid, [t for t in sorted(report["handled"] | set(report["retarget"]))
                                  if tasks.get(t, {}).get("state") == work_ledger.OPEN
                                  and (tasks[t].get("goal") or {}).get("key") == b["goal"]])
        first_report(b, tasks, report)
    elif (b.get("reported") or {}).get("run") != b["run"]:
        raise SystemExit(fail(f"{bid} is {b['state']}, not {work_ledger.RUNNING}"))
    reported = b["reported"]
    pr = report["pr"] or (b["pr"] or {}).get("url")
    if pr != reported["pr"]:
        raise SystemExit(fail(f"the report of {bid} is recorded with {reported['pr'] or 'no PR'}, not {pr or 'no PR'}"))
    counts = {t: (n, reported.get("untouched", {}).get(t, 0)) for t, n in reported["attempts"].items()}
    outcomes = {t: outcome_of(t, tasks[t], *n, report, pr) for t, n in counts.items()}
    before = reported["outcomes"]
    changed = [t for t, outcome in outcomes.items() if before.get(t) != outcome]
    moved = [t for t in changed if t in before and not as_left(b, bid, tasks[t], before[t])]
    if moved:
        raise SystemExit(fail(f"{', '.join(moved)} moved on since the report of {bid} was recorded, so this one "
                              "changes nothing (state.py show)"))
    if not first and not changed:
        return False
    for t in changed:
        apply_outcome(tasks[t], t, outcomes[t], bid, counts[t], report, pr)
    b["tasks"] = [t for t in dict.fromkeys(b["tasks"] + changed)
                  if outcomes.get(t) in (work_ledger.IN_PR, work_ledger.STOPPED, IDLE)
                  or t not in outcomes and tasks[t]["state"] == work_ledger.IN_PR]
    reported["outcomes"] = outcomes
    return True


def check_links(ledger, b):
    """(the PR as gh reads it, or None; `links` of done's output). Checks the issues of earlier runs too."""
    tasks, reported = ledger["tasks"], b["reported"]
    inside = {t: tasks[t]["ref"] for t in b["tasks"] if tasks[t]["kind"] == work_ledger.ISSUE
              and tasks[t]["state"] in (work_ledger.IN_PR, work_ledger.MERGED)}
    outside = {t: tasks[t]["ref"] for t, outcome in reported["outcomes"].items()
               if tasks[t]["kind"] == work_ledger.ISSUE and outcome != work_ledger.IN_PR}
    bot_issues = frozenset(t for t, task in tasks.items() if work_ledger.is_bot_issue(task))
    if not reported["pr"] or not (inside or outside or bot_issues):
        return None, pr_links.links(pr_links.NONE)
    try:
        pr = pr_links.read_pr(reported["pr"], bot_issues)
    except github.GhError as e:
        return None, pr_links.links(pr_links.UNREAD, error=str(e))
    return pr, pr_links.check(pr, inside, outside)


def comment_fixes(home, ledger, b, pr, report):
    """With post_fix_comments, one comment per issue this run fixed in a PR that was there before it, once the PR has
    the right link to the issue."""
    reported = b["reported"]
    fixes = {t: (ledger["tasks"][t]["ref"], report["fixes"].get(t)) for t, outcome in reported["outcomes"].items()
             if outcome == work_ledger.IN_PR and pr and pr.has_right_link(t)}
    if not reported["added"] or not fixes:
        return {}
    try:
        wanted = aerosmith.load_config(home).post_fix_comments
    except aerosmith.ConfigError as e:
        return {t: {"status": pr_links.FAILED, "error": f"cannot tell whether to comment: {e}"} for t in fixes}
    return pr_links.post_fixes(pr, fixes) if wanted else {}


def finish(bid, pr, links, comments):
    """Says on stderr what is left to do; returns the exit code."""
    def of(status):
        return [f"The comment for {t}: {c['error']}" for t, c in comments.items() if c["status"] == status]

    must_fix = (pr_links.advice(pr, links) if links["status"] == pr_links.MISMATCH else []) + of(pr_links.INVALID)
    try_again = ([f"cannot read the PR's links: {links['error']}"] if links["status"] == pr_links.UNREAD else []
                 ) + of(pr_links.FAILED)
    if not must_fix and not try_again:
        return 0
    todo = ("Run the same done again:" if not must_fix else "Its PR has merged:" if pr and pr.merged
            else "Fix this, then run the same done again:")
    print("\n".join([f"The report of {bid} is recorded; do not start its work again. {todo}"] + must_fix + try_again),
          file=sys.stderr)
    return MUST_FIX if must_fix else TRY_AGAIN


def lost(writer, ledger, bid, run, dispatch):
    """Records that the worker of that run ended without a report. The next precheck gives the run up. The dispatch tells
    it from a worker that `started` refused, whose end leaves the run's own worker at work."""
    b = bundle_of(ledger, bid, work_ledger.RUNNING)
    if b["run"] != run:
        return fail(f"{bid} is at run {b['run']}, not run {run}; nothing was changed")
    if b["dispatch"] != dispatch:
        return fail(f"the worker of run {run} of {bid} is {b['dispatch'] or 'not recorded yet'}, not {dispatch}; nothing "
                    "was changed")
    b.update(worker_runs.without_report(b, state_files.utcnow()))
    writer.write_ledger(ledger)
    return {"bundle": bid, "lost": True}


def done(home, state, args):
    """Records the report, then checks the PR's links on GitHub, then comments. The record is written first, so
    neither GitHub nor a broken config holds a bundle's slot. With --dispatch, records that there is no report."""
    flags = dict(zip(args[1::2], args[2::2]))
    if (len(args) != 5 or set(flags) not in ({"--run", "--report"}, {"--run", "--dispatch"})
            or not flags["--run"].isdigit()):
        return aerosmith.usage_exit(USAGE)
    if "--dispatch" in flags:
        with state_writer.locked(state) as writer:
            result = lost(writer, work_ledger.read_ledger(state), args[0], int(flags["--run"]), flags["--dispatch"])
        return result if isinstance(result, int) else emit(result)
    bid, run, report = args[0], int(flags["--run"]), read_report(flags["--report"])
    with state_writer.locked(state) as writer:
        ledger = work_ledger.read_ledger(state)
        if record_report(ledger, bid, run, report):
            writer.write_ledger(ledger)
    b = ledger["bundles"][bid]
    pr, links = check_links(ledger, b)
    comments = comment_fixes(home, ledger, b, pr, report)
    named = report["handled"] | report["left"] | set(b["tasks"]) | set(b["reported"]["outcomes"])
    emit({"bundle": bid, "state": b["state"], "item": ledger["tickets"][work_ledger.lead_ticket(b)].get("item"),
          "items": {t: ledger["tickets"][t].get("item") for t in b["tickets"]},
          "tasks": {t: ledger["tasks"][t]["state"] for t in sorted(named) if t in ledger["tasks"]},
          "idle": sorted(t for t in b["tasks"] if b["reported"]["outcomes"].get(t) == IDLE),
          "links": links, "comments": comments})
    return finish(bid, pr, links, comments)


def stop(writer, ledger, args):
    if len(args) != 2:
        return aerosmith.usage_exit(USAGE)
    b = bundle_of(ledger, args[0], *work_ledger.OPEN_BUNDLE_STATES)
    work_ledger.uncount_unstarted(ledger, b)
    for tid in b["tasks"]:
        if ledger["tasks"][tid]["state"] in (work_ledger.BUNDLED, work_ledger.IN_PR):
            ledger["tasks"][tid].update(state=work_ledger.STOPPED, reason=args[1])
    b.update(state=work_ledger.BUNDLE_STOPPED, reason=args[1], dispatch=None)
    writer.write_ledger(ledger)
    return {"bundle": args[0], "state": b["state"]}


def ack_stop(state, since):
    with state_writer.locked(state) as writer:
        stop_file = state_files.read_json(state.stop)
        if not stop_file:
            print("no stop to acknowledge")
            return 0
        if stop_file.get("since") != since:
            return fail(f"stop.json is about another stop, since {stop_file.get('since')}: {stop_file.get('message')}; "
                        "nothing was acknowledged")
        writer.write_stop(dict(stop_file, reported=True))
    print(f"acknowledged: {stop_file.get('message')}")
    return 0


def main(argv):
    try:
        return run_command(argv)
    except state_writer.LockBusy as e:
        return fail(f"nothing was changed: {e}")


def run_command(argv):
    home, rest = aerosmith.home_arg(argv)
    if not rest:
        return aerosmith.usage_exit(USAGE)
    state = state_files.State(aerosmith.resolve_state_dir(home))
    cmd, args = rest[0], rest[1:]
    if cmd == "claim" and not args:
        return claim(state)
    if cmd == "release" and len(args) == 1:
        return release(state, args[0])
    if cmd == "ack-event" and len(args) == 2:
        return ack_event(state, *args)
    if cmd == "ack-stop" and len(args) == 1:
        return ack_stop(state, args[0])
    if cmd == "unreported-stop" and not args:
        stop_file = state_files.read_json(state.stop)
        return 0 if stop_file and not stop_file.get("reported") else 1
    if cmd == "show" and not args:
        print(json.dumps({name: state_files.read_json(getattr(state, name))
                          for name in ("ledger", "pending", "processing", "stop")}, ensure_ascii=False, indent=2))
        return 0
    waiting = {"next": lambda: next_cmd(home, state, args),  # each takes the lock only after what it waits for
               "target": lambda: target(home, state, args),
               "done": lambda: done(home, state, args)}
    # Each returns what to print as JSON, or an exit code when it already said why not.
    commands = {"label": lambda writer, ledger: label(home, writer, ledger, args),
                "route": lambda writer, ledger: (route(home, writer, ledger) if not args
                                                 else aerosmith.usage_exit(USAGE)),
                "ack-ask": lambda writer, ledger: ack_ask(writer, ledger, args),
                "ack-handoff": lambda writer, ledger: ack_handoff(home, writer, ledger, args),
                "ack-idle": lambda writer, ledger: ack_idle(writer, ledger, args),
                "answer": lambda writer, ledger: answer(writer, ledger, args),
                "ask-target": lambda writer, ledger: ask_target(writer, ledger, args),
                "stop-task": lambda writer, ledger: stop_task(writer, ledger, args),
                "reopen-task": lambda writer, ledger: reopen_task(writer, ledger, args),
                "started": lambda writer, ledger: started(writer, ledger, args),
                "stop": lambda writer, ledger: stop(writer, ledger, args)}
    if cmd not in waiting and cmd not in commands:
        return aerosmith.usage_exit(USAGE)
    if work_ledger.read_ledger(state) is None:
        return fail("no state.json yet; record the baseline first (precheck.py --baseline)")
    try:
        if cmd in waiting:
            return waiting[cmd]()
        with state_writer.locked(state) as writer:
            result = commands[cmd](writer, work_ledger.read_ledger(state))
        return result if isinstance(result, int) else emit(result)
    except aerosmith.ConfigError as e:
        print(e, file=sys.stderr)
        return 10


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
