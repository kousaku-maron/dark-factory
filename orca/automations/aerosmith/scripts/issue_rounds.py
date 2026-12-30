"""When an issue that aerosmith took from GitHub comes back for one more PR, and when it stops and the owner is asked
instead. Python standard library only.
"""
import datetime

import github
import issue_trust
import issues
import routing
import work_ledger

# An issue that came back this many times stops, and the owner is asked.
MAX_RETURNED = 2
# So does an issue of a bot when this many PRs were opened in TITLE_DAYS for issues with its title. CI opens a new issue
# each time a flaky test fails, because it closes the old one when the test passes.
MAX_TITLE_PRS, TITLE_DAYS = 2, datetime.timedelta(days=7)
NEW_COMMENT = datetime.timedelta(minutes=5)


def open_returned(cfg, ledger, now):
    """Opens the merged and closed issues that came back, or stops them at the limit. A closed one came back when it is
    open. A merged one that is only still open waits: its bot may not have looked at the fix yet."""
    settled = [tid for tid, task in sorted(ledger["tasks"].items()) if work_ledger.is_from_github(tid, task)
               and task["state"] in (work_ledger.MERGED, work_ledger.CLOSED) and ledger["tickets"][tid].get("active")]
    if not settled:
        return
    reader = issues.Repository(cfg.repository)
    open_now = {i["number"] for i in reader.open_issues()}
    for tid in settled:
        task, number = ledger["tasks"][tid], int(tid.rsplit("#", 1)[1])
        if number not in open_now:
            continue
        if task["state"] == work_ledger.MERGED:
            pr = ledger["bundles"][task["bundle"]]["pr"]["url"]
            merged_at = _time(github.gh_json(["pr", "view", pr, "--json", "mergedAt"])["mergedAt"])
            if not _came_back(reader, number, task, merged_at, _time(now)):
                continue
        returned = task.get("returned", 0) + 1
        work_ledger.open_again(ledger, tid)
        task["returned"] = returned
        if returned >= MAX_RETURNED:
            work_ledger.stop_and_ask(task, f"it came back {returned} times after it was fixed or closed")


def _came_back(reader, number, task, merged_at, now):
    """Whether after the merge somebody opened the issue again, or the bot that opened it commented on it. A bot that sees
    the fix closes the issue, so its comment on an open one means that the fix did not work. It may comment right before it
    closes the issue, so a new comment waits for the next precheck."""
    if any(_time(at) > merged_at for at in reader.reopened(number)):
        return True
    if not work_ledger.is_bot_issue(task):
        return False
    bot = issue_trust.actor_name(reader.issue(number, f"author {issue_trust.ACTOR}")["author"])
    return any(merged_at < _time(c["createdAt"]) < now - NEW_COMMENT and issue_trust.actor_name(c["author"]) == bot
               for c in reader.comment_heads(number))


def stop_repeated(ledger, now):
    """Stops the issues that would get one PR too many for their title. While a PR for the title is open they wait, because
    it may fix them too."""
    for tid, task in sorted(ledger["tasks"].items()):
        if (not work_ledger.is_from_github(tid, task) or not work_ledger.is_bot_issue(task)
                or not _would_get_a_pr(ledger, tid, task) or routing.title_is_busy(ledger, tid)):
            continue
        same = [t for t, other in ledger["tasks"].items() if work_ledger.same_bot_title(task, other)]
        prs = sorted({(routing.pr_number(b), b["pr"]["url"]) for b in ledger["bundles"].values()
                      if b["goal"] in same and b["pr"]}, reverse=True)
        if len(prs) < MAX_TITLE_PRS:
            continue
        since = max([_time(now) - TITLE_DAYS] + [_time(ledger["tasks"][t]["asked_until"]) for t in same
                                                 if ledger["tasks"][t].get("asked_until")])
        # PR numbers go up with time, so when the MAX_TITLE_PRS-th newest PR is recent enough, the newer ones are too.
        if _time(github.gh_json(["pr", "view", prs[MAX_TITLE_PRS - 1][1], "--json", "createdAt"])["createdAt"]) <= since:
            continue
        why = f"{MAX_TITLE_PRS} PRs in {TITLE_DAYS.days} days were for issues with this title; the last: {prs[0][1]}"
        if task["state"] == work_ledger.BUNDLED:
            work_ledger.leave_queue(ledger, task["bundle"], why)
        work_ledger.stop_and_ask(task, why)


def _would_get_a_pr(ledger, tid, task):
    if not ledger["tickets"][tid].get("active"):
        return False
    if task["state"] == work_ledger.BUNDLED:
        b = ledger["bundles"][task["bundle"]]
        return b["state"] == work_ledger.QUEUED and not b["pr"]
    return task["state"] == work_ledger.OPEN and not any(
        b["pr"] for _, b in work_ledger.bundles(ledger, work_ledger.OPEN_BUNDLE_STATES, goal=tid))


def _time(text):
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
