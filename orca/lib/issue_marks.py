"""The hidden first line of an issue that an Automation opened, which says whose issue it is. Python standard library
only.
"""
from __future__ import annotations


def mark(automation, kind, subject):
    """The line for the first line of the body. kind and subject say what the issue is about."""
    return f"<!-- {automation} {kind}:{subject} -->"
