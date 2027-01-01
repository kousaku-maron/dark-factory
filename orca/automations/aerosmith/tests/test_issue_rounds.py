"""An issue taken from GitHub over more than one PR: when it came back, where its tries end and the owner is asked, and
how it leaves the queue."""
import json
import os
import unittest

from github_home import ONE, GitHubHome, branch, github_config
from test_aerosmith import AUTOMATION, key, pr

BUNDLE, SECOND = f"{ONE}-b1", f"{ONE}-b2"
MERGED, LATER = "2026-12-10T10:00:00Z", "2026-12-10T10:30:00Z"


class Rounds(GitHubHome):
    def fix(self, n=1, merged=MERGED):
        """A worker opens the n-th PR of the issue and reports it, and it merges."""
        url, b = pr(100 + n), self.begin(f"w1-{n}")
        self.assertEqual((b["bundle"], b["branch"], b["pr"]), (f"{ONE}-b{n}", branch(1, n), None))
        self.open_pr(url, b["branch"], body="Closes #1\n")
        r = self.done(b["bundle"], pr=url, handled=[ONE])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.merge(url, merged)

    def reopened(self, *times):
        """The issue is open again, and was opened again at these times."""
        self.edit_issue(1, state="OPEN", reopened=list(times))

    def state_of(self):
        return self.tasks()[ONE]

    def asked(self):
        """A precheck and its agent; returns what the agent has to ask the owner."""
        return (self.tick() or {"idle": []})["idle"]

    def assert_asked(self, why, pr_url=None):
        """The owner is asked about the stopped issue, again and again until the agent acknowledges it, and no event says
        it a second time."""
        for _ in range(2):
            batch = self.tick()
            self.assertEqual(batch["events"], [])
            [entry] = batch["idle"]
            self.assertIn(why, entry.pop("why"))
            item = self.ledger()["tickets"][ONE]["item"]
            self.assertEqual(entry, {"ticket": ONE, "item": item, "tasks": [ONE], "pr": pr_url})
            self.assertEqual(self.state_of(), "stopped")
        self.ok("ack-idle", ONE, *self.ask_about())
        self.assertIsNone(self.tick())


class ComingBack(Rounds):
    def setUp(self):
        super().setUp()
        self.tick()
        self.fix()

    def test_it_comes_back_when_somebody_opens_it_again_after_the_merge(self):
        for name, changes in {"the merge closed it": {}, "it is still open": {"state": "OPEN"},
                              "opened again before the merge": {"reopened": ["2026-12-09T00:00:00Z"]},
                              "opened again at the merge": {"reopened": [MERGED]},
                              "its author wrote": {"said": [["User", "owner", LATER]]},
                              "a bot wrote": {"said": [["Bot", "github-actions", LATER]]}}.items():
            with self.subTest(name):
                self.edit_issue(1, **changes)
                self.assertIsNone(self.tick())
                self.assertEqual(self.state_of(), "merged")
        self.reopened("2026-12-09T00:00:00Z", LATER)
        self.assertEqual(self.tick()["route"], [ONE])
        self.fix(n=2)
        self.assertEqual((self.bundle()["state"], self.bundle(SECOND)["pr"]["url"]), ("merged", pr(102)))

    def test_one_that_is_not_to_be_worked_on_waits(self):
        self.reopened(LATER)
        self.edit("tickets", ONE, active=False)
        self.assertIsNone(self.tick())
        self.assertEqual(self.state_of(), "merged")
        self.edit("tickets", ONE, active=True)
        self.assertEqual(self.tick()["route"], [ONE])

    def test_one_that_somebody_opened_again_and_closed_stays_done(self):
        self.edit_issue(1, state="CLOSED", reopened=[LATER])
        self.assertIsNone(self.tick())
        self.assertEqual(self.state_of(), "merged")

    def test_the_second_time_the_owner_is_asked_before_a_third_pr(self):
        self.reopened(LATER)
        self.tick()
        self.fix(n=2, merged="2026-12-11T10:00:00Z")
        self.reopened(LATER)
        self.assertIsNone(self.tick(), "it was opened again before the second merge")
        self.reopened(LATER, "2026-12-11T11:00:00Z")
        self.assert_asked("came back 2 times", pr_url=pr(102))
        self.assertEqual([c for c in self.gh_calls() if "comment" in c or "--method" in c], [], "nothing is written there")

    def test_the_owners_answer_starts_the_count_again(self):
        self.test_the_second_time_the_owner_is_asked_before_a_third_pr()
        self.ok("reopen-task", ONE)
        self.tick()
        self.fix(n=3, merged="2026-12-12T10:00:00Z")
        self.reopened("2026-12-12T11:00:00Z")
        self.assertEqual((self.asked(), self.state_of()), ([], "bundled"))

    def test_the_workers_of_the_round_before_do_not_count(self):
        self.edit("tasks", ONE, attempts=2, untouched=2, unstarted=2)
        self.reopened(LATER)
        self.tick()
        task = self.ledger()["tasks"][ONE]
        self.assertEqual((task["attempts"], task["untouched"], task["unstarted"], task["returned"]), (1, 0, 0, 1))

    def test_a_late_report_of_the_round_before_changes_nothing(self):
        self.reopened(LATER)
        self.tick()
        before = self.ledger()
        self.assertEqual(self.done(BUNDLE, pr=pr(101), handled=[ONE]).returncode, 0)
        self.assertEqual(self.ledger(), before)

    def test_a_precheck_that_cannot_read_it_changes_nothing(self):
        self.assertIsNone(self.tick())
        self.reopened(LATER)
        before = self.ledger()
        for broken in ("states: [OPEN]", "REOPENED_EVENT", "mergedAt"):
            with self.subTest(broken):
                self.write_gh(dict(self.gh, fail=[broken]))
                self.assertEqual(self.precheck().returncode, 13)
                self.assertEqual(self.ledger(), before)

    def test_nothing_is_read_for_a_ticket_that_names_the_issue(self):
        self.take_in(2)
        ledger = self.ledger()
        ledger["tasks"][key(2)].update(state="merged", ticket=ONE)
        ledger["bundles"].clear()
        self.save("state", ledger)
        self.write_gh(dict(self.gh, fail=["mergedAt"]))
        self.assertIsNone(self.tick())

    def gh_calls(self):
        with open(self.gh_log) as f:
            return [json.loads(line) for line in f]


class Limits(Rounds):
    """Workers and starts that came to nothing: at each limit the issue stops."""

    def test_two_workers_that_did_not_finish(self):
        self.work()
        self.assertEqual(self.lose("w1")["idle"], [])
        self.begin("w2")
        self.lose("w2")
        self.assert_asked("2 workers did not finish it")

    def test_two_workers_that_fixed_a_part(self):
        self.work()
        self.open_pr(pr(5), branch(1, 1))
        self.assertEqual(self.done(BUNDLE, pr=pr(5), handled=[]).returncode, 0)
        self.assertEqual(self.state_of(), "open")
        self.tick()
        self.begin("w2")
        self.assertEqual(json.loads(self.done(BUNDLE, pr=pr(5), handled=[]).stdout)["idle"], [ONE])
        self.assert_asked("", pr_url=pr(5))

    def test_a_worker_that_opened_no_pr(self):
        """The agent may die right after done, before it asked."""
        for label in ("maintenance", "bug"):
            with self.subTest(label):
                self.precheck()
                self.agent_run(default=label)
                self.begin("w1")
                r = self.done(BUNDLE, pr=None, handled=[], reason="It did not fail here.")
                self.assertEqual(json.loads(r.stdout)["idle"], [ONE])
                self.assert_asked("It did not fail here.")
            self.setUp()

    def test_three_workers_that_did_no_work(self):
        for n in (1, 2, 3):
            self.tick()
            b = self.begin(f"w{n}")
            r = self.done(b["bundle"], pr=None, left=[ONE])
        self.assertEqual((json.loads(r.stdout)["idle"], self.state_of()), ([ONE], "stopped"))
        self.assertEqual([e["tasks"] for e in self.tick()["idle"]], [[ONE]])

    def test_three_starts_that_got_no_worker(self):
        self.tick()
        for _ in range(2):
            self.ok("next")
            self.half_an_hour()
            self.assertEqual(self.state_of(), "bundled")
        self.ok("next")
        self.half_an_hour()
        self.assertEqual(self.bundle()["state"], "stopped")
        self.assert_asked("3 starts got no worker")
        self.ok("reopen-task", ONE)
        self.tick()
        self.ok("next")
        self.half_an_hour()
        self.assertEqual(self.state_of(), "bundled", "the count starts again")

    def test_the_owners_answer_gives_two_more_workers(self):
        self.test_two_workers_that_did_not_finish()
        self.ok("reopen-task", ONE)
        self.tick()
        self.assertEqual(self.begin("w3")["bundle"], SECOND)
        self.assertEqual(self.lose("w3")["idle"], [])
        self.assertEqual(self.state_of(), "bundled")


class LeavingTheQueue(Rounds):
    def test_one_that_somebody_works_on_waits_outside_the_queue(self):
        self.tick()
        self.edit("tickets", ONE, active=False)
        self.assertIsNone(self.tick())
        task = self.ledger()["tasks"][ONE]
        self.assertEqual((task["state"], task["attempts"], self.bundle()["state"]), ("open", 0, "stopped"))
        self.assertEqual(self.run_script("state.py", "next").returncode, 1)
        self.edit("tickets", ONE, active=True)
        self.tick()
        self.assertEqual((self.begin("w1")["bundle"], self.ledger()["tasks"][ONE]["attempts"]), (SECOND, 1))

    def test_one_that_closed_is_closed_and_comes_back_when_it_is_open_again(self):
        self.tick()
        self.edit("tickets", ONE, active=False)
        self.edit_issue(1, state="CLOSED")
        self.assertIsNone(self.tick())
        self.assertEqual(self.state_of(), "closed")
        self.edit("tickets", ONE, active=True)
        self.edit_issue(1, state="OPEN")
        self.assertEqual(self.tick()["route"], [ONE])
        self.assertEqual((self.state_of(), self.ledger()["tasks"][ONE]["returned"]), ("bundled", 1))
        self.assertEqual(self.begin("w1")["branch"], branch(1, 1))

    def test_one_with_a_pr_goes_on_following_it(self):
        self.work()
        self.open_pr(pr(5), branch(1, 1))
        self.done(BUNDLE, pr=pr(5), handled=[])
        self.tick()
        self.edit("tickets", ONE, active=False)
        self.assertIsNone(self.tick())
        self.assertEqual((self.state_of(), self.bundle()["state"], self.bundle()["tasks"]), ("open", "pr_open", []))
        self.edit("tickets", ONE, active=True)
        self.tick()
        self.assertEqual(self.begin("w2")["pr"]["url"], pr(5))

    def test_a_worker_at_work_goes_on(self):
        self.work()
        self.edit("tickets", ONE, active=False)
        self.assertIsNone(self.tick())
        self.assertEqual(self.bundle()["state"], "running")


class TheAnswer(Rounds):
    """A part of the issue was left, and the config asks about a PR in review."""

    def setUp(self):
        super().setUp()
        self.write_config(github_config(merge={"review": "ask"}))
        self.precheck()
        self.agent_run(default="bug")
        self.begin("w1")
        self.open_pr(pr(5), branch(1, 1), isDraft=False, reviewDecision="REVIEW_REQUIRED")
        self.done(BUNDLE, pr=pr(5), handled=[])
        self.precheck()
        self.ok("claim")
        [route] = self.ok("route")["routes"]
        self.assertEqual((route["to"], route["goal"]), ("ask", ONE))

    def test_it_is_taken_for_the_id_of_the_issue(self):
        for given, to, expected in (("merge", "reopen", BUNDLE), ("new", "new", SECOND)):
            with self.subTest(given):
                self.ok("ack-ask", ONE, ONE)
                self.assertEqual(self.ok("answer", ONE.upper(), given),
                                 {"goal": ONE, "bundle": BUNDLE, "pr": pr(5), "answer": given})
                [route] = self.ok("route")["routes"]
                self.assertEqual((route["to"], route["bundle"]), (to, expected))
                b = self.begin("w2")
                self.assertEqual((b["branch"], (b["pr"] or {}).get("url")),
                                 (branch(1, 1), pr(5)) if given == "merge" else (branch(1, 2), None))
            self.setUp()

    def test_an_issue_without_a_question_has_no_answer(self):
        r = self.run_script("state.py", "answer", key(9), "new")
        self.assertEqual(r.returncode, 1)
        self.assertIn("has no open question", r.stderr)


class Manual(unittest.TestCase):
    def test_the_agent_asks_the_owner_and_writes_nothing_on_github(self):
        with open(os.path.join(AUTOMATION, "skills", "aerosmith", "SKILL.md")) as f:
            manual = f.read()
        self.assertIn("An issue that aerosmith took from GitHub itself is here when it stopped at any limit", manual)
        self.assertIn("write nothing about it on GitHub", manual)


if __name__ == "__main__":
    unittest.main()
