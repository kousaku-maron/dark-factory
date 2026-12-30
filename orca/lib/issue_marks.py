"""The hidden first line of an issue that an Automation opened, so that another Automation knows it from one a person or
CI opened. Python standard library only.
"""
from __future__ import annotations

import re

_MARK = re.compile(r"<!-- [a-z0-9][a-z0-9-]* [a-z0-9][a-z0-9-]*:\S.*? -->")


def mark(automation, kind, subject):
    """The line for the first line of the body. kind and subject say what the issue is about."""
    return f"<!-- {automation} {kind}:{subject} -->"


def is_marked(body):
    """Whether the body, which may be None, starts with the mark of any Automation."""
    return _MARK.match(body or "") is not None
