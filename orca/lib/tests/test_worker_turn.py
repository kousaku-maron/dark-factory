"""How long an agent waits for the turn of its worker, on a made-up machine (fake_machine.py)."""
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..")]
import fake_machine  # noqa: E402
import machine_gate  # noqa: E402
import worker_turn  # noqa: E402


class WaitForTurn(unittest.TestCase):
    def setUp(self):
        self.machine = fake_machine.FakeMachine(self, free=8)
        proc = mock.patch.object(machine_gate, "PROC", self.machine.proc)
        proc.start()
        self.addCleanup(proc.stop)

    def seconds(self):
        began = time.monotonic()
        worker_turn.wait_for_turn("me")
        return time.monotonic() - began

    def may_start(self):
        return machine_gate.ask_for_worker(machine_gate.START, "me").start

    def test_it_lasts_until_the_minute_after_another_start_is_over(self):
        self.machine.another_starts()
        with self.machine.time_flies():
            self.assertLess(self.seconds(), 30)
        self.assertTrue(self.may_start())

    def test_it_ends_also_when_the_turn_does_not_come(self):
        self.machine.another_starts()
        with mock.patch.object(worker_turn, "TURN_SECONDS", 2):
            self.assertGreaterEqual(self.seconds(), 2)
        self.assertFalse(self.may_start())

    def test_there_is_none_without_room_or_behind_one_that_waited_longer(self):
        self.machine.another_starts()
        self.machine.memory(1)
        self.assertLess(self.seconds(), 1)
        self.machine.memory(8)
        first = subprocess.run([sys.executable, machine_gate.__file__, "worker", "--who", "first"],
                               stdout=subprocess.DEVNULL, timeout=60, check=False)
        self.assertEqual(first.returncode, 1)
        self.assertLess(self.seconds(), 1)


if __name__ == "__main__":
    unittest.main()
