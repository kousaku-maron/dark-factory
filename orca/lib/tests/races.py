"""Runs two commands of an Automation at the same time in an order that is the same in every run.

The first runs through paused.py and stops right before it writes a file. The second runs until it ends or waits for the
lock, and then the first goes on.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time

PAUSED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "paused.py")


def race(test, first, file, second, *, env):
    """Runs second while first is about to write the file. A command is [script, *args], or that and a dict with its
    stdin text. Returns the CompletedProcess of each."""
    marks = tempfile.mkdtemp(prefix="race.")
    test.addCleanup(shutil.rmtree, marks)
    a = start(test, first, dict(env, PAUSE_DIR=marks, PAUSE_AT=file))
    if not until(test, a, os.path.join(marks, "paused")):
        test.fail(f"{first} never wrote {file}: {a.communicate()}")
    b = start(test, second, dict(env, PAUSE_DIR=marks))
    until(test, b, os.path.join(marks, "waiting"))
    with open(os.path.join(marks, "go"), "w", encoding="utf-8"):
        pass
    ended = []
    for process in (a, b):
        out, err = process.communicate(timeout=30)
        test.assertNotIn("Traceback", err)
        ended.append(subprocess.CompletedProcess(process.args, process.returncode, out, err))
    return ended


def start(test, command, env):
    """The process of a command that runs through paused.py."""
    more = command[-1] if isinstance(command[-1], dict) else {}
    argv = command[:-1] if more else command
    process = subprocess.Popen([sys.executable, PAUSED, *argv], env=env, text=True, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    test.addCleanup(process.communicate)
    test.addCleanup(process.kill)
    process.stdin.write(more.get("stdin", ""))
    process.stdin.close()
    process.stdin = None
    return process


def until(test, process, mark):
    """Waits until the process ends or leaves the mark. True when it left the mark."""
    stop_at = time.monotonic() + 30
    while time.monotonic() < stop_at:
        if os.path.exists(mark):
            return True
        if process.poll() is not None:
            return False
        time.sleep(0.01)
    test.fail(f"the process neither ended nor left the mark {os.path.basename(mark)!r}")
