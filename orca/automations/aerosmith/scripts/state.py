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
    state.py [--home DIR] answer <goal> merge|new        the owner's answer to a route's ask (goal: pr#N, a
                                                         ticket id, or an issue's OWNER/REPO#N): join that PR,
                                                         or make a new bundle and PR
    state.py [--home DIR] next [--agent ID]              starts the oldest queued bundle, but one that jobs.py
                                                         take chose before any other, if a slot is free and
                                                         machine_gate.py says that a worker may start; waits up to
                                                         90 seconds while another one has only just started
    state.py [--home DIR] started <bundle> --run R --dispatch D [--item N]
                                                         records the worker of the run of a bundle `next` started; exit
                                                         1 when that run was given up or has another worker, and this
                                                         one must change nothing
    state.py [--home DIR] take-handed <bundle> --run R --report FILE
                                                         before the work is appended to the tickets and before `done`:
                                                         puts the tasks of the report in the bundle that run R's worker
                                                         was handed by an agent that died before ack-handoff; prints
                                                         the tickets to append to. Exit 1 and no change when R is not
                                                         the bundle's run, or it is over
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
    state.py [--home DIR] ack-idle <task>... --item N --question TEXT
                                                         the owner has been asked about these tasks, which `done` named
                                                         in `idle`, with this --ask text on the Orca item N. Without
                                                         it, a later run is told of them. `remind` reminds the owner
                                                         until they answer
    state.py [--home DIR] stop <bundle> <reason>         stops a bundle and its tasks
    state.py [--home DIR] release <generated_at>         deletes the processing.json that claim printed with this
                                                         generated_at; exit 1 when another claim replaced it
    state.py [--home DIR] ack-event <generated_at> <id> [--item N --question TEXT]
                                                         the owner or the workers have been told about this event of
                                                         the claim, or about each change of this ticket in it; without
                                                         it, those of an agent that died go to the next one. Exit 1
                                                         when another claim replaced it. A worker_lost event needs
                                                         the item and the --ask text of its question, as ack-idle
    state.py [--home DIR] ack-stop <since> <item>        the owner has been told about the stop.json with this since,
                                                         on the Orca item with this number; exit 1 when it is about
                                                         another stop by now
    state.py [--home DIR] unreported-stop                exit 0 when stop.json is not reported yet
    state.py [--home DIR] reminder-due                   exit 0 when the owner was told a day ago or more of stop.json
                                                         or of a question without an answer
    state.py [--home DIR] remind                         then tells them again, on the same item
    state.py [--home DIR] answered <item>                the owner answered the questions on the item in words of their
                                                         own, so `remind` leaves them
    state.py [--home DIR] show
"""
import json
import os
import re
import sys

import aerosmith
import github
import machine_gate
import own_work
import owner_questions
import reports
import routing
import state_files
import state_writer
import work_ledger
import worker_turn
from ledger_args import bundle_of, emit, fail, task_of

import orca_items  # aerosmith puts orca/lib on sys.path
import reminders
from notion_codex import normalize_id

USAGE = __doc__.split("\n\n", 1)[1]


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


def question_args(args):
    """(the other arguments, the item, the question) of `... --item N --question TEXT`, or (args, None, None)."""
    flags = dict(zip(args[-4::2], args[-3::2]))
    if len(args) > 4 and set(flags) == {"--item", "--question"} and flags["--item"].isdigit():
        return args[:-4], flags["--item"], flags["--question"]
    return args, None, None


def ack_event(state, args):
    """Another claim may hold a later change of the same ticket, which this agent did not see."""
    rest, item, prompt = question_args(args)
    if len(rest) != 2:
        return aerosmith.usage_exit(USAGE)
    generated_at, told = rest
    question, claimed = None, state_files.read_json(state.processing) or {}
    event = next((e for e in claimed.get("events", []) if e["id"] == told), None)
    if event and claimed["generated_at"] == generated_at:
        if (event["kind"] == owner_questions.WORKER_LOST) != (item is not None):
            return aerosmith.usage_exit("a worker_lost event, and no other, needs --item <N> --question <its --ask text>")
        question = item and owner_questions.find(event["tasks"], item, prompt)
    with state_writer.locked(state) as writer:
        processing = state_files.read_json(state.processing) or {}
        if processing.get("generated_at") != generated_at:
            return fail("processing.json does not hold the events of this claim; nothing was acknowledged")
        entries = [e for e in processing.get("changed", []) + processing.get("events", []) if e["id"] == told]
        if not entries:
            return fail(f"{told} is neither an event nor a changed ticket of processing.json")
        for e in entries:
            e["told"] = True
        if question:
            owner_questions.of(state).keep(writer, told, question)
        writer.write_processing(processing)
    print(f"acknowledged: {told}")
    return 0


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


def reopen_task(state, writer, ledger, args):
    if len(args) != 1:
        return aerosmith.usage_exit(USAGE)
    tid, task = task_of(ledger, args[0])
    if task["state"] != work_ledger.STOPPED:
        return fail(f"{tid} is {task['state']}; only a stopped task opens again")
    work_ledger.open_again(ledger, tid)
    if work_ledger.is_from_github(tid, task):
        task.update(returned=0, asked_until=state_files.now_iso())
    writer.write_ledger(ledger)
    owner_questions.of(state).prune(writer)
    return {"id": tid, "state": task["state"]}


def goal_arg(raw):
    """A goal from the command line: pr#N, an issue's id OWNER/REPO#N, or a ticket id (which is the ticket's goal)."""
    if work_ledger.goal_pr(raw.lower()) is not None or re.fullmatch(r"[\w.-]+/[\w.-]+#\d+", raw):
        return raw.lower()
    return normalize_id(raw)


def takes_goal(ledger, raw, source):
    """(id, task) of an issue task that can take a goal from the source, or raises SystemExit."""
    tid, task = task_of(ledger, raw)
    if task["kind"] != work_ledger.ISSUE or task["state"] not in (work_ledger.UNLABELED, work_ledger.OPEN):
        raise SystemExit(fail(f"{tid} is a {task['kind']} task that is {task['state']}; only an issue task not yet in a "
                              "bundle takes a goal"))
    if work_ledger.is_from_github(tid, task):
        raise SystemExit(fail(f"{tid} was taken from GitHub and gets a new PR on the default branch; it takes no goal"))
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
    reports.take_handed(ledger, bid, new)
    writer.write_ledger(ledger)
    return {"bundle": bid, "tasks": {t: ledger["tasks"][t]["state"] for t in tids}}


def idle_tasks(ledger, args):
    tids = [task_of(ledger, raw)[0] for raw in args]
    other = [t for t in tids if not work_ledger.stopped_idle(ledger["tasks"][t])]
    if other:
        raise SystemExit(fail(f"{', '.join(other)} did not stop because no worker touched it; nothing was acknowledged"))
    return tids


def ack_idle(state, args):
    args, item, prompt = question_args(args)
    if item is None:
        return aerosmith.usage_exit(USAGE)
    question = owner_questions.find(idle_tasks(work_ledger.read_ledger(state), args), item, prompt)
    with state_writer.locked(state) as writer:
        ledger = work_ledger.read_ledger(state)
        tids = idle_tasks(ledger, args)
        owner_questions.of(state).keep(writer, owner_questions.idle_name(tids), question)
        for t in tids:
            ledger["tasks"][t]["idle_told"] = True
        writer.write_ledger(ledger)
    return emit({"tasks": tids})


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
    """Marks the bundle that starts next running, and prints it. Exit 1, with why on stderr, when none can start.
    What GitHub has of the work on an issue is read without the lock, so nothing starts when the queue changed meanwhile.
    fix_comments says whether `done` will comment on the fixes, which the worker then reports."""
    cfg = aerosmith.load_config(home)
    worker_launch = aerosmith.resolve_worker_launch(cfg, home, agent=agent)
    limit = cfg.max_parallel_workers
    wait_for_turn(cfg, state)
    try:
        known, branch = own_work_on_first(cfg, work_ledger.read_ledger(state), state_files.chosen_bundles(state))
    except github.GhError as e:
        return fail(f"nothing was started: cannot read what GitHub has of the work: {e}")
    with state_writer.locked(state) as writer:  # after the resolve: agy takes seconds, and others write meanwhile
        ledger = work_ledger.read_ledger(state)
        running, queued = (work_ledger.bundles(ledger, (work_ledger.RUNNING,)),
                           work_ledger.bundles(ledger, (work_ledger.QUEUED,)))
        if not queued:
            return fail("no bundle is queued")
        if len(running) >= limit:
            return fail(f"all {limit} worker slots are busy; {len(queued)} queued")
        startable = routing.startable_bundles(ledger, state_files.chosen_bundles(state))
        if not startable:
            return fail(f"{len(queued)} queued: a running worker has the PR of each"
                        + (", or a PR for another issue with its title is open"
                           if any(work_ledger.issue_of(ledger, b) for _, b in queued) else ""))
        bid, b = startable[0]
        if work_ledger.issue_of(ledger, b) and not b["pr"] and bid != known:
            return fail("nothing was started: the queue changed meanwhile; a later run starts it")
        gate = machine_gate.ask_for_worker(machine_gate.START, cfg.state_dir, idle=not running)
        if not gate.start:
            return fail(f"{len(queued)} queued: {gate}")
        b.update(state=work_ledger.RUNNING, dispatch=None, started_at=state_files.now_iso(), asked_at=None,
                 ended_at=None, silent_since=None)
        if bid == known and not b["pr"]:
            b.update(branch=branch.name, pr=branch.pr)
        writer.write_ledger(ledger)
    return emit(dict(bundle_view(ledger, bid), fix_comments=cfg.post_fix_comments and bool(b["pr"]),
                     **({"branch": b["branch"], "branch_pushed": bool(b["pr"]) or branch.pushed} if "branch" in b else {}),
                     **worker_launch))


def own_work_on_first(cfg, ledger, chosen):
    """(the id of the first startable bundle, the own_work.NextBranch of its issue), or (None, None) when there is nothing
    to read: no slot is free, no bundle can start, or it is of a ticket or has its PR."""
    if len(work_ledger.bundles(ledger, (work_ledger.RUNNING,))) >= cfg.max_parallel_workers:
        return None, None
    for bid, b in routing.startable_bundles(ledger, chosen)[:1]:
        tid = work_ledger.issue_of(ledger, b)
        if tid and not b["pr"]:
            others = {routing.pr_number(other) for _, other in
                      work_ledger.bundles(ledger, work_ledger.OPEN_BUNDLE_STATES)}
            return bid, own_work.next_branch(cfg.repository, tid, others)
    return None, None


def wait_for_turn(cfg, state):
    """When a bundle may start. The next precheck comes only after half an hour, so that a bundle that waited for it would
    hardly ever run beside another one."""
    ledger = work_ledger.read_ledger(state)
    running = len(work_ledger.bundles(ledger, (work_ledger.RUNNING,)))
    if routing.startable_bundles(ledger) and running < cfg.max_parallel_workers:
        worker_turn.wait_for_turn(cfg.state_dir)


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


def take_handed(writer, ledger, args):
    """What `done` does first, on its own, because only a running bundle's tickets take a section."""
    if len(args) != 5 or args[1] != "--run" or not args[2].isdigit() or args[3] != "--report":
        return aerosmith.usage_exit(USAGE)
    bid, run, report = args[0], int(args[2]), reports.read_report(args[4])
    b = bundle_of(ledger, bid, work_ledger.RUNNING)
    if b["run"] != run:
        return fail(f"{bid} is at run {b['run']}, not run {run}; nothing was changed")
    reports.take_reported(ledger, bid, report)
    writer.write_ledger(ledger)
    return {"bundle": bid, "tickets": b["tickets"], "tasks": b["tasks"]}


def done(home, state, args):
    """Records the report, then checks the PR's links on GitHub, then comments. The record is written first, so
    neither GitHub nor a broken config holds a bundle's slot. With --dispatch, records that there is no report."""
    flags = dict(zip(args[1::2], args[2::2]))
    if (len(args) != 5 or set(flags) not in ({"--run", "--report"}, {"--run", "--dispatch"})
            or not flags["--run"].isdigit()):
        return aerosmith.usage_exit(USAGE)
    if "--dispatch" in flags:
        with state_writer.locked(state) as writer:
            result = reports.lost(writer, work_ledger.read_ledger(state), args[0], int(flags["--run"]), flags["--dispatch"])
        return result if isinstance(result, int) else emit(result)
    bid, run, report = args[0], int(flags["--run"]), reports.read_report(flags["--report"])
    with state_writer.locked(state) as writer:
        ledger = work_ledger.read_ledger(state)
        if reports.record_report(ledger, bid, run, report):
            writer.write_ledger(ledger)
    b = ledger["bundles"][bid]
    pr, links = reports.check_links(ledger, b)
    comments = reports.comment_fixes(home, ledger, b, pr, report)
    named = report["handled"] | report["left"] | set(b["tasks"]) | set(b["reported"]["outcomes"])
    emit({"bundle": bid, "state": b["state"], "item": ledger["tickets"][work_ledger.lead_ticket(b)].get("item"),
          "items": {t: ledger["tickets"][t].get("item") for t in b["tickets"]},
          "tasks": {t: ledger["tasks"][t]["state"] for t in sorted(named) if t in ledger["tasks"]},
          "idle": sorted(t for t in b["tasks"] if b["reported"]["outcomes"].get(t) == reports.IDLE or
                         work_ledger.is_from_github(t, ledger["tasks"][t])
                         and work_ledger.stopped_idle(ledger["tasks"][t])),
          "links": links, "comments": comments})
    return reports.finish(bid, pr, links, comments)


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


def ack_stop(state, since, item):
    with state_writer.locked(state) as writer:
        stop_file = state_files.read_json(state.stop)
        if not stop_file:
            print("no stop to acknowledge")
            return 0
        if stop_file.get("since") != since:
            return fail(f"stop.json is about another stop, since {stop_file.get('since')}: {stop_file.get('message')}; "
                        "nothing was acknowledged")
        writer.write_stop(dict(stop_file, reported=True, told=reminders.told_on(item)))
    print(f"acknowledged: {stop_file.get('message')}")
    return 0


def main(argv):
    try:
        return run_command(argv)
    except state_writer.LockBusy as e:
        return fail(f"nothing was changed: {e}")
    except (reminders.NotAsked, orca_items.OrcaError) as e:
        return fail(f"nothing was acknowledged: {e}")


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
    if cmd == "ack-event" and len(args) in (2, 6):
        return ack_event(state, args)
    if cmd == "ack-stop" and len(args) == 2 and args[1].isdigit():
        return ack_stop(state, *args)
    if cmd in ("reminder-due", "remind") and not args:
        told = owner_questions.of(state)
        return told.send() if cmd == "remind" else 0 if told.due() else 1
    if cmd == "answered" and len(args) == 1 and args[0].isdigit():
        owner_questions.of(state).answered(args[0])
        return 0
    if cmd == "unreported-stop" and not args:
        stop_file = state_files.read_json(state.stop)
        return 0 if stop_file and not stop_file.get("reported") else 1
    if cmd == "show" and not args:
        print(json.dumps({name: state_files.read_json(getattr(state, name))
                          for name in ("ledger", "pending", "processing", "stop", "owner_questions")}, ensure_ascii=False, indent=2))
        return 0
    waiting = {"next": lambda: next_cmd(home, state, args),  # each takes the lock only after what it waits for
               "target": lambda: target(home, state, args),
               "ack-idle": lambda: ack_idle(state, args),
               "done": lambda: done(home, state, args)}
    # Each returns what to print as JSON, or an exit code when it already said why not.
    commands = {"label": lambda writer, ledger: label(home, writer, ledger, args),
                "route": lambda writer, ledger: (route(home, writer, ledger) if not args
                                                 else aerosmith.usage_exit(USAGE)),
                "ack-ask": lambda writer, ledger: ack_ask(writer, ledger, args),
                "ack-handoff": lambda writer, ledger: ack_handoff(home, writer, ledger, args),
                "answer": lambda writer, ledger: answer(writer, ledger, args),
                "ask-target": lambda writer, ledger: ask_target(writer, ledger, args),
                "stop-task": lambda writer, ledger: stop_task(writer, ledger, args),
                "reopen-task": lambda writer, ledger: reopen_task(state, writer, ledger, args),
                "started": lambda writer, ledger: started(writer, ledger, args),
                "take-handed": lambda writer, ledger: take_handed(writer, ledger, args),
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
