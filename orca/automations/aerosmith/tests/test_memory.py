"""How many bundle workers aerosmith starts when the memory of the machine has room for them, and when it has not.

Runs the real scripts on a made-up machine (orca/lib/tests/fake_machine.py).
"""
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

from test_aerosmith import HERE, SCRIPTS, A, D, E, BotHome, base_config

sys.path.insert(0, SCRIPTS)
import state as state_command  # noqa: E402  (puts orca/lib on sys.path)
import machine_gate  # noqa: E402
import state_files  # noqa: E402

sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "lib", "tests"))
import fake_machine  # noqa: E402

HALF_HOUR = 1800  # between two prechecks


class Memory(BotHome):
    """Three bundles are in the queue, and three workers may run at once."""

    def setUp(self):
        self.machine = fake_machine.FakeMachine(self, free=8)
        super().setUp()
        self.write_config(dict(base_config(), max_parallel_workers="3"))
        self.assertEqual(self.precheck().returncode, 0)
        self.agent_run()

    def start_all(self):
        """The first letter of each bundle that got a worker in one agent run."""
        started = []
        with self.machine.time_flies():
            while (bundle := self.start()) is not None:
                started.append(bundle["bundle"][0])
        return started

    def tick(self):
        """The next precheck, and the agent when it wakes. Returns what start_all does, or None when no agent woke."""
        self.machine.later(HALF_HOUR)
        r = self.precheck()
        self.assertIn(r.returncode, (0, 1), r.stderr)
        self.said = r.stdout
        if r.returncode == 1:
            return None
        self.assertEqual(self.agent_run()[1], [])
        return self.start_all()

    def another_starts(self):
        code = subprocess.run([sys.executable, os.path.join(fake_machine.LIB, "machine_gate.py"), "worker"],
                              stdout=subprocess.DEVNULL, timeout=60).returncode
        self.assertEqual(code, 0)

    def test_with_room_one_agent_run_starts_them_a_minute_apart_up_to_the_limit(self):
        self.write_config(dict(base_config(), max_parallel_workers="2"))
        self.assertEqual(self.start_all(), [A[0], D[0]])
        with open(os.path.join(self.machine.gate, "workers.jsonl"), encoding="utf-8") as f:
            self.assertEqual([json.loads(line)["why"] for line in f], ["there is room"] * 2)
        self.assertIsNone(self.tick())

    def test_a_worker_that_another_automation_just_started_does_not_cost_half_an_hour(self):
        self.another_starts()
        self.assertEqual(self.precheck().returncode, 0)
        self.agent_run()
        self.assertEqual(self.start_all(), [A[0], D[0], E[0]])

    def test_the_wait_for_the_turn_of_another_ends(self):
        self.another_starts()
        with mock.patch.object(state_command, "TURN_SECONDS", 2), \
                mock.patch.object(machine_gate, "PROC", self.machine.proc):
            began = time.monotonic()
            self.assertEqual(state_command.next_bundle(self.home, state_files.State(self.state)), 1)
        self.assertGreaterEqual(time.monotonic() - began, 2)

    def test_without_room_they_stay_queued_and_wake_no_agent_until_there_is_room(self):
        self.assertEqual(self.start()["bundle"][0], A[0])
        self.machine.memory(2.9)
        for _ in range(3):
            self.assertIsNone(self.tick())
        self.assertIn("2 queued bundles stay in the queue: a worker has to wait: less than 3 GB of memory is free (2.9 GB "
                      "free)", self.said)
        self.assertEqual(sorted(b["state"] for b in self.ledger()["bundles"].values()), ["queued", "queued", "running"])
        self.machine.memory(3.1)
        self.assertEqual(self.tick(), [D[0], E[0]])
        self.assertIn("less than 3 GB of memory is free 3", self.machine.report())

    def test_next_says_why_it_starts_none(self):
        self.machine.memory(1)
        r = self.run_script("state.py", "next")
        self.assertEqual((r.returncode, r.stdout, r.stderr),
                         (1, "", "3 queued: a worker has to wait: less than 3 GB of memory is free (1.0 GB free)\n"))

    def test_when_none_runs_one_starts_after_half_an_hour_also_without_room(self):
        self.machine.memory(1)
        self.assertEqual(self.start_all(), [])
        self.assertEqual(self.tick(), [A[0]])
        self.assertIsNone(self.tick())

    def test_a_gate_that_is_broken_lets_them_start_as_before(self):
        self.machine.breaks()
        self.assertEqual(self.start_all(), [A[0], D[0], E[0]])
        self.assertIn("exceptions: gate-failed", self.machine.report())

    def test_memory_that_cannot_be_read_lets_them_start_as_before(self):
        self.machine.memory(fake_machine.UNREADABLE)
        self.assertEqual(self.start_all(), [A[0], D[0], E[0]])
        self.assertIn("exceptions: memory-unreadable", self.machine.report())


if __name__ == "__main__":
    unittest.main()
