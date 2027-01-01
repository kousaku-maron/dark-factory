"""The one place that writes what crazy-diamond saves: its state files, the two verifier logs, and replies.json.

`with locked(state) as writer` and `with locked_replies(state) as writer` are the only ways to get a writer, so nothing
is written without the lock of its file. Read what a write depends on inside the same block: another command may have
changed it before. Each saved file has one method here, and dev/lib/check-state-writers.py fails on a write in any
other file of scripts/. Python standard library only.
"""
from __future__ import annotations

import contextlib
import json
import os

import crazy_diamond  # noqa: F401  (puts orca/lib on sys.path)
from locked_files import LOCK_SECONDS, LockBusy, Writer, holding  # noqa: F401  (callers catch LockBusy)

# The holder of replies.lock talks to GitHub, and one call may take a minute (reply_github.TIMEOUT_SECONDS). So this
# leaves room for a few slow ones, and stays under the 10 minutes an agent may give a command.
REPLIES_LOCK_SECONDS = 5 * 60


@contextlib.contextmanager
def locked(state, *, dry_run=False):
    """Holds <state>/state.lock exclusively and gives the writer of every file but replies.json. Do nothing in the block
    that waits for a network or another process, and do not take the lock a second time in it: that waits for itself.
    With dry_run there is no lock, which would be a file, and no writer."""
    if dry_run:
        yield None
        return
    with holding(state.lock, _Writer(state), LOCK_SECONDS) as writer:
        yield writer


@contextlib.contextmanager
def locked_replies(state):
    """Holds <state>/replies.lock exclusively and gives the writer of replies.json. It is a lock of its own, so that
    only another replies.py waits while this one writes to GitHub. The precheck only reads the file."""
    with holding(state.replies_lock, _RepliesWriter(state), REPLIES_LOCK_SECONDS) as writer:
        yield writer


@contextlib.contextmanager
def sending(state):
    """Holds <state>/reports.lock for the one process that writes pages to Notion, or raises LockBusy at once when another
    one does. It gives no writer: what became of a page is saved under state.lock."""
    with holding(state.reports_lock, Writer(), 0):
        yield


@contextlib.contextmanager
def opening_issues(state):
    """Holds <state>/issues.lock for the one process that opens issues, or raises LockBusy at once when another one does.
    As in sending, what became of an issue is saved under state.lock."""
    with holding(state.issues_lock, Writer(), 0):
        yield


def write_text(path, text):
    """Writes a file the caller of a command named, such as --comment-file. It is no state, so it needs no lock."""
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class _Writer(Writer):
    """One method per saved file. A JSON file is replaced as a whole, and None deletes it."""

    def __init__(self, state):
        self._state = state

    def write_seen(self, data):
        self._put(self._state.seen, data)

    def write_heads(self, data):
        self._put(self._state.heads, data)

    def write_holds(self, data):
        self._put(self._state.holds, data)

    def write_workers(self, data):
        self._put(self._state.workers, data)

    def write_rounds(self, data):
        self._put(self._state.rounds, data)

    def write_pending(self, data):
        self._put(self._state.pending, data)

    def write_processing(self, data):
        self._put(self._state.processing, data)

    def claim_pending(self):
        """Makes pending.json the processing.json, whose age counts from now. Raises FileNotFoundError without one."""
        self._check_lock(self._state.processing)
        os.replace(self._state.pending, self._state.processing)
        os.utime(self._state.processing)

    def write_abandoned(self, data):
        """A processing.json that no agent works on, so it is as old as that of one that died."""
        self.write_processing(data)
        if data is not None:
            os.utime(self._state.processing, (0, 0))

    def write_chosen(self, data):
        """The PRs that dark-factory lets `state.py next` start one worker on, with the id of the last take of PRs. None for
        a bot that decides itself."""
        self._put(self._state.chosen, data)

    def write_stop(self, data):
        self._put(self._state.stop, data)

    def write_owner_questions(self, data):
        self._put(self._state.owner_questions, data)

    def write_asked(self, data):
        self._put(self._state.asked, data)

    def write_triage_reports(self, data):
        self._put(self._state.triage_reports, data)

    def write_reports(self, data):
        self._put(self._state.reports, data)

    def write_columns(self, data):
        self._put(self._state.columns, data)

    def write_outlook(self, data):
        self._put(self._state.outlook, data)

    def write_reply_notices(self, data):
        self._put(self._state.reply_notices, data)

    def write_issues(self, data):
        self._put(self._state.issues, data)

    def write_reruns(self, data):
        self._put(self._state.reruns, data)

    def append_triage(self, entries):
        self._append(self._state.verifier_triage, entries)

    def append_questions(self, lines):
        self._append(self._state.verifier_questions, lines)

    def _append(self, path, entries):
        """Appends the entries as JSONL lines in one flushed, fsynced write. A line a crash cut off stays a line of
        its own, so it does not swallow the first entry."""
        self._check_lock(path)
        text = "".join(json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
                       for entry in entries)
        with open(path, "ab+") as f:
            if f.tell():
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":
                    text = "\n" + text
            f.write(text.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())


class _RepliesWriter(Writer):
    def __init__(self, state):
        self._state = state

    def write_replies(self, ledger):
        self._put(self._state.replies, ledger)
