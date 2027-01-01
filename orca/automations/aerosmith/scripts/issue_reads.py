"""What the last full read of each open issue found, as the ledger keeps it under `issue_reads`, and whether that is still
true, so that an issue that did not change is not read again each time.

GitHub changes the updatedAt of an issue when somebody edits, assigns, or closes it, but not when a pull request names it,
closes, or stops naming it. So a read goes with the updatedAt of the pull requests too: those that the issue is linked to,
and the open ones of the repository that say they work on it. What changes no updatedAt, such as a link that somebody makes
by hand or a pull request of another repository that names the issue, is found by the read after READ_AGAIN_AFTER.

Reads nothing from GitHub and writes no file. Python standard library only.
"""
from __future__ import annotations

import dataclasses
import datetime

import issue_trust
from pr_links import PR_URL

# Nothing may stay unseen for over 10 minutes: this, the minute until the next scan, and the time that a scan takes.
READ_AGAIN_AFTER = datetime.timedelta(minutes=8)


@dataclasses.dataclass(frozen=True)
class Read:
    title: str
    reopened_at: str | None
    verdict: issue_trust.Verdict
    basis: dict      # the settings and the bot's own work in the ledger that the verdict rests on
    own: list        # the numbers of the bot's own PRs for the issue, which do not hold it up
    updated_at: str  # of the issue
    pulls: dict      # {URL: updatedAt} of the PRs that hold it up, or could once they change
    read_at: str

    def is_due(self, now):
        age = _time(now) - _time(self.read_at)
        return not datetime.timedelta(0) <= age < READ_AGAIN_AFTER


def saved(ledger, tid):
    """The Read of the issue, or None when the ledger has none, or one that is not whole."""
    try:
        data = ledger["issue_reads"][tid]
        verdict = {key: tuple(value) if isinstance(value, list) else value for key, value in data["verdict"].items()}
        read = Read(**dict(data, verdict=issue_trust.Verdict(**verdict)))
        return read if _is_whole(read) else None
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def _is_whole(read):
    _time(read.read_at)
    if read.reopened_at is not None:
        _time(read.reopened_at)
    verdict = read.verdict
    return (all(isinstance(text, str) for text in (read.title, read.updated_at, *read.pulls.values(), *verdict.pulls))
            and all(PR_URL.fullmatch(url) for url in read.pulls)
            and isinstance(read.basis, dict) and all(isinstance(number, int) for number in read.own)
            and set(verdict.reasons) <= issue_trust.REASONS
            and verdict.action == issue_trust.action_for(verdict.reasons))


def _time(text):
    at = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    if at.tzinfo is None:
        raise ValueError(f"{text} names no time zone")
    return at
