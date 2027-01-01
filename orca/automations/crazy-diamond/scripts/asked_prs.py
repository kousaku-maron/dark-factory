"""asked.json: the open PRs whose Orca item has a question of the agent's own that the owner has not answered, such as
whether to run CI again. verifier_questions.py and replies.json know the questions that a script wrote. Python standard
library only.
"""
from __future__ import annotations

import state_files


def _prs(state):
    return (state_files.read_json(state.asked) or {}).get("prs") or {}


def ask(state, writer, key, item, head_sha):
    """Records the question, and forgets those on PRs that are not open any more. Call it with the lock held."""
    still_open = (state_files.read_json(state.seen) or {}).get("prs") or {}
    writer.write_asked({"prs": {**{k: asked for k, asked in _prs(state).items() if k in still_open},
                                key: {"item": item, "head_sha": head_sha, "asked_at": state_files.now_iso()}}})


def answer(state, writer, item):
    """Forgets the questions on the item, and returns the keys of their PRs. Call it with the lock held."""
    prs = _prs(state)
    left = {key: asked for key, asked in prs.items() if asked["item"] != item}
    writer.write_asked({"prs": left} if left else None)
    return sorted(prs.keys() - left.keys())


def since(state, key, head_sha):
    """When the owner was asked about this head of the PR, or None. A question about another head is over."""
    asked = _prs(state).get(key)
    return asked["asked_at"] if asked and asked["head_sha"] == head_sha else None
