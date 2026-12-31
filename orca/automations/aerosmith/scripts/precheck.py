#!/usr/bin/env python3
"""Finds work without running a model: new tasks on the owner's tickets (or, with source: github in
the config, new issues of the repository), labels to give, bundles to route or start, and PRs that landed or closed.
Writes <state>/state.json and <state>/pending.json.

    precheck.py [--home DIR] [--agent ID]   detect changes and write pending.json when there is work
    precheck.py [--home DIR] --baseline     record every ticket there now, with its issues, as never to be worked
                                            (source: notion only; one that reads GitHub starts with every open issue)

A queued bundle with a free slot wakes an agent only when this machine has room for one more worker
(machine_gate.py, which writes in a folder of its own under /tmp). When only the turn of another worker is in the way,
it wakes one too, and `state.py next` waits for that turn.

Exit codes: 0 wrote pending.json (or recorded the baseline); 1 nothing to do or busy; 2 usage;
10 config, 11 account, 12 schema, 13 adapter, connector, or gh, 14 no baseline yet, 15 Jev enabled with no
API key, 16 the data source has no last_edited_time property. A stop (10 and up) is printed as
`stopped (<code> <kind>): <message>` and written to <state>/stop.json.
"""
import copy
import datetime
import os
import sys
import time

import aerosmith
import github
import issue_rounds
import issue_source
import machine_gate
import notion_source
import own_work
import routing
import state_files
import state_writer
import work_ledger
import worker_runs
from stops import Stop

BUSY_PROCESSING_SECONDS = 60 * 60
BUSY_PENDING_SECONDS = 15 * 60

PR_CLOSED_REASON = "the PR was closed without merging"


def gh(args):
    try:
        return github.gh_json(args)
    except github.GhError as e:
        raise Stop("github", str(e)) from None


def check_issues(cfg, ledger):
    """Closes the unworked issue tasks whose issue is closed or deleted, and gathers the candidate goal PRs of those that
    have no goal yet."""
    for tid, task in sorted(ledger["tasks"].items()):
        if task["kind"] != work_ledger.ISSUE or task["state"] not in (work_ledger.UNLABELED, work_ledger.OPEN):
            continue
        needs_goal = not task.get("goal")
        fields = "state,body,comments,closedByPullRequestsReferences" if needs_goal else "state"
        try:
            view = github.view_issue(task["ref"], fields)
            if view is None:
                task.update(state=work_ledger.CLOSED, reason="GitHub has no issue with this number; it may be deleted")
            elif view.get("state") != "OPEN":
                task.update(state=work_ledger.CLOSED, reason="the issue is closed")
            elif needs_goal:
                task["candidates"] = github.issue_candidates(ledger, cfg.repository, int(tid.rsplit("#", 1)[1]),
                                                             view)
        except github.GhError as e:
            raise Stop("github", str(e)) from None


def make_bot_issues_repairs(ledger, now):
    for tid, task in ledger["tasks"].items():
        if task["state"] == work_ledger.UNLABELED and work_ledger.is_bot_issue(task):
            work_ledger.open_repair(task, tid, now)


def leave_queue(ledger):
    """Takes each issue from GitHub that is no longer one to work on out of the queue. Its task stays open, and joins the
    queue again when the issue is one to work on again."""
    for bid, b in work_ledger.bundles(ledger, (work_ledger.QUEUED,)):
        tid = work_ledger.issue_of(ledger, b)
        if tid and not ledger["tickets"][tid].get("active"):
            work_ledger.leave_queue(ledger, bid, "the issue was no longer one to work on before work started")


def refresh_targets(cfg, ledger):
    """Reads again the goal PR of every goal with open tasks or a queued join_target bundle, so route sees it as it
    is now. A queued join_target bundle whose goal PR merged meanwhile opens a new PR on the branch it landed on
    instead; one whose goal PR closed stops, and its tasks open again for the owner to name another goal."""
    queued = work_ledger.bundles(ledger, (work_ledger.QUEUED,))
    numbers = sorted(({work_ledger.goal_pr(t["goal"]["key"]) for t in ledger["tasks"].values()
                       if t["state"] == work_ledger.OPEN and t.get("goal")}
                      | {work_ledger.goal_pr(b["goal"]) for _, b in queued if b["mode"] == work_ledger.JOIN_TARGET})
                     - {None})
    if not numbers:
        return
    try:
        me = github.gh_user()
        for n in numbers:
            told = ledger["targets"].get(str(n), {}).get("told_closed")
            ledger["targets"][str(n)] = dict(github.read_target(cfg.repository, n, me), told_closed=told)
    except github.GhError as e:
        raise Stop("github", str(e)) from None
    for bid, b in queued:
        target = ledger["targets"].get(str(work_ledger.goal_pr(b["goal"])), {})
        if b["mode"] != work_ledger.JOIN_TARGET or target.get("state") not in ("merged", "closed"):
            continue
        if target["state"] == "merged":
            b.update(mode=work_ledger.NEW_PR, pr=None, base=target.get("landing"))
            continue
        work_ledger.leave_queue(ledger, bid, "the goal PR closed without merging before work started")


def bundle_event(ledger, kind, bid, b, **extra):
    lead = work_ledger.lead_ticket(b)
    return dict({"id": f"{kind}:{bid}", "kind": kind, "bundle": bid, "ticket": lead, "tickets": list(b["tickets"]),
                 "pr": (b.get("pr") or {}).get("url"), "item": ledger["tickets"][lead].get("item"),
                 "tasks": list(b["tasks"])}, **extra)


def check_prs(cfg, ledger):
    """Records the state of the PR of each open bundle, but for a queued one of tickets, and moves a bundle whose PR is
    open and whose worker is done forward when the PR merged or closed; returns the events the owner is told of: a PR
    closed without merging, and, once per PR, a PR a bundle's PR had to merge before that merged first. A
    queued bundle of an issue from GitHub whose PR is over leaves the queue, so that no worker starts on it."""
    events = []
    for bid, b in work_ledger.bundles(ledger, work_ledger.OPEN_BUNDLE_STATES):
        if not (b.get("pr") or {}).get("url") or b["state"] == work_ledger.QUEUED and not work_ledger.issue_of(ledger, b):
            continue
        state = github.pr_state(gh(["pr", "view", b["pr"]["url"], "--json", "state,isDraft,reviewDecision"]))
        b["pr"]["state"] = state
        if b["state"] == work_ledger.QUEUED and state in ("merged", "closed"):
            work_ledger.leave_queue(ledger, bid, None)
        if b["state"] == work_ledger.PR_OPEN and state in ("merged", "closed"):
            work_ledger.count_unreported(ledger, bid, state)
            b["state"] = work_ledger.PR_MERGED if state == "merged" else work_ledger.PR_CLOSED
            for tid in b["tasks"]:
                task = ledger["tasks"][tid]
                if task["state"] == work_ledger.IN_PR:
                    task.update(state=work_ledger.MERGED) if state == "merged" else task.update(
                        state=work_ledger.STOPPED, reason=PR_CLOSED_REASON)
            if state == "closed":
                events.append(bundle_event(ledger, "pr_closed", bid, b))
        if state == "merged":
            continue
        for n in [n for n in b["before"] if n not in b.get("order_told", [])]:
            url = github.pr_url(cfg.repository, n)
            if github.pr_state(gh(["pr", "view", url, "--json", "state,isDraft,reviewDecision"])) == "merged":
                b["order_told"] = b.get("order_told", []) + [n]
                event = bundle_event(ledger, "order_broken", bid, b, before=url)
                events.append(dict(event, id=f"order_broken:{bid}:{n}"))
    return events


def closed_targets(ledger):
    """Once per goal PR, the goals whose PR closed without merging while tasks of theirs wait to be bundled."""
    events = []
    for n, target in sorted(ledger["targets"].items()):
        goal = work_ledger.pr_goal(n)
        tasks = sorted(t for t, task in ledger["tasks"].items()
                       if task["state"] == work_ledger.OPEN and (task.get("goal") or {}).get("key") == goal)
        if target["state"] != "closed" or target.get("told_closed") or not tasks:
            continue
        target["told_closed"] = True
        tickets = sorted({ledger["tasks"][t]["ticket"] for t in tasks})
        events.append({"id": f"target_closed:{goal}", "kind": "target_closed", "goal": goal, "pr": target["url"],
                       "ticket": tickets[0], "tickets": tickets, "item": ledger["tickets"][tickets[0]].get("item"),
                       "tasks": tasks})
    return events


def worker_record(bid, b):
    """The bundle as worker_runs reads a record. Its run names one start among all bundles, whose own runs count 1, 2, ..."""
    return dict(b, run=f"{bid}/{b['run']}")


def check_workers(cfg, ledger, now):
    """Asks Orca about the workers, and gives up the run of each running bundle whose worker is gone, or that got none in
    worker_runs.START_LIMIT. A worker Orca says nothing clear about counts as alive, because a second one would do the same
    work. Before the run of an issue from GitHub is given up, its bundle gets the PR that GitHub has from its branch,
    because the worker may have opened one and not reported it. Returns (an event for each bundle with tasks that stopped
    at the limit of tries, a line for each run)."""
    now, events, given_up = datetime.datetime.fromisoformat(now), [], []
    running = work_ledger.bundles(ledger, (work_ledger.RUNNING,))
    answers = worker_runs.ask_orca([worker_record(bid, b) for bid, b in running], now)
    for bid, b in running:
        record, why = worker_runs.check(worker_record(bid, b), answers, now, no_answer_limit=None)
        b.update(record, run=b["run"])
        if why is None:
            continue
        run, dispatch = b["run"], b["dispatch"]
        if work_ledger.issue_of(ledger, b):
            try:
                pr = own_work.pr_from(cfg.repository, b["branch"])
            except github.GhError as e:
                raise Stop("github", str(e)) from None
            if pr:
                work_ledger.take_up_pr(ledger, bid, pr)
        given_up.append(f"given up: run {run} of {bid}: {why}")
        stopped = work_ledger.give_up_run(ledger, bid, why)
        if stopped:
            tickets = sorted({ledger["tasks"][t]["ticket"] for t in stopped})
            events.append(bundle_event(ledger, "worker_lost", bid, b, id=f"worker_lost:{bid}:{run}", tasks=stopped,
                                       ticket=tickets[0], tickets=tickets,
                                       item=ledger["tickets"][tickets[0]].get("item"), dispatch=dispatch, why=why))
    return events, given_up


def age(path):
    try:
        return time.time() - os.path.getmtime(path)
    except FileNotFoundError:
        return None


def busy(state):
    """True while a run holds processing.json or is about to claim pending.json. The agent of an older processing.json is
    dead, and `untold` tells its changes and events again."""
    processing = age(state.processing)
    if processing is not None:
        return processing < BUSY_PROCESSING_SECONDS
    pending = age(state.pending)
    return pending is not None and pending < BUSY_PENDING_SECONDS


def overtaken(state, saved):
    """Whether an agent or another precheck went on from the ledger `saved` while this run read Notion and GitHub. What
    this run found is then about an old ledger. It is dropped as a whole, and a later run finds it again."""
    if not busy(state) and work_ledger.read_ledger(state) == saved:
        return False
    print("busy: the state changed while this run read; a later run reads again")
    return True


def needs(task):
    """What the agent still owes a task before it can be bundled: a label, a goal, or both."""
    out = ["label"] if task["state"] == work_ledger.UNLABELED else []
    if (task["kind"] == work_ledger.ISSUE and task["state"] in (work_ledger.UNLABELED, work_ledger.OPEN)
            and not task.get("goal") and not task.get("goal_question")):
        out.append("target")
    return out


def triage_view(ledger):
    """[{ticket, tasks}] of the tickets that have tasks needing a label or a goal. An issue task carries the
    candidate goal PRs the precheck found, and the worker's reason when it sent the task back."""
    out = {}
    for tid, task in sorted(ledger["tasks"].items()):
        owed = needs(task)
        if owed and ledger["tickets"][task["ticket"]].get("active"):
            entry = {"id": tid, "kind": task["kind"], "ref": task["ref"], "title": task["title"], "needs": owed}
            if task["kind"] == work_ledger.ISSUE:
                entry.update(candidates=task.get("candidates") or [], retarget=task.get("retarget"))
            out.setdefault(task["ticket"], []).append(entry)
    return [{"ticket": dict(ledger["tickets"][t], id=t), "tasks": tasks} for t, tasks in sorted(out.items())]


def idle_view(ledger):
    """[{ticket, item, tasks}] of the tasks that stopped because no worker touched them, until the owner was asked. An
    issue from GitHub that stopped at any limit is there too, with why, and its last PR."""
    out = {}
    for tid, task in sorted(ledger["tasks"].items()):
        if work_ledger.stopped_idle(task) and not task["idle_told"]:
            out.setdefault(task["ticket"], []).append(tid)
    return [dict({"ticket": t, "item": ledger["tickets"][t].get("item"), "tasks": tasks}, **issue_stop(ledger, t))
            for t, tasks in sorted(out.items())]


def issue_stop(ledger, ticket):
    task = ledger["tasks"].get(ticket)
    if task is None:
        return {}
    prs = [b["pr"]["url"] for b in ledger["bundles"].values() if b["goal"] == ticket and b["pr"]]
    return {"why": task["reason"], "pr": max(prs, key=github.pr_number, default=None)}


def untold(state, key, fresh):
    """The changed or events entries for the next agent, oldest first: those in processing.json that a dead agent did not
    acknowledge, those of the pending.json this run replaces that no run claimed, and this run's new ones. A ticket that
    changed again has an entry for each change, because a new one does not hold the reason of the one before. A precheck
    that died after it wrote pending.json left the dead agent's entries in both files, and they are told once."""
    dead = [e for e in (state_files.read_json(state.processing) or {}).get(key, []) if not e.get("told")]
    unclaimed = (state_files.read_json(state.pending) or {}).get(key, [])
    return [e for e in dead if e not in unclaimed] + unclaimed + fresh


def check_source(cfg, saved):
    """Stops a bot whose config names another source than the one its ledger is from, also when it took nothing yet."""
    if saved["source"] is None:
        raise Stop("config", 'state.json does not say which source this bot takes its work from; set "source": "github" or '
                             '"source": "notion" at its top level, whichever the bot has used until now')
    from_github = cfg.source == aerosmith.GITHUB
    if saved["source"] != cfg.source or any(work_ledger.is_issue_ticket(tid) != from_github for tid in saved["tickets"]):
        raise Stop("config", f"state.json is for work from another source than {cfg.source}; use a new bot for it")


def baseline(home, cfg, state, saved, edited, now):
    ledger = copy.deepcopy(saved) or work_ledger.empty_ledger(cfg.source)
    count = notion_source.record_baseline(home, cfg, ledger, edited, now)
    with state_writer.locked(state) as writer:
        if overtaken(state, saved):
            return 1
        writer.write_ledger(ledger)
    print(f"baseline: recorded {count} tickets; only tickets and issues that appear from now on are worked")
    return 0


def run(home, cfg, state, take_baseline=False, agent=None):
    """Returns 0 or 1, or raises Stop."""
    worker_launch = {}
    if not take_baseline:
        try:
            worker_launch = aerosmith.resolve_worker_launch(cfg, home, agent=agent)
        except aerosmith.ConfigError as e:
            raise Stop("config", str(e)) from None
    from_github = cfg.source == aerosmith.GITHUB
    if from_github:
        if take_baseline:
            raise Stop("config", "source: github takes no baseline; run `precheck.py` without --baseline")
        issue_source.check_sole_bot(home, cfg)
    else:
        key = None if take_baseline else notion_source.read_jev_key(cfg)
        edited = notion_source.check_connection(home, cfg)
    with state_writer.locked(state):
        saved = work_ledger.read_ledger(state)
        if saved is not None:
            check_source(cfg, saved)
        if saved is None and not take_baseline and not from_github:
            raise Stop("baseline", "no baseline yet; run `precheck.py --home <bot home> --baseline` first, so the "
                                   "tickets already there are not all picked at once")
        is_busy = busy(state)
    if is_busy:
        print("busy: a run is in progress or about to start")
        return 1
    now = state_files.now_iso()
    if take_baseline:
        return baseline(home, cfg, state, saved, edited, now)
    ledger = copy.deepcopy(saved) or work_ledger.empty_ledger(cfg.source)
    if from_github:
        changed = issue_source.take_in(cfg, ledger, now)
    else:
        bodies, added, changed = notion_source.take_in(home, cfg, ledger, edited, now)
    lost, given_up = check_workers(cfg, ledger, now)  # before check_issues and check_prs, which settle what it leaves
    make_bot_issues_repairs(ledger, now)
    leave_queue(ledger)
    check_issues(cfg, ledger)
    refresh_targets(cfg, ledger)
    events = lost + check_prs(cfg, ledger)
    try:
        issue_rounds.open_returned(cfg, ledger, now)
        issue_rounds.stop_repeated(ledger, now)
    except github.GhError as e:
        raise Stop("github", str(e)) from None
    events += closed_targets(ledger)
    if not from_github:
        notion_source.label_body_tasks(home, cfg, key, ledger, added, bodies)

    triage, idle = triage_view(ledger), idle_view(ledger)
    route = [p["goal"] for p in routing.route_plans(cfg, ledger) if p["to"] not in routing.QUIET_ROUTES]
    running = len(work_ledger.bundles(ledger, (work_ledger.RUNNING,)))
    queued = len(work_ledger.bundles(ledger, (work_ledger.QUEUED,)))
    startable = min(len(routing.startable_bundles(ledger)), max(0, cfg.max_parallel_workers - running))
    if startable:
        gate = machine_gate.ask_for_worker(machine_gate.RESERVE, cfg.state_dir, idle=not running)
        if not (gate.start or gate.soon):  # state.py next waits until it is its turn
            print(f"{queued} queued bundles stay in the queue: {gate}")
            startable = 0
    labels = [{"name": lab.name, "description": lab.description, "action": lab.action} for lab in cfg.labels]
    with state_writer.locked(state) as writer:
        if overtaken(state, saved):
            return 1
        changed = untold(state, "changed", changed)
        events = untold(state, "events", events)
        wakes = bool(triage or route or changed or events or idle or startable)
        writer.write_ledger(ledger)
        writer.write_pending({
            "generated_at": now, "triage": triage, "route": route, "changed": changed, "events": events,
            "idle": idle, "labels": labels,
            "workers": {"running": running, "queued": queued, "max": cfg.max_parallel_workers, "startable": startable},
            **worker_launch} if wakes else None)
        writer.write_processing(None)  # after pending.json, which has its changes and events now
    for line in given_up:
        print(line)
    if not wakes:
        print("nothing to do")
        return 1
    print(f"pending: {sum(len(t['tasks']) for t in triage)} tasks to triage, {len(route)} goals to route, "
          f"{len(changed)} changed, {len(events)} events, {len(idle)} tickets with idle tasks, "
          f"{startable} bundles to start -> {state.pending}")
    return 0


def record_stop(state, stop):
    """The since names the stop, so it is exact enough that no two stops share it. A stop for the same reason as the one
    there is that stop, and keeps its since."""
    with state_writer.locked(state) as writer:
        previous = state_files.read_json(state.stop) or {}
        same = previous.get("code") == stop.code and previous.get("message") == stop.message
        writer.write_stop({"code": stop.code, "kind": stop.kind, "message": stop.message,
                           "since": previous["since"] if same else state_files.now_iso("microseconds"),
                           "reported": bool(previous.get("reported")) if same else False})


def stopped_since(state):
    try:
        return (state_files.read_json(state.stop) or {}).get("since")
    except ValueError:  # no JSON, which a good run clears too
        return None


def main(argv):
    try:
        return run_and_record(argv)
    except state_writer.LockBusy as e:
        print(f"busy: {e}")
        return 1


def run_and_record(argv):
    """The exit code of the run. Its Stop is in stop.json, which goes away with the next run that has none, unless
    another precheck stopped for another reason after that run started. When the stop there at the start came back
    meanwhile, it goes away too, and is told again when a later run stops for it."""
    home, rest = aerosmith.home_arg(argv)
    agent, rest = aerosmith.agent_arg(rest)
    take_baseline = rest == ["--baseline"]
    if rest and not take_baseline:
        return aerosmith.usage_exit("usage: precheck.py [--home DIR] [--baseline] [--agent ID]")
    state = state_files.State(os.path.join(home, aerosmith.DEFAULT_STATE_DIR))
    try:
        try:
            cfg = aerosmith.load_config(home)
        except aerosmith.ConfigError as e:
            raise Stop("config", str(e)) from None
        state = state_files.State(cfg.state_dir)
        over = stopped_since(state)
        code = run(home, cfg, state, take_baseline, agent=agent)
    except Stop as e:
        line = f"stopped ({e.code} {e.kind}): {e.message}"
        print(line)
        print(line, file=sys.stderr)
        record_stop(state, e)
        return e.code
    try:
        with state_writer.locked(state) as writer:
            if stopped_since(state) == over:
                writer.write_stop(None)
    except state_writer.LockBusy as e:  # pending.json is saved, and must wake the agent
        print(f"stop.json stays as it is: {e}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
