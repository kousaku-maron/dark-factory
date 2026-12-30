"""Compares a command with recorded decisions: python3 compare_blood.py COMMAND DECISIONS.jsonl

Each line of the file is {"facts": ..., "answer": ...}. The command gets the facts on stdin and has to print the answer as
JSON and exit 0. Exits 1 when an answer differs or is missing, and when the file has no line.
"""
import collections
import concurrent.futures
import json
import os
import subprocess
import sys

SHOWN = 5
SECONDS = 60


def difference(path, want, got):
    """The first place where the two JSON values differ, or None. true is not 1, and 1 is not 1.0."""
    if type(want) is not type(got):
        return f"{path}: recorded {json.dumps(want)[:200]}, got {json.dumps(got)[:200]}"
    if isinstance(want, dict):
        if want.keys() != got.keys():
            return f"{path}: missing keys {sorted(want.keys() - got.keys())}, extra keys {sorted(got.keys() - want.keys())}"
        pairs = [(f"{path}.{key}", want[key], got[key]) for key in want]
    elif isinstance(want, list):
        if len(want) != len(got):
            return f"{path}: recorded {json.dumps(want)[:200]}, got {json.dumps(got)[:200]}"
        pairs = [(f"{path}[{i}]", *pair) for i, pair in enumerate(zip(want, got))]
    else:
        return None if want == got else f"{path}: recorded {json.dumps(want)[:200]}, got {json.dumps(got)[:200]}"
    return next((found for found in (difference(*pair) for pair in pairs) if found), None)


def check(command, line):
    """(what the recorded answer says to do, what is wrong with the command's answer or None)"""
    decision = json.loads(line)
    done = decision["answer"]["do"]
    try:
        run = subprocess.run([command], input=json.dumps(decision["facts"]).encode(), capture_output=True, timeout=SECONDS)
    except subprocess.TimeoutExpired:
        return done, f"no answer within {SECONDS} seconds"
    if run.returncode != 0:
        return done, f"exit {run.returncode}: {run.stderr.decode(errors='replace').strip()[:300]}"
    try:
        got = json.loads(run.stdout)
    except ValueError:
        return done, f"stdout is not JSON: {run.stdout[:200]!r}"
    return done, difference("answer", decision["answer"], got)


def main(command, path):
    command = os.path.abspath(command)
    with open(path, encoding="utf-8") as f:
        lines = [(number, line) for number, line in enumerate(f, 1) if line.strip()]
    with concurrent.futures.ThreadPoolExecutor(min(8, os.cpu_count() or 1)) as pool:
        results = list(pool.map(lambda numbered: (numbered[0], *check(command, numbered[1])), lines))
    total = collections.Counter(done for _, done, _ in results)
    agree = collections.Counter(done for _, done, wrong in results if wrong is None)
    for done in sorted(total):
        print(f"{done}: {agree[done]} of {total[done]} agree")
    differences = [(number, done, wrong) for number, done, wrong in results if wrong is not None]
    for number, done, wrong in differences[:SHOWN]:
        print(f"line {number} ({done}): {wrong}")
    if len(differences) > SHOWN:
        print(f"and {len(differences) - SHOWN} more")
    if not results:
        print(f"{path} has no decision")
    return 1 if differences or not results else 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: python3 compare_blood.py COMMAND DECISIONS.jsonl")
    sys.exit(main(*sys.argv[1:]))
