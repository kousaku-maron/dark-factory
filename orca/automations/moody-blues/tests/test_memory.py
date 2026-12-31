"""How many workers moody-blues starts when the memory of the machine has room for them, and when it has not.

Runs the real scripts on a made-up machine (orca/lib/tests/fake_machine.py).
"""
import os
import sys
import unittest

import test_stack_order
from test_stack_order import HERE, pr_node, sha

sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "lib", "tests"))
import fake_machine  # noqa: E402

NODES = [pr_node(n, sha=sha(n)) for n in (1, 2, 3)]
NO_ROOM = "a worker has to wait: less than 3 GB of memory is free (2.9 GB free)"


class Memory(test_stack_order.TurnCase):
    """Three PRs to verify, and three workers may run at once."""

    def setUp(self):
        self.machine = fake_machine.FakeMachine(self, free=8)
        super().setUp()
        self.config("max_parallel_workers: 3")

    def later(self, minutes=1):
        """The PRs that got a worker that much later, or None when no agent woke."""
        self.machine.later(60 * minutes)
        r = self.precheck(*NODES)
        self.assertIn(r.returncode, (0, 1), r.stderr)
        self.said = r.stdout
        return None if r.returncode else self.start()

    def start(self):
        with self.machine.time_flies():
            return [self.numbered(record["key"]) for record in self.start_all()]

    def test_with_room_one_agent_run_starts_them_a_minute_apart_up_to_the_limit(self):
        self.config("max_parallel_workers: 2")
        self.assertEqual([self.later() for _ in range(2)], [[1, 2], None])
        self.assertEqual(self.waiting(3), "ready: waits for a free slot")

    def test_a_worker_that_another_automation_just_started_does_not_cost_the_run(self):
        self.assertEqual(self.precheck(*NODES).returncode, 0)
        self.machine.later(120)  # the turn that the precheck kept is over
        self.machine.another_starts()
        self.assertEqual(self.start(), [1, 2, 3])

    def test_without_room_they_wait_and_wake_no_agent_until_there_is_room(self):
        self.config("max_parallel_workers: 1")
        self.assertEqual(self.later(), [1])
        self.config("max_parallel_workers: 3")
        self.machine.memory(2.9)
        for _ in range(3):  # its worker still runs, so no time makes it start another one
            self.assertIsNone(self.later(minutes=20))
        self.assertEqual(self.said, f"nothing to do: 2 PRs may be verified, 2 worker slots are free, but {NO_ROOM}\n")
        self.assertEqual(self.waiting(2), f"ready: {NO_ROOM}")
        self.machine.memory(3.1)
        self.assertEqual(self.later(), [2, 3])
        self.assertIn("less than 3 GB of memory is free 3", self.machine.report())

    def test_the_agent_that_the_precheck_wakes_starts_one_although_it_takes_memory_itself(self):
        self.assertEqual(self.precheck(*NODES).returncode, 0)
        self.machine.memory(2.9)
        self.assertEqual([self.numbered(record["key"]) for record in self.start_all()], [1])

    def test_an_agent_that_comes_too_late_for_its_turn_starts_none_without_room(self):
        self.assertEqual(self.precheck(*NODES).returncode, 0)
        self.machine.later(120)
        self.machine.memory(2.9)
        r = self.run_script("state.py", "next")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", f"{NO_ROOM}; 3 PRs wait for the next precheck\n"))
        self.machine.memory(8)
        self.assertEqual(self.later(minutes=2), [1, 2, 3])

    def test_when_none_runs_one_starts_after_half_an_hour_also_without_room(self):
        self.machine.memory(1)
        self.assertIsNone(self.later())
        self.assertIsNone(self.later(minutes=29))
        self.assertEqual(self.later(), [1])
        self.assertIsNone(self.later(minutes=60))

    def test_a_dry_run_takes_no_turn(self):
        self.assertEqual(self.precheck(*NODES, flags=("--dry-run",)).returncode, 0)
        self.assertIn("No AI worker asked", self.machine.report())
        self.machine.memory(1)
        self.assertEqual(self.precheck(*NODES, flags=("--dry-run",)).returncode, 1)

    def test_a_gate_that_is_broken_lets_them_start_as_before(self):
        self.machine.breaks()
        self.assertEqual(self.tick(*NODES), [1, 2, 3])
        self.assertIn("exceptions: gate-failed", self.machine.report())

    def test_memory_that_cannot_be_read_lets_them_start_as_before(self):
        self.machine.memory(fake_machine.UNREADABLE)
        self.assertEqual(self.tick(*NODES), [1, 2, 3])
        self.assertIn("exceptions: memory-unreadable", self.machine.report())


if __name__ == "__main__":
    unittest.main()
