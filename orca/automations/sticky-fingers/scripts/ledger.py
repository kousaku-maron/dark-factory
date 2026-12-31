"""ledger.json: which commits the owner was asked about, and what is under way. What the owner answered is only on the
Orca item (merge_question.py).

    {"owner/repo#41": {"item": 12,                        the open Orca item of the PR, or null
                       "ready": {"sha", "base", "since"},  since when it could be merged, until the owner is asked, or null
                       "asked": {"<sha>": <when>},         the newest question last
                       "taken": {"action", "sha", "at"}}}  the job that an agent got and did not finish yet, or null

An entry with something in `asked` stays for good, so that no commit is asked about twice. Python standard library only.
"""
from __future__ import annotations

import contextlib

import state_writer
from sticky_fingers import now, read_json


def key_of(name):
    """GitHub does not tell upper from lower case in "OWNER/REPO#41"."""
    return name.lower()


def new_entry():
    return {"item": None, "ready": None, "asked": {}, "taken": None}


def read(state):
    return read_json(state.ledger) or {}


def entry_of(state, name):
    return read(state).get(key_of(name)) or new_entry()


@contextlib.contextmanager
def editing(state, name):
    """The entry of this PR. It is saved when the block ends without an exception."""
    with state_writer.locked(state) as writer:
        prs = read(state)
        entry = prs.setdefault(key_of(name), new_entry())
        yield entry
        writer.write_ledger(prs)


def was_asked(entry, sha):
    entry["asked"].setdefault(sha, now().isoformat())
    entry.update(ready=None, taken=None)
