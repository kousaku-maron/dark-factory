"""The one place that writes what moody-blues saves: its state files, the verification artifacts, and the originals of the
reviews.

`with locked(state) as writer` is the only way to get a writer, so nothing is written without <state>/state.lock. Read
what a write depends on inside the same block: another command may have changed it before. Each saved file has one
method here, and dev/lib/check-state-writers.py fails on a write in any other file of scripts/. Python standard library
only.
"""
from __future__ import annotations

import contextlib
import os

import moody_blues  # noqa: F401  (puts orca/lib on sys.path)
from artifact_fields import ArtifactExistsError
from locked_files import LOCK_SECONDS, LockBusy, Writer, holding  # noqa: F401  (callers catch LockBusy)


@contextlib.contextmanager
def locked(state, *, dry_run=False, seconds=None):
    """Holds <state>/state.lock exclusively and gives the writer. With dry_run there is no lock, and the writer writes
    nothing. seconds is how long to wait for the lock, LOCK_SECONDS by default. Do nothing in the block that waits for a
    network or another process, and do not take the lock a second time in it: that waits for itself."""
    if dry_run:
        yield _Writer(state, dry_run=True)
        return
    with holding(state.lock, _Writer(state), LOCK_SECONDS if seconds is None else seconds) as writer:
        yield writer


@contextlib.contextmanager
def sending(state):
    """Holds <state>/reports.lock, for the one process that writes reports to Notion, or raises LockBusy at once when
    another has it. It is held while Notion is waited for, so it is not state.lock and gives no writer."""
    with holding(state.reports_lock, Writer(), 0):
        yield


class _Writer(Writer):
    """One method per saved file. Each replaces the whole file, and None deletes it."""

    def __init__(self, state, *, dry_run=False):
        self._state = state
        self._dry_run = dry_run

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

    def write_reports(self, data):
        """What report_queue.py says about each report."""
        self._put(self._state.reports, data)

    def write_columns(self, data):
        """The record of report_columns.py, while the columns in Notion are wrong."""
        self._put(self._state.columns, data)

    def write_blood_counts(self, data):
        """What blood_trial.py counted for each of the last builds of the Blood program."""
        self._put(self._state.blood_counts, data)

    def write_blood_cases(self, data):
        """The first decisions in which the Blood program gave blood_trial.py another answer, or none."""
        self._put(self._state.blood_cases, data)

    def write_artifact(self, path, artifact):
        """An artifact never changes once it is saved: raises ArtifactExistsError when the file is there."""
        if os.path.lexists(path):
            raise ArtifactExistsError(f"artifact already exists: {os.path.basename(path)}")
        self._put(path, artifact)

    def write_original(self, path, text):
        """What a review printed never changes either: raises ArtifactExistsError when the file is there."""
        if os.path.lexists(path):
            raise ArtifactExistsError(f"original already exists: {path}")
        self._put_text(path, text)

    def _put(self, path, data):
        if not self._dry_run:
            super()._put(path, data)

    def _put_text(self, path, text):
        if not self._dry_run:
            super()._put_text(path, text)
