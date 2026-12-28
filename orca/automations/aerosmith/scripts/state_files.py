"""The state files of aerosmith: where they are, how a JSON one is read and written, and the times in them. Python
standard library only.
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


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()
