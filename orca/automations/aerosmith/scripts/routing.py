"""Where `state.py route` sends the open tasks of a goal: to a new bundle, to one that waits, runs, or has its PR open,
or to the owner as a question. No I/O. Python standard library only.
"""
import aerosmith
import github
import work_ledger

# Where `state.py route` sends a goal's open tasks. AWAITING_TARGET holds a ticket's open tasks with no goal yet;
# TARGET_CLOSED holds a goal's tasks whose goal PR closed without merging, until the owner names another goal.
NEW, QUEUE, WORKER, REOPEN, ASK_OWNER, ASKED, WAIT, AWAITING_TARGET, TARGET_CLOSED = (
    "new", "queue", "worker", "reopen", "ask", "asked", "wait", "awaiting_target", "target_closed")
QUIET_ROUTES = (WAIT, ASKED, AWAITING_TARGET, TARGET_CLOSED)  # routes that need nothing done this run
MERGE, SEPARATE = "merge", "new"  # the owner's answers to an ask
OPEN_PR_STATES = aerosmith.MERGE_STATES


def merge_question(ledger, goal):
    """The goal's question to the owner while the PR it is about can still take tasks; else None. A question
    about a bundle's PR holds while that bundle is open; one about the goal PR before any bundle
    holds while the goal PR is open."""
    q = ledger["questions"].get(goal)
    if not q:
        return None
    if q.get("bundle"):
        return q if ledger["bundles"].get(q["bundle"], {}).get("state") in work_ledger.OPEN_BUNDLE_STATES else None
    target = ledger["targets"].get(str(work_ledger.goal_pr(goal)), {})
    return q if target.get("state") in OPEN_PR_STATES else None


def goal_base(ledger, goal):
    """The base of a new PR for the goal: the branch a merged goal PR landed on, the head of an open one, or None
    (the repository's default branch) for any other goal."""
    target = ledger["targets"].get(str(work_ledger.goal_pr(goal)))
    if target is None:
        return None
    return target.get("landing") if target["state"] == "merged" else target.get("head")


def open_tasks(ledger, goal):
    """The goal's open tasks whose ticket is still one to work on."""
    return sorted(t for t, task in ledger["tasks"].items()
                  if task["state"] == work_ledger.OPEN and (task.get("goal") or {}).get("key") == goal
                  and ledger["tickets"].get(task["ticket"], {}).get("active"))


def route_plan(cfg, ledger, goal):
    """{"to", "goal", "tasks", "bundle"?, "pr"?, "pr_state"?, "own"?, "mode"?, "base"?} for the goal's open tasks.

    - A queued bundle of the goal: join it, unless the owner was asked about it while a worker that is gone had it. Then
      it is as with a bundle whose worker runs.
    - No open bundle: a new one. For a pr#N goal, a merged goal PR gives a new PR on the branch it landed on; an
      open one is joined like an open PR (below), as a join_target bundle; a closed one holds the tasks.
    - A bundle whose worker runs or whose PR is open: join it (worker: hand the tasks to the running worker;
      reopen: queue the bundle again on the same PR) when the goal is a repair, when the owner answered merge, or
      when cfg.merge says auto for its PR's state and the PR is the owner's; ask the owner otherwise, until ack-ask
      says that they were asked. The answer new makes a new bundle beside it. While the bundle runs with no worker
      recorded, or with one that Orca says has ended, the tasks it would take wait."""
    tasks = open_tasks(ledger, goal)
    plan = {"goal": goal, "tasks": tasks}
    if not tasks:
        return dict(plan, to=WAIT)
    open_bundles = work_ledger.bundles(ledger, work_ledger.OPEN_BUNDLE_STATES, goal=goal)
    queued = [bid for bid, b in open_bundles if b["state"] == work_ledger.QUEUED]
    q = merge_question(ledger, goal)
    if queued and (q or {}).get("bundle") != queued[0]:
        return dict(plan, to=QUEUE, bundle=queued[0])
    number = work_ledger.goal_pr(goal)
    target = ledger["targets"].get(str(number)) if number else None
    if open_bundles:
        bid = queued[0] if queued else open_bundles[-1][0]
        b = ledger["bundles"][bid]
        pr_state = (b.get("pr") or {}).get("state") or "draft"
        own = b["mode"] == work_ledger.NEW_PR or bool((target or {}).get("own"))
        plan.update(bundle=bid, pr=(b.get("pr") or {}).get("url"), pr_state=pr_state, own=own)
        at_work = b["dispatch"] and not b.get("ended_at")
        join = {work_ledger.PR_OPEN: REOPEN, work_ledger.QUEUED: QUEUE}.get(b["state"], WORKER if at_work else WAIT)
        answer = q.get("answer") if q and q.get("bundle") == bid else None
        asked = bool(q and q.get("bundle") == bid and q["asked_at"])
    elif number is None:
        return dict(plan, to=NEW, mode=work_ledger.NEW_PR, base=None)
    elif target is None:
        return dict(plan, to=WAIT)
    elif target["state"] == "closed":
        return dict(plan, to=TARGET_CLOSED, pr=target["url"])
    elif target["state"] == "merged":
        return dict(plan, to=NEW, mode=work_ledger.NEW_PR, base=target.get("landing"))
    else:
        plan.update(pr=target["url"], pr_state=target["state"], own=bool(target.get("own")))
        join = NEW
        answer = q.get("answer") if q and not q.get("bundle") else None
        asked = bool(q and not q.get("bundle") and q["asked_at"])
    if answer == SEPARATE:
        return dict(plan, to=NEW, mode=work_ledger.NEW_PR, base=goal_base(ledger, goal), bundle=None)
    if (answer == MERGE or work_ledger.is_repair_goal(ledger, goal)
            or (plan["own"] and cfg.merge.get(plan["pr_state"], aerosmith.ASK) == aerosmith.AUTO)):
        if join == NEW:
            return dict(plan, to=NEW, mode=work_ledger.JOIN_TARGET, base=target.get("base"))
        return dict(plan, to=join)
    return dict(plan, to=ASKED if asked else ASK_OWNER)


def awaiting_target(ledger):
    """[{"to": awaiting_target, "ticket", "tasks"}] of the active tickets' open tasks with no goal yet."""
    out = {}
    for tid, task in sorted(ledger["tasks"].items()):
        if (task["state"] == work_ledger.OPEN and not task.get("goal")
                and ledger["tickets"].get(task["ticket"], {}).get("active")):
            out.setdefault(task["ticket"], []).append(tid)
    return [{"to": AWAITING_TARGET, "ticket": t, "tasks": tasks} for t, tasks in sorted(out.items())]


def route_plans(cfg, ledger):
    """The plan of every goal with open tasks, then the tickets whose open tasks wait for a goal."""
    goals = sorted({task["goal"]["key"] for task in ledger["tasks"].values()
                    if task["state"] == work_ledger.OPEN and task.get("goal")})
    plans = [route_plan(cfg, ledger, g) for g in goals]
    return [p for p in plans if p["tasks"]] + awaiting_target(ledger)


def startable_bundles(ledger, first=()):
    """The queued bundles that can start, in the order they start: those with an id in `first`, then the others, each
    oldest first. Without those whose PR a running worker has: a repair's PR may also be the goal PR of a defect it
    caused, and two workers on one branch would push over each other. Nor one that would open a PR for a bot's issue
    while a bundle for another issue with its title is running or has its PR open: that PR may fix both."""
    busy = {pr_number(b) for _, b in work_ledger.bundles(ledger, (work_ledger.RUNNING,))} - {None}
    found = [(bid, b) for bid, b in work_ledger.bundles(ledger, (work_ledger.QUEUED,))
             if pr_number(b) not in busy and (b["pr"] or not title_is_busy(ledger, work_ledger.issue_of(ledger, b)))]
    return sorted(found, key=lambda kv: kv[0] not in first)


def title_is_busy(ledger, tid):
    """Whether a bundle for another issue of a bot, with the title of the issue tid, runs or has its PR open. The PR of an
    issue that closed or stopped does not count, because nobody goes on with it."""
    task = ledger["tasks"].get(tid, {})
    return any(work_ledger.same_bot_title(task, ledger["tasks"].get(b["goal"], {}))
               and (b["state"] == work_ledger.RUNNING
                    or b["pr"] and ledger["tasks"][b["goal"]]["state"] in work_ledger.LIVE_TASK_STATES)
               for _, b in work_ledger.bundles(ledger, work_ledger.OPEN_BUNDLE_STATES) if b["goal"] != tid)


def pr_number(bundle):
    return github.pr_number((bundle.get("pr") or {}).get("url"))
