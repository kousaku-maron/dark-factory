"""The state files of crazy-diamond: where they are, how a JSON one is read and written, the lock, and the times in
them. The two JSONL logs are read and written in verifier_log.py. Python standard library only.
"""
from __future__ import annotations

import contextlib
import datetime
import fcntl
import json
import os

FILE_NAMES = {
    "seen": "seen.json",
    "heads": "heads.json",
    "holds": "holds.json",
    "workers": "workers.json",
    "rounds": "rounds.json",
    "pending": "pending.json",
    "processing": "processing.json",
    "stop": "stop.json",
    "verifier_triage": "verifier-triage.jsonl",
    "verifier_questions": "verifier-questions.jsonl",
    "triage_reports": "triage-reports.json",
    "outlook": "outlook.json",
    "replies": "replies.json",
    "reply_notices": "reply-notices.json",
}
FILES = tuple(FILE_NAMES)


class State:
    def __init__(self, state_dir):
        self.dir = state_dir
        for name, filename in FILE_NAMES.items():
            setattr(self, name, os.path.join(state_dir, filename))
        self.lock = os.path.join(state_dir, "state.lock")


@contextlib.contextmanager
def locked(state):
    """Holds <state>/state.lock exclusively: read-modify-write of workers.json, holds.json, and rounds.json."""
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
    """Writes atomically: a temp file in the same folder, then os.replace."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def remove(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def utcnow():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def now_iso():
    return utcnow().isoformat()


def parse_iso(text):
    return datetime.datetime.fromisoformat(text)
