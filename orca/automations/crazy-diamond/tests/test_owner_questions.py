"""The questions of a round limit and of lost workers come back once a day, on the PR's item, until the owner answers.

Runs the real scripts against tests/fake_gh.py and tests/fake_orca.py, as test_crazy_diamond.py does.
"""
import os
import unittest

from test_crazy_diamond import fake_items, minutes_ago, pr_node
from test_jobs import STOP, JobCase
from test_stack_order import CONFLICT, SETTLED, key

QUESTIONS = "crazy-diamond.tell/questions"


class Questions(JobCase):
    def reach_the_limit(self):
        """The owner was asked on item 1 about the round limit of PR 1, and hears nothing more that day."""
        self.config(round_limits={"total": "1"})
        self.write_json("state/crazy-diamond/rounds.json", {"prs": {key(1): {
            "rounds": {"total": 1, "conflict": 1}, "last_worker_head_sha": "sha1", "limit_notified": {}}}})
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2))
        self.assertEqual(self.wakes(), True)
        self.assertEqual(self.agent_run(), ([], ["limit_reached"], []))
        self.assert_quiet_day()

    def wakes(self):
        return self.run_script("automation-precheck.sh", self.home).returncode == 0

    def remind(self):
        r = self.run_script("state.py", "remind")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def assert_quiet_day(self):
        self.assertFalse(self.wakes())
        self.assertNotIn(QUESTIONS, self.scan())

    def assert_over(self, reminders=0):
        fake_items.a_day_passes(self.state)
        if self.wakes():
            self.assertIn("the owner has answered", self.remind())
        self.assertEqual(len(self.orca_items.reminders(1)), reminders)
        self.assertIsNone(self.state_file("owner-questions.json"))
        self.assert_quiet_day()

    def test_a_round_limit_without_an_answer_comes_back_each_day(self):
        self.reach_the_limit()
        for day in (1, 2):
            fake_items.a_day_passes(self.state)
            self.assertTrue(self.wakes())
            self.assertEqual(self.states(), {QUESTIONS: "ready"})
            self.take(QUESTIONS)
            self.assertEqual(self.states(), {QUESTIONS: "running"})
            self.remind()
            self.assertEqual(len(self.orca_items.reminders(1)), day)
            self.assert_quiet_day()
        self.orca_items.chooses(1, "自分で見ます")
        self.assert_over(reminders=2)

    def test_the_question_of_a_round_limit_is_over_when_the_count_is_reset(self):
        self.reach_the_limit()
        self.assertEqual(self.run_script("state.py", "reset-rounds", key(1)).returncode, 0)
        self.assertIsNone(self.state_file("owner-questions.json"))

    def test_the_question_of_a_round_limit_is_over_when_the_pr_is_closed(self):
        self.reach_the_limit()
        self.set_prs(pr_node(2), states={key(1): "CLOSED"})
        fake_items.a_day_passes(self.state)
        self.assert_quiet_day()

    def lose_the_workers(self):
        self.tick(pr_node(1, **CONFLICT), pr_node(2))
        self.orca(workers={self.workers()[key(1)]["dispatch"]: SETTLED})
        self.edit_state("workers.json", lambda w: w[key(1)].update(
            started_at=minutes_ago(30), ended_at=minutes_ago(11), asked_at=minutes_ago(6),
            lost=[{"dispatch": d, "at": minutes_ago(9), "why": "x"} for d in "ab"]))
        self.assertTrue(self.wakes())
        self.assertEqual(self.agent_run(), ([], ["worker_lost"], []))
        self.assert_quiet_day()

    def test_lost_workers_without_an_answer_come_back_each_day(self):
        self.lose_the_workers()
        fake_items.a_day_passes(self.state)
        self.assertEqual(self.states(), {QUESTIONS: "ready"})
        self.remind()
        self.assertEqual(len(self.orca_items.reminders(1)), 1)
        self.orca_items.says(1, "もう一度始めて")
        self.assertEqual(self.run_script("state.py", "answered", "1").returncode, 0)
        self.assert_over(reminders=1)

    def test_lost_workers_are_over_once_another_works_on_the_pr(self):
        self.lose_the_workers()
        self.set_prs(pr_node(1, sha="sha2"), pr_node(2))
        self.precheck()
        self.assertEqual(self.tick(pr_node(1, sha="sha2", **CONFLICT), pr_node(2))[0], [key(1)])
        self.assertIsNone(self.state_file("owner-questions.json"))

    def test_an_event_that_asks_needs_the_question_that_is_on_the_item(self):
        self.config(round_limits={"total": "1"})
        self.write_json("state/crazy-diamond/rounds.json", {"prs": {key(1): {
            "rounds": {"total": 1, "conflict": 1}, "last_worker_head_sha": "sha1", "limit_notified": {}}}})
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2))
        self.precheck()
        self.assertEqual(self.run_script("state.py", "claim").returncode, 0)
        [event] = self.state_file("processing.json")["events"]
        self.orca_items.asks(1, "別の質問ですか？")
        for args, code in (((), 2), (("--item", "1", "--question", "もう一度始めますか？"), 1)):
            r = self.run_script("state.py", "ack-event", event["key"], *args)
            self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        self.assertIsNone(self.state_file("owner-questions.json"))


class Stops(JobCase):
    def test_a_stop_that_goes_on_comes_back_each_day_until_it_is_fixed(self):
        self.write_fixture(dict(self.fx, fail={"exit": 1, "stderr": "HTTP 502"}))
        self.assertEqual(self.states(), {STOP: "ready"})
        self.orca_items.asks(7, "直りましたか？")
        self.assertEqual(self.run_script("state.py", "ack-stop", self.state_file("stop.json")["since"], "7").returncode, 0)
        self.assertEqual(self.states(), {STOP: "asking"})
        fake_items.a_day_passes(self.state)
        self.assertEqual(self.run_script("automation-precheck.sh", self.home).returncode, 0)
        self.assertEqual(self.states(), {STOP: "ready"})
        self.take(STOP)
        self.assertEqual(self.states(), {STOP: "running"})
        self.assertEqual(self.run_script("state.py", "remind").returncode, 0)
        [text] = self.orca_items.reminders(7)
        self.assertIn("HTTP 502", text)
        self.assertEqual(self.states(), {STOP: "asking"})
        self.assertEqual(self.run_script("automation-precheck.sh", self.home).returncode, 1)
        fake_items.a_day_passes(self.state)
        self.write_fixture({k: v for k, v in self.fx.items() if k != "fail"})
        self.assertEqual(self.run_script("automation-precheck.sh", self.home).returncode, 1)
        self.assertFalse(os.path.exists(os.path.join(self.state, "stop.json")))


if __name__ == "__main__":
    unittest.main()
