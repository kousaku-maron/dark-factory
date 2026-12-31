"""The Orca items of sticky-fingers, through the `orca` command. Call nothing here while state.lock is held. Python
standard library only.
"""
from __future__ import annotations

import json
import shutil
import subprocess

TIMEOUT_SECONDS = 20


class OrcaError(Exception):
    pass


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
        raise OrcaError(f"{what}: {(answer.get('error') or {}).get('message') or answer}")
    return answer["result"]


def _pages(after, *args):
    """Each page of the answer. after is the flag that asks for the next one."""
    result = _orca(*args)
    yield result
    while result.get("nextCursor"):
        result = _orca(*args, after, result["nextCursor"])
        yield result


def show(number):
    """(whether the item is open, every event of it, oldest first)"""
    pages = list(_pages("--after", "show", number))
    return pages[0]["item"]["closedAt"] is None, [event for page in pages for event in page["events"]]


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


def rest(number, comment):
    """Nobody has to do anything for now."""
    _orca("set", number, "--status", "planned", "--comment-file", "-", text=comment)


def close(number, reason):
    _orca("done", number, "--force", "--reason", reason)
