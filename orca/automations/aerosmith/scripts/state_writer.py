"""The one place that writes what aerosmith saves in its state dir.

`with locked(state) as writer` is the only way to get a writer, so nothing is written without <state>/state.lock. Read
what a write depends on inside the same block: another command may have changed it before. Each saved file has one
method here, and dev/lib/check-state-writers.py fails on a write in any other file of scripts/. Python standard library
only.
"""
from __future__ import annotations

import contextlib
import os

import aerosmith  # noqa: F401  (puts orca/lib on sys.path)
from locked_files import LOCK_SECONDS, LockBusy, Writer, holding  # noqa: F401  (callers catch LockBusy)


@contextlib.contextmanager
def locked(state):
    """Holds <state>/state.lock exclusively and gives the writer. Do nothing in the block that waits for a network or
    another process, and do not take the lock a second time in it: that waits for itself."""
    with holding(state.lock, _Writer(state), LOCK_SECONDS) as writer:
        yield writer


class _Writer(Writer):
    """One method per saved file. Each replaces the whole file, and None deletes it."""

    def __init__(self, state):
        self._state = state

    def write_ledger(self, data):
        self._put(self._state.ledger, data)

    def write_pending(self, data):
        self._put(self._state.pending, data)

    def write_processing(self, data):
        self._put(self._state.processing, data)

    def claim_pending(self):
        """Makes pending.json the processing.json, whose age counts from now. Raises FileNotFoundError without one."""
        self._check_lock(self._state.processing)
        os.replace(self._state.pending, self._state.processing)
        os.utime(self._state.processing)

    def write_stop(self, data):
        self._put(self._state.stop, data)

    def write_owner_questions(self, data):
        self._put(self._state.owner_questions, data)
