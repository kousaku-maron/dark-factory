"""What the owner was asked when crazy-diamond does not go on with a PR by itself: at a round limit, and after it lost too
many workers in a row. Each is in owner-questions.json, so that the owner is reminded until they answer (reminders.py).
Python standard library only.
"""
from __future__ import annotations

import state_files
import state_writer

import reminders

KINDS = (LIMIT_REACHED, WORKER_LOST) = ("limit_reached", "worker_lost")  # of the events that ask one


def find(state, ev, item, prompt):
    """The question that the owner was asked about this event on the item, or raises reminders.NotAsked. Call it without
    the lock."""
    pr = ev["pr"]["key"]
    return dict(reminders.find_question(item, prompt), kind=ev["kind"], pr=pr, **(
        {k: ev["detail"][k] for k in ("bucket", "head_sha")} if ev["kind"] == LIMIT_REACHED
        else {"pr_was_open": pr in _prs(state.seen)}))


def of(state):
    """The reminders of crazy-diamond, by its state files as they are now."""
    seen, rounds, workers = _prs(state.seen), _prs(state.rounds), state_files.read_json(state.workers, {}) or {}

    def stands(_, question):
        pr = question["pr"]
        if question["kind"] == LIMIT_REACHED:  # a reset takes the note away, and so does the end of the PR
            return (rounds.get(pr) or {}).get("limit_notified", {}).get(question["bucket"]) == question["head_sha"]
        return pr not in workers and (pr in seen or not question["pr_was_open"])
    return reminders.Reminders(state, state_writer.locked, ("stop", "columns"), stands)


def _prs(path):
    return (state_files.read_json(path) or {}).get("prs") or {}
