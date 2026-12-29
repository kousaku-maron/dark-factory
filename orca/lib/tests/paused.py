"""Runs a script of an Automation as it is, and tells a test where it stands between two processes.

    PAUSE_DIR=<folder> [PAUSE_AT=<file name>] python3 paused.py <script> [args...]

With PAUSE_AT the process stops right before it first replaces, removes, or appends to the file of that name: it
writes <folder>/paused and goes on once <folder>/go exists. Any process writes <folder>/waiting when the lock is taken.
"""
import builtins
import fcntl
import os
import runpy
import sys
import time

FOLDER, AT = os.environ["PAUSE_DIR"], os.environ.get("PAUSE_AT")
flock, opened = fcntl.flock, open


def mark(name):
    opened(os.path.join(FOLDER, name), "w", encoding="utf-8").close()


def pause(path):
    if os.path.basename(path) == AT and not os.path.exists(os.path.join(FOLDER, "paused")):
        mark("paused")
        while not os.path.exists(os.path.join(FOLDER, "go")):
            time.sleep(0.01)


def pausing(change):
    def changed(*args, **kwargs):
        pause(args[-1])
        return change(*args, **kwargs)
    return changed


def pausing_open(path, mode="r", *args, **kwargs):
    if "a" in mode:
        pause(path)
    return opened(path, mode, *args, **kwargs)


def telling_flock(f, operation):
    try:
        return flock(f, operation | fcntl.LOCK_NB)
    except BlockingIOError:
        mark("waiting")
        return flock(f, operation)


os.replace, os.remove, fcntl.flock = pausing(os.replace), pausing(os.remove), telling_flock
builtins.open = pausing_open
sys.argv = sys.argv[1:]
sys.path.insert(0, os.path.dirname(sys.argv[0]))
# The test that starts it names the script.
# test-reads: nothing
runpy.run_path(sys.argv[0], run_name="__main__")
