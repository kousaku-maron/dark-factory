"""Which issues `jobs.py scan` reads in full, and that what it goes by is never older than it may be. The real scripts run
against the fake gh."""
import copy
import datetime
import json
import os
import unittest

from github_home import ONE, branch, github_config
from test_aerosmith import REPO, key, pr
from test_issue_source import CI, OWNER, Repository
from test_jobs import Factory, label, repair

import jobs
import survey

TOOL = "example-org/tool"
ELSEWHERE = pr(7).replace(REPO, TOOL)
TEAMMATE = {"author": "teammate", "headRepository": TOOL}
LABEL = label("issue-1")


class Reads(Factory, Repository):
    """Issue 1 is there, and a scan took it in."""
    CONFIG = github_config(issues={"authors": ['"@me"', '"teammate"', '"github-actions[bot]"']})

    def setUp(self):
        super().setUp()
        self.write_config(self.CONFIG)
        self.open_issue()
        self.assertEqual(self.states(), {LABEL: "ready"})

    def gh_calls(self):
        """The gh calls of one scan."""
        before = self.logged()
        self.scan()
        return self.logged()[len(before):]

    def logged(self):
        with open(self.gh_log, encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    def in_full(self):
        """The numbers of the issues that one scan reads in full."""
        return sorted(int(arg.partition("=")[2]) for call in self.gh_calls() if "assignedActors" in " ".join(call)
                      for arg in call if arg.startswith("number="))

    def minutes_pass(self, minutes):
        ledger = self.ledger()
        for read in ledger["issue_reads"].values():
            at = datetime.datetime.fromisoformat(read["read_at"]) - datetime.timedelta(minutes=minutes)
            read["read_at"] = at.isoformat()
        self.save("state", ledger)


class HowMany(Reads):
    def with_issues(self, count):
        """Of every four issues, one waits for its label, one has a PR of a teammate, and two have one of the bot."""
        self.write_config(dict(self.CONFIG, max_parallel_workers=str(count)))
        bots = [n for n in range(1, count + 1) if n % 4 > 1]
        for n in bots:
            self.open_issue(n)
        self.edit_issue(1, state="CLOSED")
        self.tick()
        for _ in bots:
            bundle = self.begin("w")["bundle"]
            n = int(bundle.partition("#")[2].partition("-")[0])
            self.ready_pr(pr(100 + n), branch(n, 1), f"Part of #{n}\n")
            self.done(bundle, pr=pr(100 + n), handled=[key(n)])
        self.edit_issue(1, state="OPEN")
        for n in range(1, count + 1):
            self.open_issue(n)
            if n % 4 == 0:
                self.edit_pr(pr(100 + n), body=f"Closes #{n}\n", author="teammate")
        self.scan()

    def test_a_scan_in_which_nothing_changed_asks_no_more_for_many_issues_than_for_few(self):
        asked = []
        for count in (4, 12):
            self.with_issues(count)
            asked.append(len(self.gh_calls()))
            self.setUp()
        self.assertEqual(asked, [4, 4])

    def test_only_the_issue_that_changed_is_read(self):
        for number in (2, 3):
            self.open_issue(number)
        self.assertEqual(self.in_full(), [2, 3])
        self.edit_issue(2, title="Another title")
        self.assertEqual(self.in_full(), [2])
        self.assertEqual(self.ledger()["tickets"][key(2)]["title"], "Another title")
        self.assertEqual(self.in_full(), [])

    def test_the_bots_own_pr_is_no_reason_to_read_again_each_time_it_changes(self):
        self.tick()
        name = self.begin("w1")["branch"]
        self.ready_pr(pr(101), name, "Closes #1\n")
        self.assertEqual(self.in_full(), [1])
        self.edit_pr(pr(101), title="Another title")
        self.assertEqual(self.in_full(), [])
        self.assertTrue(self.ledger()["tickets"][ONE]["active"])


class WhatChanged(Reads):
    def assert_waits(self, *args):
        self.assertEqual(self.states(*args), {})

    def assert_ready(self):
        self.assertEqual(self.states(), {LABEL: "ready"})

    def test_a_pr_of_somebody_else_holds_the_issue_up_from_the_next_scan_until_it_changes(self):
        for name, over in {"closed": {"state": "CLOSED"}, "merged": {"state": "MERGED"},
                           "names it no more": {"body": "Nothing.\n"}}.items():
            with self.subTest(name):
                self.edit_pr(pr(50), state="OPEN", body="Part of #1\n", author="teammate")
                self.assert_waits()
                self.edit_pr(pr(50), **over)
                self.assert_ready()

    def test_a_pr_that_opens_again_or_names_the_issue_later_holds_it_up(self):
        self.edit_pr(pr(50), state="CLOSED", body="Closes #1\n", author="teammate")
        self.edit_pr(pr(51), state="OPEN", body="Like #1\n", author="teammate")
        self.assert_ready()
        self.edit_pr(pr(50), state="OPEN")
        self.assert_waits()
        self.edit_pr(pr(50), state="CLOSED")
        self.assert_ready()
        self.edit_pr(pr(51), body="Part of #1\n")
        self.assert_waits()

    def test_a_linked_pr_of_another_repository_is_followed_too(self):
        self.edit_pr(ELSEWHERE, state="OPEN", body=f"Part of {REPO}#1\n", **TEAMMATE)
        self.open_issue(title="Read again")
        self.assert_waits()
        self.edit_pr(ELSEWHERE, state="CLOSED")
        self.assert_ready()
        self.edit_pr(ELSEWHERE, state="OPEN")
        self.assert_waits()
        self.write_gh(dict(self.gh, prs={}))
        self.assert_ready()

    def test_what_changes_no_time_is_found_within_ten_minutes(self):
        self.edit_pr(ELSEWHERE, state="OPEN", body=f"Part of {REPO}#1\n", **TEAMMATE)
        self.assert_ready()
        self.minutes_pass(7)
        self.assert_ready()
        self.minutes_pass(1)
        self.assert_waits()

    def test_the_settings_count_at_once(self):
        config = dict(self.CONFIG, issues=dict(self.CONFIG["issues"], assignee="@me"))
        self.write_config(config)
        self.assert_waits()
        self.edit_issue(1, assigned=[OWNER])
        self.assert_ready()
        self.edit_issue(1, assigned=[])
        self.assert_waits()
        self.write_config(self.CONFIG)
        self.assert_ready()
        self.edit_pr(pr(50), state="OPEN", body="Part of #1\n", author="github-actions", author_type="Bot",
                     headRepository="github-actions/fork")
        self.assertEqual(self.in_full(), [])

    def test_a_pr_that_the_worker_reports_is_the_bots_own_at_once(self):
        """It comes from a branch that the bot did not name, so only the report says whose it is."""
        self.tick()
        self.begin("w1")
        self.ready_pr(pr(101), "another-branch", "Part of #1\n")
        self.scan()
        self.assertFalse(self.ledger()["tickets"][ONE]["active"])
        self.done(f"{ONE}-b1", pr=pr(101), handled=[ONE])
        self.scan()
        self.assertTrue(self.ledger()["tickets"][ONE]["active"])


class WhatIsKept(Reads):
    def test_a_read_that_failed_halfway_leaves_everything_as_it_was(self):
        self.open_issue(2)
        self.open_issue(title="Another title")
        before = self.ledger()
        for broken in ("states: [OPEN]", "pullRequests(", "assignedActors", "closedByPullRequestsReferences",
                       "CROSS_REFERENCED_EVENT"):
            with self.subTest(broken):
                self.write_gh(dict(self.gh, fail=[broken]))
                self.run_script("jobs.py", "scan")
                self.assertEqual(self.ledger(), before)
        self.write_gh(dict(self.gh, fail=[]))
        self.assertEqual(self.in_full(), [1, 2])

    def test_an_issue_without_a_time_is_read_again(self):
        self.edit_issue(1, updatedAt=None)
        self.assertEqual((self.in_full(), self.in_full()), ([1], [1]))

    def test_a_linked_pr_that_github_does_not_answer_about_is_no_unchanged_one(self):
        self.edit_pr(pr(50), state="CLOSED", body="Closes #1\n", author="teammate")
        self.open_issue(title="Read again")
        self.assertEqual((self.in_full(), self.in_full()), ([1], []))
        self.edit_pr(pr(50), updatedAt=None)
        self.assertEqual((self.in_full(), self.in_full()), ([1], [1]))

    def test_a_read_that_is_not_whole_is_done_again(self):
        whole = self.ledger()["issue_reads"][ONE]
        broken = {"no record": None, "a list": [], "no time": {k: v for k, v in whole.items() if k != "read_at"},
                  "an older form": {"verdict": "take", "read_at": whole["read_at"]}, "more": dict(whole, more=1),
                  "a time that is none": dict(whole, read_at="soon"), "one to come": dict(whole, read_at="2999-01-01T00:00:00+00:00"),
                  "a time without a zone": dict(whole, read_at=whole["read_at"][:19]),
                  "another title": dict(whole, title=None), "PRs that are none": dict(whole, pulls={"x": "y"}),
                  "a verdict against its reasons": dict(whole, verdict=dict(whole["verdict"], reasons=["closed"])),
                  "an unknown verdict": dict(whole, verdict=dict(whole["verdict"], action="maybe"))}
        for name, read in broken.items():
            with self.subTest(name):
                self.save("state", dict(self.ledger(), issue_reads={ONE: read}))
                self.assertEqual(self.in_full(), [1])
                self.assertEqual(self.ledger()["issue_reads"][ONE].keys(), whole.keys())
        for reads in (None, [], "x"):
            with self.subTest(reads=reads):
                self.save("state", dict(self.ledger(), issue_reads=reads))
                self.assertEqual(self.in_full(), [1])


class HandedOver(Reads):
    """A PR of another repository names the issue, which no scan sees at once."""

    def hold_up(self, number=1, pr_url=ELSEWHERE):
        self.edit_pr(pr_url, state="OPEN", body=f"Part of {REPO}#{number}\n", **TEAMMATE)

    def assert_issue_refused(self, why, refused_ids, *ids):
        before = self.files()
        before_ledger = self.ledger()
        r = self.run_script("jobs.py", "take", *ids)
        self.assertEqual((r.returncode, r.stdout), (3, ""), r.stderr)
        self.assertIn(why, r.stderr)
        self.assertIsNone(self.state_file("pending.json"))
        after = self.files()
        self.assertEqual(set(after), set(before))
        state_path = os.path.join(self.state, "state.json")
        for path in before:
            if path != state_path:
                self.assertEqual(after[path], before[path])
        expected = dict(before_ledger, issue_reads={
            tid: read for tid, read in before_ledger["issue_reads"].items() if tid not in refused_ids})
        self.assertEqual(self.ledger(), expected)

    def test_a_job_is_refused_when_its_issue_is_no_longer_one_to_work_on(self):
        self.open_issue(2)
        self.assertEqual(self.states(), {LABEL: "ready", label("issue-2"): "ready"})
        self.hold_up()
        self.assert_issue_refused("issue 1 is no longer one to work on", {ONE}, LABEL, label("issue-2"))
        self.assertEqual(self.states(), {label("issue-2"): "ready"})
        self.take(label("issue-2"))
        self.agent_run()
        self.assertEqual(self.states(), {repair("issue-2"): "ready"})
        self.edit_pr(ELSEWHERE, state="CLOSED")
        self.assertEqual(self.states(), {LABEL: "ready", repair("issue-2"): "ready"})
        self.take(LABEL)
        self.agent_run()
        self.hold_up(1, pr(9).replace(REPO, TOOL))
        self.assertEqual(self.states(), {repair("issue-1"): "ready", repair("issue-2"): "ready"})
        self.assert_issue_refused("issue 1 is no longer one to work on", {ONE}, repair("issue-1"), repair("issue-2"))
        self.assertEqual(self.states(), {repair("issue-2"): "ready"})

    def test_multiple_refused_issues_are_all_forgotten_at_once(self):
        self.open_issue(2)
        self.assertEqual(self.states(), {LABEL: "ready", label("issue-2"): "ready"})
        self.hold_up(1, ELSEWHERE)
        self.hold_up(2, pr(8).replace(REPO, TOOL))
        self.assert_issue_refused("is no longer one to work on", {ONE, key(2)}, LABEL, label("issue-2"))
        self.assertEqual(self.states(), {})

    def test_a_concurrent_issue_read_change_is_kept(self):
        self.open_issue(2)
        self.assertEqual(self.states(), {LABEL: "ready", label("issue-2"): "ready"})
        before = self.ledger()
        latest = copy.deepcopy(before)
        latest["issue_reads"][ONE]["read_at"] = "2027-01-01T00:00:00+00:00"
        latest["issue_reads"][key(2)]["read_at"] = "2027-01-01T00:00:00+00:00"
        self.save("state", latest)
        cfg, state = survey.settings(self.home)
        jobs.forget_issue_reads(cfg, state, before, [1])
        self.assertEqual(self.ledger()["issue_reads"], latest["issue_reads"])
        before = copy.deepcopy(latest)
        latest["issue_reads"][key(2)]["read_at"] = "2027-01-01T00:01:00+00:00"
        self.save("state", latest)
        jobs.forget_issue_reads(cfg, state, before, [1])
        self.assertEqual(self.ledger()["issue_reads"], {key(2): latest["issue_reads"][key(2)]})

    def test_a_job_is_refused_when_github_gives_no_answer(self):
        self.write_gh(dict(self.gh, fail=["closedByPullRequestsReferences"]))
        self.assert_refused("GitHub gave no complete answer", LABEL)

    def test_the_precheck_hands_over_nothing_by_an_earlier_read(self):
        self.hold_up()
        self.assertEqual(self.states(), {LABEL: "ready"})
        self.assertEqual(self.precheck().returncode, 1)
        self.assertIsNone(self.state_file("pending.json"))


if __name__ == "__main__":
    unittest.main()
