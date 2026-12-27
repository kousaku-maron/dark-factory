"""What the state_writer.py of each Automation is built on: a lock that nobody waits for without end, a writer that is of
no use without it, and files that are replaced as a whole.

Only a state_writer.py imports this, because it has no idea of whose file it writes. dev/lib/check-state-writers.py
fails on another import. Python standard library only.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import tempfile
import time

# For a lock whose blocks all take milliseconds. The lock of a process that dies is free, so whoever waits longer than
# this waits for a process that hangs. An Automation may kill its precheck after 60 seconds.
LOCK_SECONDS = 10


class LockBusy(Exception):
    """Another process kept the lock for the whole time. Nothing was written in this block."""


class Writer:
    """The base of what a locked block gets. The state_writer.py adds one method for each file it saves."""

    released = False

    def _check_lock(self, path):
        if self.released:
            raise RuntimeError(f"{path}: written after the lock was released")

    def _put(self, path, data):
        """Replaces the whole file, and None deletes it."""
        if data is None:
            self._check_lock(path)
            _remove(path)
        else:
            self._put_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")

    def _put_text(self, path, text):
        """Replaces the whole file with the text."""
        self._check_lock(path)
        _write_text(path, text)


@contextlib.contextmanager
def holding(path, writer, seconds):
    """Holds the lock file at path exclusively and gives the writer, or raises LockBusy after seconds."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        _wait_for(f, path, seconds)
        try:
            yield writer
        finally:
            writer.released = True


def _wait_for(f, path, seconds):
    stop_at = time.monotonic() + seconds
    while True:
        try:
            return fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if time.monotonic() >= stop_at:
                raise LockBusy(f"another process holds {path} for over {seconds} seconds") from None
            time.sleep(0.02)


def _write_text(path, text):
    """Writes atomically: temp file in the same folder with fsync, os.replace, and directory fsync."""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=parent,
            prefix=".tmp-",
            delete=False,
        ) as f:
            tmp = f.name
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        tmp = None
        _fsync_dir(parent)
    finally:
        if tmp is not None:
            _remove(tmp)


def _fsync_dir(path):
    dir_fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def _remove(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
