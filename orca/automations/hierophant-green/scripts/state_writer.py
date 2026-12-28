"""The one place that writes what hierophant-green saves in <home>/state/hierophant-green/.

`with locked(home) as writer` is the only way to get a writer, so nothing is written without state.lock. Read what a
write depends on inside the same block: another command may have changed it before. Each saved file has one method here,
and dev/lib/check-state-writers.py fails on a write in any other file of scripts/. Python standard library only.
"""
from __future__ import annotations

import contextlib
import os
import shutil

import hierophant  # puts orca/lib on sys.path
from locked_files import LOCK_SECONDS, LockBusy, Writer, holding  # noqa: F401  (callers catch LockBusy)


@contextlib.contextmanager
def locked(home):
    """Holds state.lock exclusively and gives the writer. Do nothing in the block that waits for Slack or another
    process, and do not take the lock a second time in it: that waits for itself."""
    with holding(hierophant.state_path(home, "state.lock"), _Writer(home), LOCK_SECONDS) as writer:
        yield writer


@contextlib.contextmanager
def reading(home, seconds):
    """Holds `lock` while its caller reads Slack into the mirrors, so that two never overlap, or raises LockBusy after
    seconds. It gives no writer: a read takes minutes, and the other commands must not wait for it, so each page is
    written under locked()."""
    with holding(hierophant.state_path(home, "lock"), Writer(), seconds):
        yield


def write_attachment(path, data):
    """Writes the bytes of an attachment to the path an adapter was given. It needs no lock: another run writes only the
    same bytes there, and replacing the whole file never shows a reader half of it."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    tmp = os.path.join(folder, f".tmp-{os.getpid()}")
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


class _Writer(Writer):
    """One method per saved file. Each replaces the whole file, and None deletes it."""

    def __init__(self, home):
        self._home = home

    def write_threads(self, threads):
        self._put(hierophant.state_path(self._home, "threads.json"), {"threads": threads})

    def write_progress(self, data):
        self._put(hierophant.state_path(self._home, "progress.json"), data)

    def write_owners(self, data):
        self._put(hierophant.state_path(self._home, "owners.json"), data)

    def write_mirror(self, reg_id, data):
        self._put(hierophant.mirror_path(self._home, reg_id), data)

    def keep_mirrors(self, reg_ids):
        """Deletes the mirrors of all other registrations, and what a process that died left of a write."""
        folder = hierophant.state_path(self._home, "mirror")
        self._check_lock(folder)
        for name in os.listdir(folder) if os.path.isdir(folder) else ():
            if name not in {f"{reg_id}.json" for reg_id in reg_ids}:
                os.remove(os.path.join(folder, name))

    def write_pending(self, data):
        self._put(hierophant.state_path(self._home, "pending.json"), data)

    def touch_pending(self):
        """Counts the age of pending.json from now, when there is one."""
        path = hierophant.state_path(self._home, "pending.json")
        self._check_lock(path)
        with contextlib.suppress(FileNotFoundError):
            os.utime(path)

    def delete_files(self):
        """Deletes the attachments saved for all registrations."""
        folder = hierophant.files_dir(self._home)
        self._check_lock(folder)
        shutil.rmtree(folder, ignore_errors=True)
