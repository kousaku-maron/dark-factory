"""Runs a script of moody-blues as it is, and tells a test where it stands between two processes.

    PAUSE_DIR=<folder> [PAUSE_AT=<file name>] python3 paused.py <script> [args...]

With PAUSE_AT the process stops right before it first replaces or removes the file of that name: it writes
<folder>/paused and goes on once <folder>/go exists. Any process writes <folder>/waiting when the lock is taken.
"""
import fcntl
import os
import runpy
import sys
import time

FOLDER, AT = os.environ["PAUSE_DIR"], os.environ.get("PAUSE_AT")
flock = fcntl.flock


def mark(name):
    open(os.path.join(FOLDER, name), "w", encoding="utf-8").close()


def pausing(change):
    def changed(*args, **kwargs):
        if os.path.basename(args[-1]) == AT and not os.path.exists(os.path.join(FOLDER, "paused")):
            mark("paused")
            while not os.path.exists(os.path.join(FOLDER, "go")):
                time.sleep(0.01)
        return change(*args, **kwargs)
    return changed


def telling_flock(f, operation):
    try:
        return flock(f, operation | fcntl.LOCK_NB)
    except BlockingIOError:
        mark("waiting")
        return flock(f, operation)


os.replace, os.remove, fcntl.flock = pausing(os.replace), pausing(os.remove), telling_flock
sys.argv = sys.argv[1:]
sys.path.insert(0, os.path.dirname(sys.argv[0]))
runpy.run_path(sys.argv[0], run_name="__main__")
