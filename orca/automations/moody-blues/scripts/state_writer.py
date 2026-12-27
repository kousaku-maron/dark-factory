"""The one place that writes what moody-blues saves: its state files and the verification artifacts.

`with locked(state) as writer` is the only way to get a writer, so nothing is written without <state>/state.lock. Read
what a write depends on inside the same block: another command may have changed it before. Each saved file has one
method here, and dev/lib/check-state-writers.py fails on a write in any other file of scripts/. Python standard library
only.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import tempfile
import time

from artifact_fields import ArtifactExistsError

# Every block under the lock takes milliseconds, and the lock of a process that dies is free. So whoever waits longer
# than this waits for a process that hangs. The Automation kills the precheck after 60 seconds.
LOCK_SECONDS = 10


class LockBusy(Exception):
    """Another process kept the lock for LOCK_SECONDS. Nothing was written in this block."""


@contextlib.contextmanager
def locked(state, *, dry_run=False):
    """Holds <state>/state.lock exclusively and gives the writer. With dry_run there is no lock, and the writer writes
    nothing. Do nothing in the block that waits for a network or another process, and do not take the lock a second time
    in it: that waits for itself."""
    if dry_run:
        yield _Writer(state, dry_run=True)
        return
    os.makedirs(state.dir, exist_ok=True)
    with open(state.lock, "a", encoding="utf-8") as f:
        _wait_for(f, state.lock)
        writer = _Writer(state)
        try:
            yield writer
        finally:
            writer.released = True


def _wait_for(f, path):
    stop_at = time.monotonic() + LOCK_SECONDS
    while True:
        try:
            return fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if time.monotonic() >= stop_at:
                raise LockBusy(f"another process holds {path} for over {LOCK_SECONDS} seconds") from None
            time.sleep(0.02)


class _Writer:
    """One method per saved file. Each replaces the whole file, and None deletes it."""

    def __init__(self, state, *, dry_run=False):
        self._state = state
        self._dry_run = dry_run
        self.released = False

    def write_seen(self, data):
        self._put(self._state.seen, data)

    def write_heads(self, data):
        self._put(self._state.heads, data)

    def write_workers(self, data):
        self._put(self._state.workers, data)

    def write_pending(self, data):
        self._put(self._state.pending, data)

    def write_stop(self, data):
        self._put(self._state.stop, data)

    def write_missing_skills(self, data):
        self._put(self._state.missing_skills, data)

    def write_outlook_unreadable(self, data):
        self._put(self._state.outlook_unreadable, data)

    def write_artifact(self, path, artifact):
        """An artifact never changes once it is saved: raises ArtifactExistsError when the file is there."""
        if os.path.lexists(path):
            raise ArtifactExistsError(f"artifact already exists: {os.path.basename(path)}")
        self._put(path, artifact)

    def _put(self, path, data):
        if self.released:
            raise RuntimeError(f"{path}: written after the lock was released")
        if self._dry_run:
            return
        if data is None:
            _remove(path)
        else:
            _write_json(path, data)


def _write_json(path, data):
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
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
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
