"""precheck.py that takes in no issue, and leaves which ones are still to be worked on (`active`) as the test wrote it. It
only reads which issues are open, and when they were last opened again. Everything after that is the real precheck.
test_issue_source.py runs the whole one."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import issue_source  # noqa: E402
import issues  # noqa: E402
import precheck  # noqa: E402
import work_ledger  # noqa: E402


def _take_in(cfg, ledger, now, anew):
    reader = issues.Repository(cfg.repository)
    open_now = {work_ledger.issue_id(cfg.repository, i["number"]): i["number"] for i in reader.open_issues()}
    for tid in open_now.keys() & ledger["tasks"].keys():
        ledger["tasks"][tid]["reopened_at"] = issues.reopened_at(reader.issue(open_now[tid], issues.LAST_REOPENED))
    return [], frozenset(open_now)


issue_source._take_in = _take_in

if __name__ == "__main__":
    sys.exit(precheck.main(sys.argv[1:]))
