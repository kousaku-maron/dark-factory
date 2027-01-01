#!/usr/bin/env python3
"""What the agent of sticky-fingers does to an Orca item and to GitHub. Nothing else asks, and nothing else merges.

    actions.py [--home DIR] ask <OWNER/REPO#N> <sha> --text-file <json>
                                       asks the owner on the PR's item whether to merge this commit, unless the item has
                                       that question already. The JSON has "changes", "before", "after", and "notes"
    actions.py [--home DIR] merge <OWNER/REPO#N> <sha>
                                       merges this commit when the owner's newest answer on the item says so and the PR
                                       can still be merged. Otherwise it writes on the item why it did not
    actions.py [--home DIR] answered <item>
                                       prints what the owner answered on the item, and what is left to do about it
    actions.py [--home DIR] close <OWNER/REPO#N>
                                       closes the item of a PR that is merged or closed

Each one can run again after it died at any point. Exit codes: 0 done, or nothing left to do; 1 GitHub or Orca failed, and a
later job tries again; 2 usage or a text that cannot be used; 3 the owner has not allowed this merge.
"""
from __future__ import annotations

import json
import re
import sys
import time

import github
import ledger
import merge_question
import orca_items
import readiness
import state_writer
import sticky_fingers
from merge_question import FIELDS, MAX_FIELD, MERGE

USAGE = __doc__.split("\n\n", 1)[1]
# GitHub begins to compute whether a PR can be merged when somebody asks.
LOOKS, PAUSE_SECONDS = 4, 2


class BadInput(Exception):
    pass


class NotAllowed(Exception):
    """The owner has not said that this commit shall be merged."""


def split(cfg, name):
    """(the repository as the config writes it, the number)"""
    match = re.fullmatch(r"([^#]+)#([1-9][0-9]*)", name)
    repository = match and next((r for r in cfg.repositories if r.lower() == match[1].lower()), None)
    if not repository:
        raise BadInput(f"{name} is not OWNER/REPO#N of a repository in the config")
    return repository, int(match[2])


def read_text(path):
    try:
        with open(path, encoding="utf-8") as f:
            text = json.load(f)
    except (OSError, ValueError) as e:
        raise BadInput(f"{path}: {e}") from None
    names = [name for name, _ in FIELDS]
    if not isinstance(text, dict) or sorted(text) != sorted(names):
        raise BadInput(f"{path}: must be an object with exactly {', '.join(names)}")
    wrong = [n for n in names if not isinstance(text[n], str) or not text[n].strip() or len(text[n]) > MAX_FIELD]
    if wrong:
        raise BadInput(f"{path}: {', '.join(wrong)} must be a text of 1 to {MAX_FIELD} characters")
    return text


def look_at(repository, number):
    for left in reversed(range(LOOKS)):
        look = readiness.look(github.one_pr(repository, number))
        if look.verdict != readiness.UNKNOWN or not left:
            return look
        time.sleep(PAUSE_SECONDS)


# ---------------------------------------------------------------- ask

def ask(cfg, state, name, sha, text):
    entry = ledger.entry_of(state, name)
    look = look_at(*split(cfg, name))
    if look.pr.sha == sha and ledger.asked_at(entry, look.pr):
        return "the owner was asked about this commit before"
    if look.pr.sha != sha or look.verdict != readiness.READY:
        with ledger.editing(state, name) as entry:
            entry["taken"] = None
        return "not asked: " + ("the PR has a new commit" if look.pr.sha != sha else f"it cannot be merged now ({look.verdict})")
    number, events = _item_of(state, name, look.pr, entry["item"])
    if not merge_question.is_asked(events, look.pr):
        orca_items.ask(number, merge_question.comment(look, text), merge_question.prompt(look.pr.number, sha),
                       merge_question.OPTIONS)
    with ledger.editing(state, name) as entry:
        ledger.was_asked(entry, look.pr)
    return f"asked on item {number}"


def _item_of(state, name, pr, number):
    """(the number, the events) of the PR's open item, which is added when there is none. It links the ledger, not the PR:
    the other stations ask on the item that links the PR, and read_answer() looks only at the newest question."""
    if number:
        item = orca_items.show(number)
        if item.is_open:
            return number, item.events
    title = merge_question.title(pr)
    number = orca_items.find(state.ledger, title) or orca_items.add(state.ledger, title, merge_question.DONE_MEANS)
    with ledger.editing(state, name) as entry:
        entry["item"] = number
    return number, orca_items.show(number).events


# ---------------------------------------------------------------- merge

def merge(cfg, state, name, sha):
    repository, number = split(cfg, name)
    entry = ledger.entry_of(state, name)
    item, reopened = entry["item"], entry["reopened"]
    if item is None:
        raise NotAllowed(f"{name} has no open item, so the owner was not asked")
    _allowed_target(item, name, number, sha, reopened)
    look = look_at(repository, number)
    if look.pr.state == github.MERGED:
        return _finish(state, name, item, merge_question.ALREADY_MERGED)
    if why := _moved_on(look.pr, sha, reopened):
        return _refuse(state, name, item, merge_question.moved(why))
    # They may say wait meanwhile
    if _allowed_target(item, name, number, sha, look.pr.reopened) != merge_question.target_line(look.pr.base):
        return _refuse(state, name, item, merge_question.other_target(look.pr.base))
    if look.verdict == readiness.UNKNOWN:
        raise github.GhError("api", "GitHub still computes whether the PR can be merged")
    if look.verdict != readiness.READY:
        return _refuse(state, name, item, merge_question.refused(merge_question.WHY_NOT[look.verdict]))
    try:
        github.merge(look.pr, sha, cfg.merge_method)
    except github.MergeRefused as e:
        after = github.one_pr(repository, number)
        if after.state != github.MERGED:
            why = _moved_on(after, sha, reopened)
            return _refuse(state, name, item,
                           merge_question.moved(why) if why else merge_question.refused(merge_question.by_github(e)))
    return _finish(state, name, item, merge_question.MERGED_IT)


def _moved_on(pr, sha, reopened):
    """Why the question about this commit since this reopening is not about the PR any more, or None."""
    if pr.sha != sha:
        return merge_question.NEW_COMMIT
    return merge_question.REOPENED if pr.reopened != reopened else None


def _allowed_target(item, name, number, sha, reopened):
    """The target that the item showed when the owner said yes to this commit. Raises NotAllowed when their newest word is
    not a yes."""
    now = orca_items.show(item)
    answer = merge_question.read_answer(now.events, name, number, sha, reopened)
    if not now.is_open or answer.choice != MERGE:
        raise NotAllowed(f"item {item} does not say that {sha} shall be merged ({answer.choice if now.is_open else 'closed'})")
    return answer.target


def _refuse(state, name, item, comment):
    """The comment uses up the owner's answer, so it needs no other record."""
    orca_items.rest(item, comment)
    with ledger.editing(state, name) as entry:
        entry["taken"] = None
    return f"not merged, and item {item} says why"


def _finish(state, name, item, reason):
    if orca_items.show(item).is_open:
        orca_items.close(item, reason)
    with ledger.editing(state, name) as entry:
        entry.update(item=None, taken=None)
    return f"item {item} is closed: {reason}"


# ---------------------------------------------------------------- the rest

def close(cfg, state, name):
    pr = github.one_pr(*split(cfg, name))
    item = ledger.entry_of(state, name)["item"]
    if item is None or pr.state == github.OPEN:
        with ledger.editing(state, name) as entry:
            entry["taken"] = None
        return "nothing to close"
    return _finish(state, name, item, merge_question.ENDED[pr.state])


def answered(cfg, state, item):
    found = next(((key, e) for key, e in ledger.read(state).items() if str(e["item"]) == item and e["asked"]), None)
    if not found:
        return f"item {item} has no question of sticky-fingers"
    name, sha, reopened = found[0], list(found[1]["asked"])[-1], found[1]["reopened"]
    repository, number = split(cfg, name)
    choice = merge_question.read_answer(orca_items.show(item).events, name, number, sha, reopened).choice
    if choice == merge_question.LATER:
        orca_items.rest(item, merge_question.postponed())
        return "the owner wants to wait. Nothing is left to do"
    if choice == MERGE:
        if why := _moved_on(github.one_pr(repository, number), sha, reopened):
            return _refuse(state, name, item, merge_question.moved(why))
        return "the owner said merge. dark-factory starts the merge as a job of its own. Do nothing"
    if choice == merge_question.OTHER_WORDS:
        return f"the owner picked no option. Answer their words on the item. Only the words {MERGE} alone allow the merge"
    return "nothing is left to do"


COMMANDS = {"ask": (ask, 3), "merge": (merge, 2), "answered": (answered, 1), "close": (close, 1)}


def run(argv):
    home, rest = sticky_fingers.home_arg(argv)
    if len(rest) == 5 and rest[0] == "ask" and rest[3] == "--text-file":
        rest = [*rest[:3], read_text(rest[4])]
    command, count = COMMANDS.get(rest[0] if rest else "", (None, 0))
    if command is None or len(rest) != count + 1:
        raise BadInput(USAGE)
    cfg, state = sticky_fingers.load_config(home), sticky_fingers.State(home)
    with state_writer.acting_outside(state):
        return command(cfg, state, *rest[1:])


def main(argv):
    try:
        print(run(argv))
        return 0
    except (BadInput, sticky_fingers.ConfigError) as e:
        code, why = 2, e
    except NotAllowed as e:
        code, why = 3, f"nothing was merged: {e}"
    except (github.GhError, orca_items.OrcaError, state_writer.LockBusy) as e:
        code, why = 1, e
    print(why, file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
