"""A made-up machine for machine_gate.py, for tests that run the real scripts of an Automation.

    machine = fake_machine.FakeMachine(self, free=8)   # GB of free memory. Every script the test starts sees it
    machine.memory(1)                                  # now less than one more worker needs
    machine.cpu(400)                                   # a load average of 4 per CPU over the last 5 minutes
    machine.later(60)                                  # what the gate wrote is now 60 seconds older

Without it, the tests of an Automation set DARK_FACTORY_GATE, so that no worker they start waits for the memory of the
machine they run on.
"""
import contextlib
import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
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
        self.cpu(0)
        env = mock.patch.dict(os.environ, DARK_FACTORY_GATE_DIR=self.gate, DARK_FACTORY_GATE_PROC=self.proc)
        env.start()
        test.addCleanup(env.stop)
        os.environ.pop("DARK_FACTORY_GATE", None)

    def memory(self, free, pressure=0):
        """free: GB, or UNREADABLE. pressure: percent of the time in which something waits for memory."""
        self._write("meminfo", free if free == UNREADABLE else
                    f"MemTotal: {16 * 2 ** 20} kB\nMemAvailable: {int(free * 2 ** 20)} kB\n")
        self._write("pressure/memory", f"some avg10={pressure:.2f} avg60=0.00 avg300=0.00 total=0\n")

    def cpu(self, percent):
        self._write("loadavg", f"0.00 {percent / 100 * os.cpu_count():.2f} 0.00 1/500 12345\n")

    def _write(self, name, text):
        with open(os.path.join(self.proc, name), "w", encoding="ascii") as f:
            f.write(text)

    @contextlib.contextmanager
    def time_flies(self):
        """The clock of the gate runs a hundred times as fast, for a script that waits for its turn."""
        stop = threading.Event()

        def run():
            while not stop.wait(0.1):
                self.later(10)

        clock = threading.Thread(target=run)
        clock.start()
        try:
            yield
        finally:
            stop.set()
            clock.join()

    def later(self, seconds):
        path = os.path.join(self.gate, "worker-turn")
        if not os.path.isfile(path):  # nobody has asked yet, or breaks()
            return
        with open(path, "r+", encoding="utf-8") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            turn = json.loads(f.read() or "null")
            if not turn:
                return
            turn["until"] -= seconds
            for wait in (*turn["no_room"].values(), *turn["waiting"].values()):
                wait["since"] -= seconds
                wait["asked"] -= seconds
            f.seek(0)
            f.truncate()
            json.dump(turn, f)

    def another_starts(self):
        """Somebody else starts a worker."""
        subprocess.run([sys.executable, os.path.join(LIB, "machine_gate.py"), "worker"], stdout=subprocess.DEVNULL,
                       check=True, timeout=60)

    def breaks(self):
        """The gate cannot use its file any more."""
        shutil.rmtree(self.gate, ignore_errors=True)
        os.makedirs(os.path.join(self.gate, "worker-turn"), mode=0o700)

    def report(self):
        return subprocess.run([sys.executable, os.path.join(LIB, "machine_gate.py"), "report"], capture_output=True,
                              text=True, check=True, timeout=60).stdout
