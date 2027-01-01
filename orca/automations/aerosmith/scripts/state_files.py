"""The state files of aerosmith: where they are, how a JSON one is read, and the times in them. state_writer.py writes them.
Python standard library only.
"""
import datetime
import json
import os


class State:
    def __init__(self, state_dir):
        self.dir = state_dir
        self.ledger = os.path.join(state_dir, "state.json")  # tickets, tasks, and bundles; the baseline makes it
        self.pending = os.path.join(state_dir, "pending.json")
        self.processing = os.path.join(state_dir, "processing.json")
        self.stop = os.path.join(state_dir, "stop.json")
        self.owner_questions = os.path.join(state_dir, "owner-questions.json")
        self.lock = os.path.join(state_dir, "state.lock")


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def chosen_bundles(state):
    """The ids of the bundles that `jobs.py take` chose for the agent at work, which start before older ones. That agent
    claimed its batch, unless another batch replaced it because the agent took over an hour."""
    return (read_json(state.processing) or read_json(state.pending) or {}).get("first", [])


def utcnow():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def now_iso(timespec="seconds"):
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec=timespec)
