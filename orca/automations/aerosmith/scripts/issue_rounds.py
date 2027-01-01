"""When an issue that aerosmith took from GitHub comes back for one more PR, and when it stops and the owner is asked
instead. Python standard library only.
"""
import datetime

import github
import work_ledger

# An issue that came back this many times stops, and the owner is asked.
MAX_RETURNED = 2


def open_returned(ledger, open_now):
    """Opens the merged and closed issues that came back, or stops them at the limit. A closed one came back when it is
    open, and a merged one when somebody opened it again after the merge. open_now are the ids of the open issues."""
    settled = [tid for tid, task in sorted(ledger["tasks"].items()) if work_ledger.is_from_github(tid, task)
               and task["state"] in (work_ledger.MERGED, work_ledger.CLOSED) and ledger["tickets"][tid].get("active")]
    for tid in settled:
        task = ledger["tasks"][tid]
        if tid not in open_now or task["state"] == work_ledger.MERGED and not _opened_after_merge(ledger, task):
            continue
        returned = task.get("returned", 0) + 1
        work_ledger.open_again(ledger, tid)
        task["returned"] = returned
        if returned >= MAX_RETURNED:
            work_ledger.stop_and_ask(task, f"it came back {returned} times after it was fixed or closed")


def _opened_after_merge(ledger, task):
    if not task.get("reopened_at"):
        return False
    pr = ledger["bundles"][task["bundle"]]["pr"]
    if "merged_at" not in pr:
        pr["merged_at"] = github.gh_json(["pr", "view", pr["url"], "--json", "mergedAt"])["mergedAt"]
    return _time(task["reopened_at"]) > _time(pr["merged_at"])


def _time(text):
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
