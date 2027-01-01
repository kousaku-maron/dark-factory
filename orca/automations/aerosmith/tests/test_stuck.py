"""`stuck` in the output of jobs.py scan, and jobs.py retry: the issues with which nothing goes on though aerosmith did not
ask the owner. The real scripts run against the fake gh and orca."""
import datetime
import json
import unittest

from github_home import ONE, branch
from test_aerosmith import REPO, base_config, base_fixture, issue, key, pr
from test_issue_source import OWNER, Repository
from test_jobs import TELL, Factory, label, repair

STUCK = f"aerosmith.stuck/{REPO}/issue-1"
BUNDLE = f"{ONE}-b1"


class Stuck(Factory, Repository):
    """Issue 1 is the owner's."""

    def setUp(self):
        super().setUp()
        self.open_issue(author=OWNER)

    def said(self, *args):
        r = self.run_script("jobs.py", "scan", *args)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def stuck(self, *args):
        return self.said(*args)["stuck"]

    def version(self, *args):
        [entry] = self.stuck(*args)
        return entry["version"]

    def retry(self, wanted=STUCK):
        r = self.run_script("jobs.py", "retry", wanted)
        self.assertEqual((r.returncode, r.stdout), (0, ""), r.stderr)

    def assert_retry_refused(self, wanted=STUCK):
        before = self.files()
        r = self.run_script("jobs.py", "retry", wanted)
        self.assertEqual((r.returncode, r.stdout), (3, ""), r.stderr)
        self.assertIn("is not stuck any more", r.stderr)
        self.assertEqual(self.files(), before)

    def stop_in_triage(self, reason="somebody else fixes it"):
        self.scan()
        self.ok("stop-task", ONE, reason)

    def work_on_it(self):
        """A worker starts on the issue; returns its branch."""
        self.tick()
        return self.begin("w1")["branch"]

    def put_in_pr(self, action="Closes", code=0):
        self.ready_pr(pr(101), self.work_on_it(), f"{action} #1\n")
        self.assertEqual(self.done(BUNDLE, pr=pr(101), handled=[ONE]).returncode, code)
        self.assertEqual(self.stuck(), [], "its PR is open")

    def fix_a_part(self):
        """The PR merges before the worker makes it close the issue, as `done` told it to with exit 3."""
        self.put_in_pr("Part of", 3)
        self.merge(pr(101))

    def minutes_pass(self, minutes):
        """Since the issue was last judged."""
        at = datetime.datetime.fromisoformat(self.ledger()["tasks"][ONE]["judged_at"])
        self.edit("tasks", ONE, judged_at=(at - datetime.timedelta(minutes=minutes)).isoformat())

    def open_again(self, at):
        """Somebody closed the issue and opens it again."""
        self.edit_issue(1, state="OPEN", reopened=[*self.gh["issues"][issue(1)].get("reopened", []), at])

    def reads(self):
        """How often the issue was read from GitHub."""
        with open(self.gh_log, encoding="utf-8") as f:
            return sum("number=1" in argv and "assignedActors" in " ".join(argv) for argv in map(json.loads, f))


class WhatIsStuck(Stuck):
    def test_one_that_the_agent_stopped(self):
        self.stop_in_triage("somebody else\n  fixes it")
        said = self.said()
        self.assertEqual(said["jobs"], [])
        [entry] = said["stuck"]
        self.assertTrue(entry.pop("version"))
        self.assertEqual(entry, {"id": STUCK, "subject": {"repository": REPO, "issue": 1},
                                 "reason": "aerosmith が止めた: somebody else fixes it"})

    def test_one_whose_bundle_was_stopped_by_hand(self):
        self.work_on_it()
        self.assertEqual(self.stuck(), [], "a worker is at work")
        self.ok("stop", BUNDLE, "I fix it myself")
        [entry] = self.stuck()
        self.assertEqual((entry["id"], entry["reason"]), (STUCK, "aerosmith が止めた: I fix it myself"))

    def test_one_whose_pr_closed(self):
        self.put_in_pr()
        self.edit_pr(pr(101), state="CLOSED")
        [entry] = self.stuck()
        self.assertEqual((entry["id"], entry["reason"]),
                         (STUCK, "aerosmith が止めた: the PR was closed without merging"))

    def test_one_that_is_open_after_the_merge_of_a_part(self):
        self.fix_a_part()
        [entry] = self.stuck()
        self.assertEqual((entry["id"], entry["reason"]),
                         (STUCK, f"一部だけ直した PR がマージされ、issue は開いたまま: {pr(101)}"))

    def test_not_one_that_its_pr_closed(self):
        self.put_in_pr()
        self.merge(pr(101))
        self.edit_issue(1, state="CLOSED")
        self.assertEqual((self.stuck(), self.tasks()), ([], {ONE: "merged"}))
        self.assert_retry_refused()

    def test_not_one_of_a_bot_which_closes_it_itself(self):
        self.open_issue()
        self.put_in_pr("Part of")
        self.merge(pr(101))
        self.assertEqual((self.stuck(), self.tasks()), ([], {ONE: "merged"}))
        self.assert_retry_refused()

    def test_not_one_that_aerosmith_asks_about_itself(self):
        self.work_on_it()
        self.assertEqual(self.done(BUNDLE, pr=None, handled=[], reason="It did not fail here.").returncode, 0)
        said = self.said()
        self.assertEqual(([j["id"] for j in said["jobs"]], said["stuck"]), ([TELL], []))
        self.ok("ack-idle", ONE)
        self.assertEqual((self.stuck(), self.tasks()), ([], {ONE: "stopped"}))
        self.assert_retry_refused()

    def test_not_one_that_is_only_recorded(self):
        self.tick()
        self.assertEqual(self.tasks(), {ONE: "bundled"})
        self.open_issue(2, author=OWNER)
        self.precheck()
        self.agent_run(default="feature")
        self.assertEqual((self.stuck(), self.tasks()[key(2)]), ([], "skipped"))
        self.assert_retry_refused(f"aerosmith.stuck/{REPO}/issue-2")

    def test_not_a_closed_one(self):
        self.stop_in_triage()
        self.assertEqual(len(self.stuck()), 1)
        self.edit_issue(1, state="CLOSED")
        self.assertEqual(self.stuck(), [])
        self.assert_retry_refused()

    def test_not_one_that_somebody_else_has_a_pr_for(self):
        self.stop_in_triage()
        self.edit_pr(pr(50), state="OPEN", body="Closes #1\n", author="teammate")
        self.assertEqual(self.stuck(), [])
        self.assert_retry_refused()
        self.edit_pr(pr(50), state="CLOSED")
        self.minutes_pass(11)
        self.assertEqual(len(self.stuck()), 1)

    def test_it_is_read_again_after_ten_minutes_and_not_before(self):
        self.stop_in_triage()
        self.stuck()
        read = self.reads()
        self.minutes_pass(9)
        self.stuck()
        self.assertEqual(self.reads(), read)
        self.minutes_pass(1)
        self.stuck()
        self.stuck()
        self.assertEqual(self.reads(), read + 1)

    def test_one_that_is_only_recorded_or_that_the_owner_is_asked_about_is_not_read_again(self):
        for name, changes in {"recorded": {"state": "skipped", "action": "skip"},
                              "asked": {"state": "stopped", "idle_told": True}}.items():
            with self.subTest(name):
                self.scan()
                self.edit("tasks", ONE, **changes)
                read = self.reads()
                self.scan()
                self.assertEqual(self.reads(), read)
            self.edit("tasks", ONE, state="unlabeled", action=None, idle_told=None)

    def test_look_says_the_same_and_writes_nothing(self):
        self.stop_in_triage()
        before = self.files()
        looked = self.stuck("--look")
        self.assertEqual((len(looked), self.files()), (1, before))
        self.assertEqual(self.stuck(), looked)

    def test_nothing_is_said_while_aerosmith_is_stopped(self):
        self.stop_in_triage()
        self.write_gh(dict(self.gh, fail=["graphql"]))
        self.assertNotIn("stuck", self.said())

    def test_no_ticket_of_a_board_is_there(self):
        self.write_config(base_config())
        self.write_fixture(dict(base_fixture(), rows=[]))
        self.save("state", None)
        self.baseline()
        self.assertEqual(self.stuck(), [])


class OpenedAgain(Stuck):
    """The owner answered to leave or to close a stuck issue, and it was closed and opened again after that."""

    def test_each_time_gives_it_another_version(self):
        self.stop_in_triage()
        seen = [self.version()]
        for at in ("2026-12-10T10:00:00Z", "2026-12-10T10:00:01Z"):
            self.edit_issue(1, state="CLOSED")
            self.assertEqual(self.stuck(), [])
            self.open_again(at)
            self.minutes_pass(10)
            seen.append(self.version())
            self.minutes_pass(10)
            self.assertEqual(self.version(), seen[-1], "it was only read again")
        self.assertEqual(len(set(seen)), 3, seen)

    def test_it_has_another_version_when_no_scan_saw_it_closed(self):
        self.stop_in_triage()
        before = self.version()
        self.open_again("2026-12-10T10:00:00Z")
        self.minutes_pass(10)
        self.assertNotEqual(self.version(), before)

    def test_one_whose_pr_closed_has_another_version(self):
        self.put_in_pr()
        self.edit_pr(pr(101), state="CLOSED")
        self.stuck()
        before = self.version()
        self.open_again("2026-12-10T10:00:00Z")
        self.minutes_pass(10)
        self.assertNotEqual(self.version(), before)

    def test_the_version_stays_without_it(self):
        self.stop_in_triage()
        before = self.version()
        self.edit_issue(1, title="Another title", said=[[*OWNER, "2026-12-10T10:00:00Z", "I leave it."]])
        self.minutes_pass(10)
        self.assertEqual(self.version(), before)

    def test_one_from_before_it_got_stuck_does_not_change_the_version_later(self):
        self.open_again("2026-12-01T10:00:00Z")
        self.put_in_pr()
        self.edit_pr(pr(101), state="CLOSED")
        before = self.version()
        self.assertEqual(self.version(), before)
        self.minutes_pass(10)
        self.assertEqual(self.version(), before)


class Retry(Stuck):
    def test_a_stopped_one_is_a_job_again(self):
        self.stop_in_triage()
        self.stuck()
        self.retry()
        said = self.said()
        self.assertEqual(([(j["id"], j["state"]) for j in said["jobs"]], said["stuck"]), ([(label("issue-1"), "ready")], []))
        self.assert_retry_refused()

    def test_one_whose_pr_closed_gets_another_one(self):
        self.put_in_pr()
        self.edit_pr(pr(101), state="CLOSED")
        self.stuck()
        self.retry()
        self.assertEqual(self.states()[repair("issue-1", 2)], "ready")
        self.assertEqual(self.stuck(), [])

    def test_the_rest_of_one_that_was_fixed_in_part_gets_another_pr(self):
        self.fix_a_part()
        before = self.version()
        self.retry()
        said = self.said()
        self.assertEqual(([(j["id"], j["state"]) for j in said["jobs"]], said["stuck"]),
                         ([(repair("issue-1", 2), "ready")], []))
        self.take(repair("issue-1", 2))
        self.agent_run()
        b = self.begin("w2")
        self.assertEqual((b["branch"], b["pr"]), (branch(1, 2), None))
        self.ready_pr(pr(102), b["branch"], "Closes #1\n")
        self.assertEqual(self.done(b["bundle"], pr=pr(102), handled=[ONE]).returncode, 0)
        self.merge(pr(102), 11)
        [entry] = self.stuck()
        self.assertNotEqual(entry["version"], before)
        self.assertIn(pr(102), entry["reason"])

    def test_the_version_stays_until_it_stops_again_for_the_same_reason(self):
        self.stop_in_triage()
        seen = [self.version()]
        self.assertEqual(self.version(), seen[0])
        for _ in range(3):
            self.retry()
            self.ok("stop-task", ONE, "somebody else fixes it")
            seen.append(self.version("--look"))
        self.assertEqual(len(set(seen)), 4, seen)

    def test_it_works_while_an_agent_is_at_work(self):
        self.stop_in_triage()
        self.open_issue(2, author=OWNER)
        self.scan()
        self.take(label("issue-2"))
        batch = self.ok("claim")
        self.assertEqual(len(self.stuck()), 1)
        self.retry()
        self.assertEqual((self.states(), self.stuck()),
                         ({label("issue-1"): "blocked", label("issue-2"): "running"}, []))
        self.ok("release", batch["generated_at"])
        self.assertEqual(self.states()[label("issue-1")], "ready")

    def test_what_is_not_stuck_is_refused(self):
        self.assert_retry_refused()
        self.scan()
        for wanted in (STUCK, label("issue-1"), f"aerosmith.stuck/{REPO}/issue-9", issue(1)):
            with self.subTest(wanted):
                self.assert_retry_refused(wanted)

    def test_it_takes_one_id_and_no_option(self):
        self.stop_in_triage()
        self.stuck()
        before = self.files()
        for args in ((), (STUCK, STUCK), ("--look",), (STUCK, "--look")):
            with self.subTest(args):
                r = self.run_script("jobs.py", "retry", *args)
                self.assertEqual((r.returncode, r.stdout, self.files()), (2, "", before))
                self.assertIn("retry <id>", r.stderr)


if __name__ == "__main__":
    unittest.main()
