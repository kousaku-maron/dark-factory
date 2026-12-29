#!/usr/bin/env python3
"""Prints the instructions of a read-only review: the prompt in its folder under prompts/, with the texts replaced that
the worker cannot follow, and the rules moody-blues adds.

    review_prompt.py <review>    exit 1, with the problem on stderr, when there is no such review or its files do not
                                 fit together

Python standard library only.
"""
from __future__ import annotations

import hashlib
import os
import sys

import reviews
from reviews import ReviewError

_SUBSTITUTION_KEYS = {"pattern", "replacement", "why"}


def _read_original(folder):
    origin = reviews.read_json(os.path.join(folder, "upstream.json"))
    wanted = origin.get("sha256") if isinstance(origin, dict) else None
    original = reviews.read_file(os.path.join(folder, "upstream.md"))
    found = hashlib.sha256(original).hexdigest()
    if found != wanted:
        raise ReviewError(f"{os.path.join(folder, 'upstream.md')}: its sha256 is {found}, but upstream.json says {wanted}; "
                          "keep it as it is upstream, and write changes in substitutions.json")
    return original.decode("utf-8")


def _prompt(folder):
    original = prompt = _read_original(folder)
    path = os.path.join(folder, "substitutions.json")
    substitutions = reviews.read_json(path)
    if not isinstance(substitutions, list):
        raise ReviewError(f"{path}: must be a list")
    for n, entry in enumerate(substitutions):
        if not isinstance(entry, dict) or set(entry) != _SUBSTITUTION_KEYS:
            raise ReviewError(f"{path}: [{n}] must have exactly the keys {', '.join(sorted(_SUBSTITUTION_KEYS))}")
        for key, value in entry.items():
            if not isinstance(value, str) or not value.strip():
                raise ReviewError(f"{path}: [{n}].{key} must be a non-blank string")
        for text, where in ((original, "upstream.md"), (prompt, "the text that the entries before it leave")):
            count = text.count(entry["pattern"])
            if count != 1:
                raise ReviewError(f"{path}: [{n}].pattern must be in {where} exactly once, but is there {count} times")
        prompt = prompt.replace(entry["pattern"], entry["replacement"])
    return prompt


def _severity_rule(review):
    called = {severity: [f"`{word}`" for word, saved in review.severities.items() if saved == severity]
              for severity in reviews.SEVERITIES}
    groups = [f"{', '.join(words)}: saved as `{severity}`." for severity, words in called.items() if words]
    return " ".join(["Write the `original_severity` of each finding exactly as the review gave it.", *groups,
                     f"`null`, when the review gave none: saved as `{review.without_severity}`."])


def build(name, prompts_dir=reviews.PROMPTS_DIR):
    """The instructions as text, or ReviewError naming the file and the problem."""
    review = reviews.load(name, prompts_dir)
    prompt = _prompt(os.path.join(prompts_dir, name))
    rules = "\n".join(f"- {rule}" for rule in (*review.worker_rules, _severity_rule(review)))
    line_end = "" if prompt.endswith("\n") else "\n"
    return (f"{prompt}{line_end}\n# Rules of moody-blues for this review\n\nThese rules are added to the text above.\n\n"
            f"{rules}\n")


def main(argv):
    if len(argv) != 1:
        print("usage: review_prompt.py <review>", file=sys.stderr)
        return 2
    if argv[0] not in reviews.names():
        print(f"no review {argv[0]!r}; there are: {', '.join(reviews.names())}", file=sys.stderr)
        return 1
    try:
        text = build(argv[0])
    except ReviewError as e:
        print(e, file=sys.stderr)
        return 1
    sys.stdout.buffer.write(text.encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
