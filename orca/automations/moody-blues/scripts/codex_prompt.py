#!/usr/bin/env python3
"""Prints the review prompt of the codex-review check: the public one of OpenAI Codex, with the texts replaced that only
Codex can follow.

    codex_prompt.py      exit 1, with the problem on stderr, when the files in prompts/codex-review/ do not fit together

Python standard library only.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys

from moody_blues import SCRIPTS_DIR

FOLDER = os.path.join(os.path.dirname(SCRIPTS_DIR), "prompts", "codex-review")
_SUBSTITUTION_KEYS = {"pattern", "replacement", "why"}


class PromptError(Exception):
    pass


def _read(folder, name):
    path = os.path.join(folder, name)
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError as e:
        raise PromptError(f"{path}: cannot read: {e.strerror}") from None


def _read_json(folder, name):
    try:
        return json.loads(_read(folder, name))
    except ValueError as e:
        raise PromptError(f"{os.path.join(folder, name)}: invalid JSON: {e}") from None


def _read_original(folder):
    origin = _read_json(folder, "upstream.json")
    wanted = origin.get("sha256") if isinstance(origin, dict) else None
    original = _read(folder, "upstream.md")
    found = hashlib.sha256(original).hexdigest()
    if found != wanted:
        raise PromptError(f"{os.path.join(folder, 'upstream.md')}: its sha256 is {found}, but upstream.json says {wanted}; "
                          "keep it as it is upstream, and write changes in substitutions.json")
    return original.decode("utf-8")


def build(folder=FOLDER):
    """The prompt as text, or PromptError naming the file and the problem."""
    original = prompt = _read_original(folder)
    substitutions = _read_json(folder, "substitutions.json")
    path = os.path.join(folder, "substitutions.json")
    if not isinstance(substitutions, list):
        raise PromptError(f"{path}: must be a list")
    for n, entry in enumerate(substitutions):
        if not isinstance(entry, dict) or set(entry) != _SUBSTITUTION_KEYS:
            raise PromptError(f"{path}: [{n}] must have exactly the keys {', '.join(sorted(_SUBSTITUTION_KEYS))}")
        for key, value in entry.items():
            if not isinstance(value, str) or not value.strip():
                raise PromptError(f"{path}: [{n}].{key} must be a non-blank string")
        for text, where in ((original, "upstream.md"), (prompt, "the text that the entries before it leave")):
            count = text.count(entry["pattern"])
            if count != 1:
                raise PromptError(f"{path}: [{n}].pattern must be in {where} exactly once, but is there {count} times")
        prompt = prompt.replace(entry["pattern"], entry["replacement"])
    return prompt


def main():
    try:
        prompt = build()
    except PromptError as e:
        print(e, file=sys.stderr)
        return 1
    sys.stdout.buffer.write(prompt.encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
