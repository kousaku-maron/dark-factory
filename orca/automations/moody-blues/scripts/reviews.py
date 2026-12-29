"""The read-only reviews of moody-blues: one folder under prompts/ for each, and nothing in the code names one.

    upstream.md         the review prompt as its author published it, unmodified
    upstream.json       where it comes from, and its sha256
    substitutions.json  the texts that review_prompt.py replaces in it
    review.json         what moody-blues has to know about the review: the fields of Review
    LICENSE             the license of upstream.md

Adding a folder adds the check <name with _ for ->, which is off until a config turns it on. Python standard library only.
"""
from __future__ import annotations

import dataclasses
import json
import os
import re

PROMPTS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "prompts")
SEVERITIES = ("blocking", "suggestion")
_FILES = ("upstream.md", "upstream.json", "substitutions.json", "review.json", "LICENSE")
_NAME_RE = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


class ReviewError(Exception):
    """'<path>: <problem>' of a file or folder under prompts/."""


@dataclasses.dataclass(frozen=True)
class Review:
    name: str
    settings_hint: str     # what Bot Config shows below the check
    worker_rules: tuple    # what the worker has to follow besides the prompt
    severities: dict       # {what the review calls it: the severity to save}; empty when it rates nothing
    without_severity: str  # the severity of a finding the review did not rate


def names(prompts_dir=PROMPTS_DIR):
    return tuple(sorted(entry.name for entry in os.scandir(prompts_dir) if entry.is_dir()))


def read_file(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError as e:
        raise ReviewError(f"{path}: cannot read: {e.strerror}") from None


def read_json(path):
    try:
        return json.loads(read_file(path))
    except ValueError as e:
        raise ReviewError(f"{path}: invalid JSON: {e}") from None


def _is_text(value):
    return isinstance(value, str) and bool(value.strip())


def _is_severity(value):
    return isinstance(value, str) and value in SEVERITIES


_ONE_OF = f"must be one of {', '.join(SEVERITIES)}"
_FIELDS = {
    "settings_hint": (_is_text, "must be a non-blank string"),
    "worker_rules": (lambda value: isinstance(value, list) and all(map(_is_text, value)),
                     "must be a list of non-blank strings"),
    "severities": (lambda value: isinstance(value, dict) and all(map(_is_text, value))
                   and all(map(_is_severity, value.values())),
                   f"must be an object with non-blank keys, and each value {_ONE_OF}"),
    "without_severity": (_is_severity, _ONE_OF),
}


def load(name, prompts_dir=PROMPTS_DIR):
    """The Review of the folder, or ReviewError."""
    folder = os.path.join(prompts_dir, name)
    if not _NAME_RE.fullmatch(name):
        raise ReviewError(f"{folder}: the name of a review must be lowercase words joined by '-'")
    if name.startswith("pstack-"):
        raise ReviewError(f"{folder}: the name of a review must not start with pstack-, like the checks of pstack")
    for file in _FILES:
        if not os.path.isfile(os.path.join(folder, file)):
            raise ReviewError(f"{os.path.join(folder, file)}: missing")
    path = os.path.join(folder, "review.json")
    data = read_json(path)
    if not isinstance(data, dict) or set(data) != set(_FIELDS):
        raise ReviewError(f"{path}: must be an object with exactly the keys {', '.join(_FIELDS)}")
    for key, (is_valid, problem) in _FIELDS.items():
        if not is_valid(data[key]):
            raise ReviewError(f"{path}: {key} {problem}")
    return Review(name=name, **{**data, "worker_rules": tuple(data["worker_rules"])})
