"""The Orca items of a bot, through the `orca` command. Call nothing here while a state.lock is held. Python standard
library only.
"""
from __future__ import annotations

import dataclasses
import json
import shutil
import subprocess

TIMEOUT_SECONDS = 20


class OrcaError(Exception):
    pass


class NoItem(OrcaError):
    """Orca has no item with this number."""


@dataclasses.dataclass(frozen=True)
class Item:
    number: int
    is_open: bool
    version: int   # which write of the item this is; None when Orca does not say
    events: tuple  # oldest first


def _orca(*args, text=None):
    orca = shutil.which("orca")
    if orca is None:
        raise OrcaError("orca is not on PATH")
    what = f"orca bot item {args[0]}"
    try:
        r = subprocess.run([orca, "bot", "item", *map(str, args), "--json"], input=text, capture_output=True, text=True,
                           timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise OrcaError(f"{what} gave no answer in {TIMEOUT_SECONDS} seconds") from None
    except OSError as e:
        raise OrcaError(f"{what} cannot be run: {e}") from None
    try:
        answer = json.loads(r.stdout)
    except ValueError:
        raise OrcaError(f"{what} exited with {r.returncode} and printed no JSON. {r.stderr.strip()[-300:]}") from None
    if answer.get("ok") is not True:
        error = answer.get("error") or {}
        raise (NoItem if error.get("code") == "not_found" else OrcaError)(f"{what}: {error.get('message') or answer}")
    return answer["result"]


def _pages(after, *args):
    """Each page of the answer. after is the flag that asks for the next one."""
    result = _orca(*args)
    yield result
    while result.get("nextCursor"):
        result = _orca(*args, after, result["nextCursor"])
        yield result


def show(number):
    pages = list(_pages("--after", "show", number))
    item = pages[0]["item"]
    return Item(number, item["closedAt"] is None, item.get("version"), tuple(e for page in pages for e in page["events"]))


def find(link, title):
    """The number of this bot's open item with this link and title, or None."""
    return next((i["number"] for page in _pages("--cursor", "list", "--link", link, "--limit", 100) for i in page["items"]
                 if i["title"].lower() == title.lower()), None)


def add(link, title, done_means):
    _orca("add", "--title", title, "--done-means", done_means, "--link", link)
    number = find(link, title)
    if number is None:
        raise OrcaError(f"the item {title!r} was added, and Orca does not list it")
    return number


def ask(number, comment, prompt, options):
    args = [arg for label in options for arg in ("--option", label)]
    _orca("set", number, "--status", "needs-you", "--comment-file", "-", "--ask", prompt, *args, text=comment)


def remind(item, comment):
    """Needs you again, with this comment. Without --ask, the questions that nobody answered stay as they are. Raises
    OrcaError when somebody wrote to the item since it was read."""
    unchanged = ("--expected-version", item.version) if item.version is not None else ()
    _orca("set", item.number, "--status", "needs-you", *unchanged, "--comment-file", "-", text=comment)


def reopen(number):
    _orca("set", number, "--status", "in-progress")


def comment(number, text):
    """What the owner can read on the item, closed or not, without a Needs you."""
    _orca("comment", number, "--text-file", "-", text=text)


def rest(number, comment):
    """Nobody has to do anything for now."""
    _orca("set", number, "--status", "planned", "--comment-file", "-", text=comment)


def close(number, reason):
    _orca("done", number, "--force", "--reason", reason)
