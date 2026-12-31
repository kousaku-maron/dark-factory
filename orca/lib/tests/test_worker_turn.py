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

    def wait_while(self, happens):
        """Waits as "me" on a clock that only its own sleep moves. happens: {second of the wait: what others do then}."""
        clock = mock.Mock(now=0)

        def sleep(seconds):
            clock.now += seconds
            self.machine.later(seconds)
            happens.get(clock.now, lambda: None)()

        with mock.patch.object(worker_turn, "time", mock.Mock(monotonic=lambda: clock.now, sleep=sleep)):
            worker_turn.wait_for_turn("me")
        return clock.now

    def test_one_that_asks_during_the_wait_comes_after_it(self):
        def other_asks():
            return machine_gate.ask_for_worker(machine_gate.RESERVE, "other").start

        self.machine.another_starts()
        self.assertGreater(self.wait_while({10: other_asks, 40: other_asks}), 50)
        self.assertFalse(other_asks())
        self.assertTrue(self.may_start())
        self.assertFalse(other_asks())
        self.machine.later(machine_gate.LIMITS.start_gap)
        self.assertTrue(other_asks())

    def test_the_half_hour_without_room_counts_on(self):
        def starts_although_idle():
            return machine_gate.ask_for_worker(machine_gate.START, "me", idle=True).start

        self.machine.memory(1)
        self.assertFalse(starts_although_idle())
        self.machine.later(machine_gate.LIMITS.worker_longest_wait - 60)
        self.assertEqual(self.wait_while({}), 0)
        self.assertFalse(starts_although_idle())
        self.machine.later(60)
        self.assertTrue(starts_although_idle())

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
