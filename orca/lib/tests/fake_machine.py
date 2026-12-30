"""A made-up machine for machine_gate.py, for tests that run the real scripts of an Automation.

    machine = fake_machine.FakeMachine(self, free=8)   # GB of free memory. Every script the test starts sees it
    machine.memory(1)                                  # now less than one more worker needs
    machine.later(60)                                  # what the gate wrote is now 60 seconds older

Without it, the tests of an Automation set DARK_FACTORY_GATE, so that no worker they start waits for the memory of the
machine they run on.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from unittest import mock

LIB = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
UNREADABLE = "nothing here\n"


class FakeMachine:
    def __init__(self, test, free):
        folder = tempfile.mkdtemp(prefix="machine.")
        test.addCleanup(shutil.rmtree, folder)
        self.gate, self.proc = os.path.join(folder, "gate"), os.path.join(folder, "proc")
        os.makedirs(os.path.join(self.proc, "pressure"))
        self.memory(free)
        env = mock.patch.dict(os.environ, DARK_FACTORY_GATE_DIR=self.gate, DARK_FACTORY_GATE_PROC=self.proc)
        env.start()
        test.addCleanup(env.stop)
        os.environ.pop("DARK_FACTORY_GATE", None)

    def memory(self, free, pressure=0):
        """free: GB, or UNREADABLE. pressure: percent of the time in which something waits for memory."""
        self._write("meminfo", free if free == UNREADABLE else
                    f"MemTotal: {16 * 2 ** 20} kB\nMemAvailable: {int(free * 2 ** 20)} kB\n")
        self._write("pressure/memory", f"some avg10={pressure:.2f} avg60=0.00 avg300=0.00 total=0\n")

    def _write(self, name, text):
        with open(os.path.join(self.proc, name), "w", encoding="ascii") as f:
            f.write(text)

    def later(self, seconds):
        path = os.path.join(self.gate, "worker-turn")
        with open(path, encoding="utf-8") as f:
            turn = json.load(f)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({k: v - seconds if k != "who" and v else v for k, v in turn.items()}, f)

    def breaks(self):
        """The gate cannot use its file any more."""
        shutil.rmtree(self.gate, ignore_errors=True)
        os.makedirs(os.path.join(self.gate, "worker-turn"), mode=0o700)

    def report(self):
        return subprocess.run([sys.executable, os.path.join(LIB, "machine_gate.py"), "report"], capture_output=True,
                              text=True, check=True, timeout=60).stdout
