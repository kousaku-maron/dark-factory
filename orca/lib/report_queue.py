"""Which reports have to be written to Notion, and which page each has. Pure functions on what a bot saves as reports.json:

    {"<OWNER/REPO>#<number>@<sha>": {"due": token or null, "page": page id or null, "digest": of what the page has or null,
                                     "tried_at": ISO time or null, "error": text or null}}

A report is due while "due" is set. add gives it a new token, so what becomes due while the page is on its way stays due
when that write ends. A closed PR keeps its entries, because its owner can still answer, or open it again. Each function
returns a new dict, and saving it is up to the caller.
Python standard library only.
"""
from __future__ import annotations

import uuid

from notion_codex import page_url


def key_of(repo, number, sha):
    return f"{repo}#{number}@{sha.lower()}"


def split_key(key):
    """(repo, number, sha) of a key."""
    pr, _, sha = key.rpartition("@")
    repo, _, number = pr.rpartition("#")
    return repo, int(number), sha


def add(reports, key):
    """The report has to be written, again when it has a page."""
    new = {"page": None, "digest": None, "tried_at": None, "error": None}
    return {**reports, key: {**new, **reports.get(key, {}), "due": uuid.uuid4().hex}}


def waiting(reports):
    """The keys that are due, never tried first, then the longest ago, so that no failing report holds up the others."""
    return sorted((key for key, entry in reports.items() if entry["due"]), key=lambda key: reports[key]["tried_at"] or "")


def link_of(reports, key):
    """The URL of the report's page, or None while it has none."""
    page = reports.get(key, {}).get("page")
    return page_url(page) if page else None


def of_pr(reports, repo, number):
    """The keys of that PR."""
    return [key for key in reports if split_key(key)[:2] == (repo, number)]


def sent(reports, key, due, page, digest, now):
    """The page has what was due with that token."""
    left = reports.get(key, {}).get("due")
    return _with(reports, key, due=None if left == due else left, page=page, digest=digest, tried_at=now, error=None)


def failed(reports, key, error, now):
    """The write ended with that error and is tried again. The page may have the new text or the old one, so its digest says
    nothing any more."""
    return _with(reports, key, digest=None, tried_at=now, error=error)


def _with(reports, key, **fields):
    return {**reports, key: {**reports[key], **fields}} if key in reports else reports


def dropped(reports, key, due):
    """There is no report to write for what was due with that token."""
    if reports.get(key, {}).get("due") != due:
        return reports
    return {k: entry for k, entry in reports.items() if k != key}
