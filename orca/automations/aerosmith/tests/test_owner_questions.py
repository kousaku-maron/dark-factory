"""The questions about tasks that stopped at a limit, and a stop, come back once a day on their item, until the owner answers
or the cause is gone. Runs the real scripts as test_aerosmith.py does."""
import unittest

from test_aerosmith import A, D, REPO, body, fake_items
from test_jobs import STOP, Factory, repair
from test_told import BUNDLE, Agent

QUESTIONS, REPAIR = "aerosmith.tell/questions", repair(f"ticket-{D}")


class Questions(Factory, Agent):
    def asked(self):
        """Task A#body stopped, because its second worker did not finish it, and the owner was asked on item 7 about it."""
        def lose(ledger):
            bundle = ledger["bundles"][BUNDLE]
            bundle.update(state="stopped")
            ledger["tasks"][body(A)].update(state="stopped")
            ledger.setdefault("events", [])
        ledger = self.ledger()
        lose(ledger)
        self.save("state", ledger)
        self.save("processing", {"generated_at": "x", "changed": [], "events": [
            {"id": f"worker_lost:{BUNDLE}", "kind": "worker_lost", "tasks": [body(A)]}]})
        self.refused_usage("ack-event", "x", f"worker_lost:{BUNDLE}")
        self.refused_usage("ack-event", "--item", "7", "--question", "q", "x", "y")
        self.ok("ack-event", "x", f"worker_lost:{BUNDLE}", *self.flags_swapped())
        self.ok("release", "x")
        self.assertFalse(self.reminds())

    def flags_swapped(self):
        item, n, question, text = self.ask_about()
        return [question, text, item, n]

    def refused_usage(self, *args):
        self.assertEqual(self.run_script("state.py", *args).returncode, 2)

    def reminds(self):
        return self.run_script("state.py", "reminder-due").returncode == 0

    def test_lost_workers_without_an_answer_come_back_each_day(self):
        self.asked()
        for day in (1, 2):
            fake_items.a_day_passes(self.state)
            self.assertTrue(self.reminds())
            self.assertEqual(self.run_script("automation-precheck.sh", self.home).returncode, 0)
            self.agent_run()
            self.assertEqual(self.states()[QUESTIONS], "ready")
            self.take(QUESTIONS)
            self.assertEqual(self.states()[QUESTIONS], "running")
            self.assertEqual(self.run_script("state.py", "remind").returncode, 0)
            self.assertEqual(len(self.orca_items.reminders(7)), day)
            self.assertNotIn(QUESTIONS, self.states())
        self.orca_items.chooses(7, "このまま止めておく")
        fake_items.a_day_passes(self.state)
        self.assertIn("the owner has answered", self.run_script("state.py", "remind").stdout)
        self.assertEqual(len(self.orca_items.reminders(7)), 2)
        self.assertFalse(self.reminds())

    def test_a_question_does_not_keep_other_work_from_starting(self):
        """The factory gives a station all that it chose in one `take`."""
        self.asked()
        fake_items.a_day_passes(self.state)
        states = self.states()
        self.assertEqual((states[QUESTIONS], states[REPAIR]), ("ready", "ready"))
        self.assert_refused("is no job any more", QUESTIONS, "aerosmith.repair/gone")
        self.take(QUESTIONS, REPAIR)
        states = self.states()
        self.assertEqual((states[QUESTIONS], states[REPAIR]), ("blocked", "running"))
        self.assertEqual(self.run_script("state.py", "remind").returncode, 0)
        self.assertEqual(len(self.orca_items.reminders(7)), 1)
        self.assertNotIn(QUESTIONS, self.states())
        self.assert_refused("is no job any more", QUESTIONS, REPAIR)
        self.ok("claim")
        self.assertEqual(self.start()["bundle"], f"{D}-b1")

    def test_the_question_is_over_when_the_task_is_opened_again(self):
        self.asked()
        self.ok("reopen-task", body(A))
        fake_items.a_day_passes(self.state)
        self.assertFalse(self.reminds())
        self.assertIsNone(self.read("owner-questions"))

    def test_a_stop_is_told_with_the_questions(self):
        self.asked()
        self.write_config({"repository": REPO})
        self.assertEqual(self.states(), {STOP: "ready"})
        self.orca_items.asks(8, "直りましたか？")
        self.ok("ack-stop", self.state_file("stop.json")["since"], "8")
        self.assertEqual(self.states(), {STOP: "asking"})
        fake_items.a_day_passes(self.state)
        self.assertEqual(self.states(), {STOP: "ready", QUESTIONS: "ready"})
        self.take(STOP, QUESTIONS)
        self.assertEqual(self.states(), {STOP: "running", QUESTIONS: "running"})
        self.assertEqual(self.run_script("state.py", "remind").returncode, 0)
        self.assertEqual([len(self.orca_items.reminders(n)) for n in (7, 8)], [1, 1])
        self.assertEqual(self.states(), {STOP: "asking"})


if __name__ == "__main__":
    unittest.main()
