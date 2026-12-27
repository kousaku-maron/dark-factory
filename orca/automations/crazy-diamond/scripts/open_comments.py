"""Which review comments on a PR are not finished yet. No I/O. Python standard library only.

It is worked out in every run from all comments GitHub has and from replies.json, never from what an earlier run told a
worker. So a worker that ended without a reply, a comment from before crazy-diamond, and a deleted comment all come out
right.
"""
from __future__ import annotations

import crazy_diamond
import reply_ledger

CONVERSATION = ("issue_comment", "review")
QUOTE_LENGTH = 8  # a shorter quote has to be a whole line of the comment


def _quotes(answer, comment):
    """Whether the answer quotes a line of the comment or links to it."""
    if comment.url and comment.url in answer:
        return True
    lines = {line.strip() for line in comment.text.splitlines()}
    quoted = [line.strip().lstrip("> ").strip() for line in answer.splitlines() if line.strip().startswith(">")]
    return any(q in lines or (len(q) >= QUOTE_LENGTH and q in comment.text) for q in quoted if q)


def _answers(mine, comment):
    """Whether a comment of the owner answers this one. In a thread every later one does. In the conversation of the PR,
    a later one may be about anything, so it has to say what it is about."""
    if mine.draft or mine.created_at <= comment.updated_at:
        return False
    if mine.type in CONVERSATION and comment.type in CONVERSATION:
        together = True
    else:
        together = mine.thread_id is not None and mine.thread_id == comment.thread_id
    if not together:
        return False
    if reply_ledger.has_any_marker(mine.text):
        return reply_ledger.has_marker(mine.text, comment.id)
    return comment.thread_id is not None or _quotes(mine.text, comment)


def _replied(records, comment):
    """Whether replies.json says that nothing is left to do about the comment as it is now."""
    record = records.get(comment.id)
    return (record is not None and comment.updated_at <= record["comment"]["updated_at"]
            and reply_ledger.step(record) == reply_ledger.SETTLED)


def waiting_for_owner(records):
    """The ids of the comments with a question the owner has not answered, or with an answer no worker has carried out. A
    resolved thread does not end the question: its item is still open."""
    return {cid for cid, record in records.items()
            if reply_ledger.step(record) in (reply_ledger.WAITING, reply_ledger.ANSWERED)}


def find(cfg, viewer, comments, records):
    """{comment id: updated_at} of the comments that count (crazy_diamond.Config.counts) and are not finished. comments are
    all of the PR, and records those of the PR in replies.json."""
    me = crazy_diamond.norm_login(viewer)
    mine = [c for c in comments if crazy_diamond.norm_login(c.author) == me]
    return {c.id: c.updated_at for c in comments
            if cfg.counts(me, c) and not c.closed and not _replied(records, c) and not any(_answers(m, c) for m in mine)}
