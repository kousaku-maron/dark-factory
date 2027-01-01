"""The ledger, state.json: tickets, their tasks, and the bundles that hold the tasks of one goal, with the states of
each. Writes no file. Python standard library only.
"""
import re

import aerosmith
import state_files

# A ticket holds tasks; a bundle is the tasks of one goal that one worker settles in one PR.
# Task kinds: an issue of the configured repository (id OWNER/REPO#N), or the ticket's body (id <ticket>#body).
ISSUE, BODY = "issue", "body"
# A task's goal is the PR that caused it (key pr#N), or, with no such PR, its ticket (key: the ticket id). A body
# task's goal is its ticket; an issue task's goal stays None until the agent or the owner names one. A repair of
# either kind is its own goal (key: its id), so it gets a bundle and a PR of its own.
# Where a goal came from: the ticket (a body task), the precheck's candidates, the agent's inference, the owner, the
# label.
GOAL_SOURCES = (TICKET_SOURCE, CANDIDATES, INFERRED, OWNER_SOURCE, LABEL_SOURCE) = (
    "ticket", "candidates", "inferred", "owner", "label")
# How a bundle's worker settles it: add to the open goal PR itself, or open a new PR on `base`.
JOIN_TARGET, NEW_PR = "join_target", "new_pr"
# Task states. BASELINE, SKIPPED, and STOPPED are final, and so are MERGED and CLOSED, but for an issue from GitHub that
# came back (issue_rounds.py) or is stuck (is_stuck). retry opens a STOPPED task, or a stuck one, again.
BASELINE, UNLABELED, OPEN, BUNDLED, IN_PR, MERGED, SKIPPED, CLOSED, STOPPED = (
    "baseline", "unlabeled", "open", "bundled", "in_pr", "merged", "skipped", "closed", "stopped")
LIVE_TASK_STATES = (UNLABELED, OPEN, BUNDLED, IN_PR)
# A task's `bundle` is the last one it joined, also when the task is open again, so that a corrected report of an earlier
# bundle does not change it. None before the first, after open_again, and after its bundle left the queue.
# Bundle states. QUEUED, RUNNING, and PR_OPEN are open; the others are final.
QUEUED, RUNNING, PR_OPEN, PR_MERGED, PR_CLOSED, BUNDLE_STOPPED = (
    "queued", "running", "pr_open", "merged", "closed", "stopped")
OPEN_BUNDLE_STATES = (QUEUED, RUNNING, PR_OPEN)
# A task that this many workers worked on and did not finish stops instead of opening again. join_bundle counts each
# worker ahead in the task's `attempts`; uncount_unstarted and reports.counts_after take back one that did no work on it.
MAX_ATTEMPTS = 2
# So does a task that this many workers did not touch (`untouched`), so that a run that does nothing is not repeated
# without end. Once the task came too late for a worker, once a start went wrong; a third time needs the owner.
MAX_UNTOUCHED = 3
# So does an issue from GitHub for which this many starts got no worker (`unstarted`).
MAX_UNSTARTED = 3


def empty_ledger(source):
    """source: where the bot takes its work from, which never changes; tickets, tasks, and bundles; targets: the goal PRs
    as gh last read them, by number; questions: the owner's merge question per goal; refs: whether a number of the
    repository is a PR, as gh answered."""
    return {"source": source, "tickets": {}, "tasks": {}, "bundles": {}, "targets": {}, "questions": {}, "refs": {}}


def read_ledger(state):
    """state.json, or None before the baseline. Its `source` is None when the file names none."""
    data = state_files.read_json(state.ledger)
    return None if data is None else dict(empty_ledger(None), **data)


def bundles(ledger, states, ticket=None, goal=None):
    """[(id, bundle)] in one of `states` (holding a task of `ticket`, of `goal`, when given), oldest queued first."""
    found = [(bid, b) for bid, b in ledger["bundles"].items()
             if b["state"] in states and (ticket is None or ticket in b["tickets"])
             and (goal is None or b["goal"] == goal)]
    return sorted(found, key=lambda kv: kv[1]["seq"])


def pr_goal(number):
    return f"pr#{int(number)}"


def goal_pr(goal):
    """The PR number of a pr#N goal, or None for any other goal."""
    m = re.fullmatch(r"pr#(\d+)", goal or "")
    return int(m.group(1)) if m else None


def lead_ticket(bundle):
    """The ticket whose item a bundle's worker reports to: the first ticket a task of the bundle came from."""
    return bundle["tickets"][0]


def body_task_id(ticket_id):
    return f"{ticket_id}#body"


def add_task(ledger, task_id, ticket_id, kind, ref, title, state, now):
    goal = ({"key": ticket_id, "source": TICKET_SOURCE, "evidence": "the ticket's body", "at": now}
            if kind == BODY else None)
    ledger["tasks"][task_id] = {"ticket": ticket_id, "kind": kind, "ref": ref, "title": title, "label": None,
                                "action": None, "state": state, "bundle": None, "added_at": now, "reason": None,
                                "goal": goal, "before": [], "candidates": [], "goal_question": None,
                                "retarget": None}


def issue_id(repository, number):
    return f"{repository}#{number}".lower()


def is_issue_ticket(ticket_id):
    """Whether the ticket is an issue from GitHub, OWNER/REPO#N, and not a page of Notion."""
    return "#" in ticket_id


def add_issue(ledger, tid, url, title, by_bot, now):
    """Takes in an issue from GitHub: a ticket, that ticket's one task, and the goal of that task."""
    ledger["tickets"][tid] = {"url": url, "title": title, "origin": "new", "item": None, "active": True}
    add_task(ledger, tid, tid, ISSUE, url, title, UNLABELED, now)
    ledger["tasks"][tid]["goal"] = {"key": tid, "source": TICKET_SOURCE, "evidence": "the issue is its own goal", "at": now}
    if by_bot:
        ledger["tasks"][tid]["opened_by_bot"] = True


def is_from_github(tid, task):
    """Whether aerosmith took the issue from GitHub itself, and not from a ticket that names it. Such an issue is its own
    ticket, that ticket's only task, and the goal of that task, all with the id OWNER/REPO#N."""
    return task["ticket"] == tid


def is_put_aside(ledger, tid):
    """Whether the bot only recorded the task or stopped it, so that nothing goes on with it by itself."""
    return ledger["tasks"].get(tid, {}).get("state") in (SKIPPED, STOPPED)


def issue_of(ledger, bundle):
    """The id of the issue from GitHub that the bundle is for, or None for a bundle of tickets."""
    goal = bundle["goal"]
    return goal if goal in ledger["tasks"] and is_from_github(goal, ledger["tasks"][goal]) else None


def is_bot_issue(task):
    """Whether a bot, such as CI, opened the task's issue. That bot closes it once it sees the fix, so no PR may."""
    return task.get("opened_by_bot", False)


def same_bot_title(task, other):
    """Whether both are issues that a bot opened under one title, as CI does each time the same check fails."""
    return is_bot_issue(task) and is_bot_issue(other) and task["title"] == other["title"]


def give_label(task, tid, lab, now):
    """Labels an unlabeled task."""
    if lab.action == aerosmith.REPAIR or is_bot_issue(task):
        open_repair(task, tid, now, lab.name)
    else:
        task.update(label=lab.name, action=lab.action, state=SKIPPED if lab.action == aerosmith.SKIP else OPEN)


def open_repair(task, tid, now, label=None):
    """Opens an unlabeled task as a repair: its own goal, in place of one named before, with no deadline."""
    task.update(label=label, action=aerosmith.REPAIR, state=OPEN, goal_question=None, before=[],
                goal={"key": tid, "source": LABEL_SOURCE, "evidence": "a repair is its own goal", "at": now})


def is_repair_goal(ledger, goal):
    return ledger["tasks"].get(goal, {}).get("action") == aerosmith.REPAIR


def new_bundle(ledger, goal, task_ids, now, mode=NEW_PR, base=None, pr=None):
    """Puts the tasks in a new queued bundle <goal>-b<n>; returns its id. A join_target bundle starts with the
    goal PR as its PR; a new_pr bundle's worker opens one on `base` (None: the repository's default branch)."""
    n = 1 + sum(1 for b in ledger["bundles"].values() if b["goal"] == goal)
    seq = 1 + max((b["seq"] for b in ledger["bundles"].values()), default=0)
    bid = f"{goal}-b{n}"
    ledger["bundles"][bid] = {"goal": goal, "tickets": [], "tasks": [], "mode": mode, "base": base, "before": [],
                              "state": QUEUED, "seq": seq, "run": 1, "dispatch": None, "pr": pr,
                              "appended_runs": [], "queued_at": now}
    join_bundle(ledger, bid, task_ids)
    return bid


def take_up_pr(ledger, bid, pr):
    """Gives a running bundle the PR that its worker worked on and did not report."""
    b = ledger["bundles"][bid]
    b.update(pr=pr, unreported=True)
    if pr["state"] in ("merged", "closed"):
        count_unreported(ledger, bid, pr["state"])


def count_unreported(ledger, bid, state):
    """Settles the issue from GitHub of a bundle whose PR merged or closed, when its last worker did not report on that PR.
    Nobody knows how far that worker got, so the issue counts as in the PR, and gets no second one now. After a merge this
    leaves a person's issue alone: `Closes` closed it, or a part of it is left for another PR."""
    b = ledger["bundles"][bid]
    tid = issue_of(ledger, b)
    if tid is None or not b.get("unreported") or state == "merged" and not is_bot_issue(ledger["tasks"][tid]):
        return
    task = ledger["tasks"][tid]
    if task["state"] == OPEN or (task["state"], task["bundle"]) == (BUNDLED, bid):
        task.update(state=IN_PR, bundle=bid)
        b["tasks"] = [tid]


def leave_queue(ledger, bid, reason):
    """Takes a queued bundle out of the queue and opens its tasks. One that has a PR of its own goes on following it."""
    b, tasks = ledger["bundles"][bid], ledger["tasks"]
    uncount_unstarted(ledger, b)
    waiting = [t for t in b["tasks"] if tasks[t]["state"] == BUNDLED]
    for tid in waiting:
        tasks[tid].update(state=OPEN, bundle=None)
    if b["pr"] and b["mode"] == NEW_PR:
        b["tasks"] = [t for t in b["tasks"] if t not in waiting]
        b.update(state=PR_OPEN)
    else:
        b.update(state=BUNDLE_STOPPED, reason=reason)


def give_up_run(ledger, bid, why):
    """Ends the run of a running bundle whose worker is gone, or that got none, for `why`, and returns the tasks of
    tickets that stopped for it: those that this recorded worker was the MAX_ATTEMPTS-th not to finish. An issue from
    GitHub stops there and at the MAX_UNSTARTED-th start that got no worker, and stop_and_ask sees to it. The others wait
    with the bundle for its next run. But when the bundle has a PR they open again, because that PR may have landed or
    closed, and the owner may want them in another one. A task whose ticket is no longer one to work on opens again
    too. The next run is only for the tickets of the tasks that wait, so that it does not report to one that stopped."""
    b, tasks = ledger["bundles"][bid], ledger["tasks"]
    uncount_unstarted(ledger, b)
    issue = issue_of(ledger, b)
    if issue and not b["dispatch"]:
        tasks[issue]["unstarted"] = tasks[issue].get("unstarted", 0) + 1
    stopped, waiting, opened = [], [], []
    for tid in [t for t in b["tasks"] if tasks[t]["state"] == BUNDLED]:
        task = tasks[tid]
        if b["dispatch"] and task["attempts"] >= MAX_ATTEMPTS:
            reason = f"{task['attempts']} workers did not finish it; the last: {why}"
            if issue:
                stop_and_ask(task, reason)
            else:
                stopped.append(tid)
                task.update(state=STOPPED, reason=reason)
        elif task.get("unstarted", 0) >= MAX_UNSTARTED:
            stop_and_ask(task, f"{task['unstarted']} starts got no worker; the last: {why}")
        elif b["pr"] or not ledger["tickets"][task["ticket"]].get("active"):
            opened.append(tid)
            task.update(state=OPEN)
        else:
            waiting.append(tid)
    b["tasks"] = [t for t in b["tasks"] if t not in opened]
    if b["pr"] and issue_of(ledger, b):
        b["unreported"] = True
    if waiting:
        join_bundle(ledger, bid, waiting)
        b["tickets"] = [t for t in b["tickets"] if t in {tasks[tid]["ticket"] for tid in waiting}]
        b.update(state=QUEUED, run=b["run"] + 1, dispatch=None)
    elif b["pr"]:
        b.update(state=PR_OPEN, dispatch=None)
    else:
        b.update(state=BUNDLE_STOPPED, reason=why, dispatch=None)
    return stopped


def uncount_unstarted(ledger, bundle):
    """Before a bundle ends: takes back the count of its tasks that no worker got, because none is recorded."""
    for tid in bundle["tasks"]:
        if ledger["tasks"][tid]["state"] == BUNDLED and not bundle["dispatch"]:
            ledger["tasks"][tid]["attempts"] -= 1


def stop_and_ask(task, why):
    """Stops an issue from GitHub at a limit. The precheck tells the agent of it until the owner was asked."""
    task.update(state=STOPPED, reason=why, idle_told=False)


def stopped_idle(task):
    """Whether the owner is asked about the stopped task: MAX_UNTOUCHED workers did no work on it, or it is an issue from
    GitHub that stopped at any limit. `idle_told` says whether they were asked already, and is None in any other task."""
    return task["state"] == STOPPED and task.get("idle_told") is not None


def stopped_untold(task):
    """Whether the task stopped and nobody asks the owner about it, though its label is one to work on."""
    return task["state"] == STOPPED and task.get("idle_told") is None and task["action"] != aerosmith.SKIP


def is_stuck(ledger, tid):
    """Whether the task is an issue from GitHub that is still one to work on, and with which nothing goes on though nobody
    told the owner so: it stopped, or the PR that merged fixed only a part of it. The bot of an issue closes it itself."""
    task = ledger["tasks"][tid]
    return is_from_github(tid, task) and ledger["tickets"][tid]["active"] and (
        stopped_untold(task) or task["state"] == MERGED and not is_bot_issue(task))


def leave_bundle(ledger, tid):
    """Takes a stopped task off the bundle it stopped in. What happens to that bundle no longer changes the task."""
    task = ledger["tasks"][tid]
    b = ledger["bundles"].get(task["bundle"])
    if b:
        b["tasks"] = [t for t in b["tasks"] if t != tid]
    task["bundle"] = None


def open_again(ledger, tid):
    """Opens a task that had ended. For an issue from GitHub, its earlier workers and starts no longer count."""
    leave_bundle(ledger, tid)
    task = ledger["tasks"][tid]
    task.update(state=OPEN if task.get("action") else UNLABELED, reason=None, untouched=0, idle_told=None)
    if is_from_github(tid, task):
        task.update(attempts=0, unstarted=0)


def retry(ledger, tid, now):
    """Opens a stopped or stuck task again because the owner asked. What came before no longer counts for an issue from
    GitHub. now has microseconds there, because asked_until tells two stops for the same reason apart."""
    open_again(ledger, tid)
    task = ledger["tasks"][tid]
    if is_from_github(tid, task):
        task.update(returned=0, asked_until=now)


def join_bundle(ledger, bid, task_ids):
    b = ledger["bundles"][bid]
    for tid in task_ids:
        task = ledger["tasks"][tid]
        task.update(state=BUNDLED, bundle=bid, attempts=task.get("attempts", 0) + 1)
        if tid not in b["tasks"]:
            b["tasks"].append(tid)
        if task["ticket"] not in b["tickets"]:
            b["tickets"].append(task["ticket"])
        b["before"] = sorted(set(b["before"]) | set(task.get("before") or []))
