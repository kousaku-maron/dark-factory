"""When an issue that aerosmith took from GitHub comes back for one more PR, and when it stops and the owner is asked
instead. Python standard library only.
"""
import datetime

import github
import issues
import work_ledger

# An issue that came back this many times stops, and the owner is asked.
MAX_RETURNED = 2


def open_returned(cfg, ledger):
    """Opens the merged and closed issues that came back, or stops them at the limit. A closed one came back when it is
    open, and a merged one when somebody opened it again after the merge."""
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
            if not any(_time(at) > merged_at for at in reader.reopened(number)):
                continue
        returned = task.get("returned", 0) + 1
        work_ledger.open_again(ledger, tid)
        task["returned"] = returned
        if returned >= MAX_RETURNED:
            work_ledger.stop_and_ask(task, f"it came back {returned} times after it was fixed or closed")


def _time(text):
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
