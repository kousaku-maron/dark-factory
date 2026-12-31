"""The one place that writes what harvest saves in its state dir.

`with locked(state) as writer` is the only way to get a writer, so nothing is written without <state>/state.lock. Read
what a write depends on inside the same block: another command may have changed it before. Each saved file has one
method here, and dev/lib/check-state-writers.py fails on a write in any other file of scripts/. Python standard library
only.
"""
from __future__ import annotations

import contextlib
import os

import harvest  # noqa: F401  (puts orca/lib on sys.path)
from locked_files import LOCK_SECONDS, LockBusy, Writer, holding  # noqa: F401  (callers catch LockBusy)


@contextlib.contextmanager
def locked(state):
    """Holds <state>/state.lock exclusively and gives the writer. Do nothing in the block that waits for a network or
    another process, and do not take the lock a second time in it: that waits for itself."""
    with holding(state.lock, _Writer(state), LOCK_SECONDS) as writer:
        yield writer


@contextlib.contextmanager
def one_precheck(state):
    """Holds <state>/precheck.lock for a whole precheck run, or raises LockBusy at once while another run holds it. It
    gives no writer: a run takes minutes, and the other commands must not wait for it, so it writes under locked()."""
    with holding(state.precheck_lock, Writer(), 0):
        yield


class _Writer(Writer):
    """One method per saved file. Each replaces the whole file, and None deletes it."""

    def __init__(self, state):
        self._state = state

    def write_decisions(self, data):
        self._put(self._state.decisions, data)

    def write_observed(self, data):
        self._put(self._state.observed, data)

    def write_seen(self, data):
        self._put(self._state.seen, data)

    def write_last_run(self, data):
        self._put(self._state.last_run, data)

    def write_stop(self, data):
        self._put(self._state.stop, data)

    def write_snapshot(self, text):
        self._put_text(self._state.snapshot, text)

    def write_pending(self, data):
        self._put(self._state.pending, data)

    def write_untold(self, data):
        self._put(self._state.untold, data)

    def write_processing(self, data):
        self._put(self._state.processing, data)

    def claim_pending(self):
        """Makes pending.json the processing.json, whose age counts from now. Raises FileNotFoundError without one."""
        self._check_lock(self._state.processing)
        os.replace(self._state.pending, self._state.processing)
        os.utime(self._state.processing)

    def touch_processing(self):
        """Counts the age of processing.json from now, when there is one."""
        self._check_lock(self._state.processing)
        with contextlib.suppress(FileNotFoundError):
            os.utime(self._state.processing)
