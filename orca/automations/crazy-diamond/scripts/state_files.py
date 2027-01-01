"""The state files of crazy-diamond: where they are, how a JSON one is read, and the times in them. verifier_log.py reads
the two JSONL logs, and state_writer.py writes them all. Python standard library only.
"""
from __future__ import annotations

import datetime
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
    "chosen": "chosen.json",
    "stop": "stop.json",
    "owner_questions": "owner-questions.json",
    "asked": "asked.json",
    "verifier_triage": "verifier-triage.jsonl",
    "verifier_questions": "verifier-questions.jsonl",
    "triage_reports": "triage-reports.json",
    "reports": "reports.json",
    "columns": "columns.json",
    "outlook": "outlook.json",
    "replies": "replies.json",
    "reply_notices": "reply-notices.json",
    "issues": "issues.json",
    "reruns": "reruns.json",
}
FILES = tuple(FILE_NAMES)


class State:
    def __init__(self, state_dir):
        self.dir = state_dir
        for name, filename in FILE_NAMES.items():
            setattr(self, name, os.path.join(state_dir, filename))
        self.lock = os.path.join(state_dir, "state.lock")
        self.replies_lock = os.path.join(state_dir, "replies.lock")
        self.reports_lock = os.path.join(state_dir, "reports.lock")
        self.issues_lock = os.path.join(state_dir, "issues.lock")


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def utcnow():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def now_iso():
    return utcnow().isoformat()


def parse_iso(text):
    return datetime.datetime.fromisoformat(text)
