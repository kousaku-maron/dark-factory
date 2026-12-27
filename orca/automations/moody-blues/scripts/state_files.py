"""The state files of moody-blues: where they are, how they are read and written, and the lock that guards them.
Python standard library only.
"""
from __future__ import annotations

import contextlib
import dataclasses
import datetime
import fcntl
import json
import os
import tempfile

FILES = ("seen", "heads", "workers", "pending", "stop", "missing_skills", "outlook_unreadable")
RUNNING, FAILED = "running", "failed"  # the state of a workers.json record


@dataclasses.dataclass(frozen=True)
class State:
    dir: str
    seen: str
    heads: str
    workers: str
    pending: str
    stop: str
    missing_skills: str
    outlook_unreadable: str
    lock: str

    @classmethod
    def from_dir(cls, state_dir):
        return cls(
            dir=state_dir,
            seen=os.path.join(state_dir, "seen.json"),
            heads=os.path.join(state_dir, "heads.json"),
            workers=os.path.join(state_dir, "workers.json"),
            pending=os.path.join(state_dir, "pending.json"),
            stop=os.path.join(state_dir, "stop.json"),
            missing_skills=os.path.join(state_dir, "missing_skills.json"),
            outlook_unreadable=os.path.join(state_dir, "outlook_unreadable.json"),
            lock=os.path.join(state_dir, "state.lock"),
        )


def fsync_dir(path):
    dir_fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


@contextlib.contextmanager
def locked(state):
    """Holds <state>/state.lock exclusively: read-modify-write of workers.json and pending.json."""
    os.makedirs(state.dir, exist_ok=True)
    with open(state.lock, "a", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def write_json(path, data):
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
        fsync_dir(parent)
    finally:
        if tmp is not None:
            remove(tmp)


def remove(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def failed_record(record, now):
    """The workers.json record after a worker on record ended without an artifact for its head."""
    return {"state": FAILED, "head_sha": record["head_sha"], "failures": record.get("failures", 0) + 1,
            "failed_at": now.isoformat()}


def utcnow():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def now_iso():
    return utcnow().isoformat()
