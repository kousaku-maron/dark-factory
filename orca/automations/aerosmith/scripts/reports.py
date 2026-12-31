"""What `state.py done` makes of a worker's report: the bundle and the tasks after it, the check of the PR's links, and the
comments on its fixes. Python standard library only.
"""
import json
import sys

import aerosmith
import github
import pr_links
import routing
import state_files
import work_ledger
import worker_runs  # aerosmith puts orca/lib on sys.path
from ledger_args import bundle_of, fail

# What a report makes of a task of its run is IN_PR, OPEN (for a later bundle), STOPPED, or RETARGET (open, no goal). A
# task the worker did not touch is LEFT (open) or, after MAX_UNTOUCHED such workers, IDLE (stopped).
LEFT, IDLE, RETARGET = "left", "idle", "retarget"
MUST_FIX, TRY_AGAIN = 3, 4  # the exit codes of a `done` that recorded the report and is not finished


def take_handed(ledger, bid, tids):
    """Puts the tasks that the bundle's worker was handed in the bundle. The owner's answer has done its work once no
    task of the goal is left for it."""
    work_ledger.join_bundle(ledger, bid, tids)
    goal = ledger["bundles"][bid]["goal"]
    if tids and not routing.open_tasks(ledger, goal):
        ledger["questions"].pop(goal, None)


def take_reported(ledger, bid, report):
    """Puts the tasks in the running bundle that its worker reports on and that are still open: the agent that handed
    them over died before ack_handoff."""
    tasks, goal = ledger["tasks"], ledger["bundles"][bid]["goal"]
    take_handed(ledger, bid, [t for t in sorted(report["handled"] | set(report["retarget"]))
                              if tasks.get(t, {}).get("state") == work_ledger.OPEN
                              and (tasks[t].get("goal") or {}).get("key") == goal])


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
    if (tid in report["retarget"] and task["kind"] == work_ledger.ISSUE and task["action"] != aerosmith.REPAIR
            and not work_ledger.is_from_github(tid, task)):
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
    ask = outcome == IDLE or outcome == work_ledger.STOPPED and work_ledger.is_from_github(tid, task)
    task.update(counts_after(outcome, *counts), bundle=bid, idle_told=False if ask else None)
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
    b.pop("unreported", None)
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
        take_reported(ledger, bid, report)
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
