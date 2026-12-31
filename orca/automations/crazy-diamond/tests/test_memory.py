"""How many workers crazy-diamond starts when the memory of the machine has room for them, and when it has not.

Runs the real scripts on a made-up machine (orca/lib/tests/fake_machine.py).
"""
import os
import sys
import unittest

import test_crazy_diamond as base
from test_crazy_diamond import REPO, BotHome, base_config, pr_node

sys.path.insert(0, os.path.join(base.HERE, "..", "..", "..", "lib", "tests"))
import fake_machine  # noqa: E402


class Memory(BotHome):
    """Three PRs with a conflict are in the queue, and three workers may run at once."""

    def setUp(self):
        self.machine = fake_machine.FakeMachine(self, free=8)
        super().setUp()
        self.write_config(dict(base_config(), max_parallel_workers="3"))
        self.set_prs(*(pr_node(n, mergeable="CONFLICTING") for n in (1, 2, 3)))
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual([r["to"] for r in self.route_all()], ["queue"] * 3)

    def start(self):
        with self.machine.time_flies():
            return [int(record["key"].split("#")[1]) for record in self.start_all()]

    def tick(self, minutes=1):
        """That much later: the precheck, and the agent when it wakes. Returns the PRs that got a worker, or None when
        no agent woke."""
        self.machine.later(60 * minutes)
        r = self.precheck()
        self.assertIn(r.returncode, (0, 1), r.stderr)
        self.said = r.stdout
        if r.returncode == 1:
            return None
        self.assertEqual(self.route_all(), [])
        return self.start()

    def states(self):
        return [self.state_file("workers.json")[f"{REPO}#{n}"]["state"] for n in (1, 2, 3)]

    def test_with_room_one_agent_run_starts_them_a_minute_apart_up_to_the_limit(self):
        self.write_config(dict(base_config(), max_parallel_workers="2"))
        self.assertEqual(self.start(), [1, 2])
        self.assertIsNone(self.tick())
        self.assertEqual(self.states(), ["running", "running", "queued"])

    def test_a_worker_that_another_automation_just_started_does_not_cost_the_run(self):
        self.machine.later(120)  # the turn that the precheck kept is over
        self.machine.another_starts()
        self.assertEqual(self.start(), [1, 2, 3])

    def test_without_room_they_stay_queued_and_wake_no_agent_until_there_is_room(self):
        self.assertEqual(self.run_script("state.py", "next").returncode, 0)
        self.machine.memory(2.9)
        for _ in range(3):  # its worker still runs, so no time makes it start another one
            self.assertIsNone(self.tick(minutes=20))
        self.assertIn("2 queued PRs stay in the queue: a worker has to wait: less than 3 GB of memory is free (2.9 GB free)",
                      self.said)
        self.assertIsNone(self.state_file("pending.json"))
        self.assertEqual(self.states(), ["running", "queued", "queued"])
        self.machine.memory(8, pressure=20)
        self.assertIsNone(self.tick())
        self.machine.memory(3.1)
        self.assertEqual(self.tick(), [2, 3])
        self.assertIn("less than 3 GB of memory is free 3", self.machine.report())

    def test_next_says_why_it_starts_none(self):
        self.machine.memory(1)
        r = self.run_script("state.py", "next")
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertIn("3 queued, none can start: a worker has to wait: less than 3 GB of memory is free (1.0 GB free)",
                      r.stderr)

    def test_an_event_still_wakes_the_agent(self):
        self.machine.memory(1)
        self.set_prs(*(pr_node(n, mergeable="CONFLICTING") for n in (1, 2, 3)), pr_node(4, mergeable="CONFLICTING"))
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual(self.state_file("pending.json")["workers"]["startable"], 0)

    def test_when_none_runs_one_starts_after_half_an_hour_also_without_room(self):
        self.machine.memory(1)
        self.assertEqual(self.start_all(), [])
        self.assertIsNone(self.tick(minutes=29))
        self.assertEqual(self.tick(), [1])
        self.assertIsNone(self.tick(minutes=60))

    def test_a_gate_that_is_broken_lets_them_start_as_before(self):
        self.machine.breaks()
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual(self.route_all(), [])
        self.assertEqual(self.start(), [1, 2, 3])
        self.assertIn("exceptions: gate-failed", self.machine.report())

    def test_memory_that_cannot_be_read_lets_them_start_as_before(self):
        self.machine.memory(fake_machine.UNREADABLE)
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual(self.route_all(), [])
        self.assertEqual(self.start(), [1, 2, 3])
        self.assertIn("exceptions: memory-unreadable", self.machine.report())


if __name__ == "__main__":
    unittest.main()
