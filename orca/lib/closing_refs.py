"""The issues a pull request body says it closes, as GitHub reads the closing keywords, and those it is a part of.
Python standard library only.
"""
from __future__ import annotations

import re

# int() raises for a number of thousands of digits, and no issue has more than these.
_NUMBER = r"(\d{1,18})(?!\d)"
_REF = (rf"(?:https?://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/issues/{_NUMBER}"
        rf"|([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)?#{_NUMBER})")
_CLOSING_REF = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b:?\s+" + _REF, re.I)
_PART_REF = re.compile(r"\bpart\s+of\b[\s:*\[]*(?:issue\b[\s:*\[]*)?" + _REF, re.I)
# HTML comments, fenced code, and inline code (which ends with its paragraph): GitHub reads no keyword in them.
_NOT_READ = re.compile(
    r"<!--.*?(?:-->|\Z)"
    r"|^[ ]{0,3}(`{3,}|~{3,}).*?(?:^[ ]{0,3}\1[`~]*[ \t]*$|\Z)"
    r"|(?<!`)(`+)(?!`)(?:(?!\n[ \t]*\n).)*?(?<!`)\2(?!`)",
    re.S | re.M)


def closing_refs(repository, body):
    """["OWNER/REPO#N", ...] of the issues `body` closes (Closes #12, Fixes owner/repo#3, Resolves <issue URL>), as
    spelled there; #N alone is an issue of `repository`."""
    return _refs(_CLOSING_REF, repository, _NOT_READ.sub("`", (body or "").replace("\r\n", "\n")))


def part_refs(repository, body):
    """The same for the issues `body` says it is a part of (Part of #12). GitHub makes nothing of these words, so its
    rules do not apply, and they count in code and comments too."""
    return _refs(_PART_REF, repository, body or "")


def _refs(pattern, repository, text):
    return [f"{url_repo or ref_repo or repository}#{int(url_n or ref_n)}"
            for url_repo, url_n, ref_repo, ref_n in pattern.findall(text)]
