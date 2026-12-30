"""The state files of moody-blues: where they are and how they are read. state_writer.py writes them.
Python standard library only.
"""
from __future__ import annotations

import dataclasses
import datetime
import json
import os

FILES = ("seen", "heads", "workers", "pending", "stop", "missing_skills", "outlook_unreadable", "reports", "columns")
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
    reports: str
    columns: str
    lock: str
    reports_lock: str
    blood_counts: str  # these two are not in FILES, because the agent does not need them
    blood_cases: str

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
            reports=os.path.join(state_dir, "reports.json"),
            columns=os.path.join(state_dir, "columns.json"),
            lock=os.path.join(state_dir, "state.lock"),
            reports_lock=os.path.join(state_dir, "reports.lock"),
            blood_counts=os.path.join(state_dir, "blood_counts.json"),
            blood_cases=os.path.join(state_dir, "blood_cases.json"),
        )


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def failed_record(record, now):
    """The workers.json record after a worker on record ended without an artifact for its head."""
    return {"state": FAILED, "head_sha": record["head_sha"], "failures": record.get("failures", 0) + 1,
            "failed_at": now.isoformat()}


def utcnow():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def now_iso():
    return utcnow().isoformat()
