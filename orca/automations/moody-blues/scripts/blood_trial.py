"""Tries the decision that is written in Blood (../blood/) on the decisions of the precheck, which acts on the answers of
turns.decide only.

At the very end of a run, the program that blood/build.sh built from the current source gets the same facts. How often
its answers were compared is in <state>/blood_counts.json, and what differed in <state>/blood_cases.json. Without that
program, or when build.sh does not say where it belongs, nothing happens and nothing is said. Any other failure is a
warning on stderr. Python standard library only.
"""
from __future__ import annotations

import collections
import contextlib
import json
import os
import re
import signal
import subprocess
import sys
import time

import moody_blues
import state_files
import state_writer
import turns

BUILD = os.path.join(os.path.dirname(moody_blues.SCRIPTS_DIR), "blood", "build.sh")
# SECONDS is for all of a run together, and LAST_AT counts from the start of the precheck. Orca kills it after 60 seconds,
# and a killed one starts no worker.
SECONDS = 2
LAST_AT = 50
# The program takes milliseconds. One that got less than this and did not end says nothing about the program.
FAIR_SECONDS = 1
LOOK_SECONDS, MOST_BYTES = 0.05, 10_000_000  # how often to look at how much it printed, and the most it may print
TELL_SECONDS = 10  # for state.py blood-trial, which nobody kills
BUILDS = 10
CASES_OF_A_KIND, CASES_ALIKE = 10, 2  # of one build
# What tells apart two cases of the same mistake: the key of the PR, and the place in a list. An owner has no dot, so the
# path before the key stays.
WHICH_ONE = re.compile(r"[\w-]+/[\w.-]+#\d+|\[\d+\]")
PRINTED = 2000  # characters
TOO_LATE = "no answer in time"
SAME, DIFFERED, FAILED, LEFT_OUT = "same", "differed", "failed", "left_out"


class Unreadable(Exception):
    """A file of the trial that somebody has to repair or remove."""


class Trial:
    """The decisions made through decide(). started is the time.monotonic() at which the precheck began."""

    def __init__(self, started):
        self._started = started
        self._pairs = []  # (facts, answer) as JSON, because the precheck goes on with both

    def decide(self, facts: turns.Facts) -> turns.Answer:
        given = json.dumps(facts)
        answer = turns.decide(facts)
        self._pairs.append((given, json.dumps(answer)))
        return answer

    def compare(self, home):
        """Asks the program about the decisions so far, as many as the time allows, and saves what came out. It never
        raises."""
        try:
            self._compare(home)
        except Exception as e:
            print(f"warning: the trial of Blood: {type(e).__name__}: {' '.join(str(e).split())}", file=sys.stderr)

    def _compare(self, home):
        if not self._pairs:
            return
        stop_at = min(time.monotonic() + SECONDS, self._started + LAST_AT)
        program = _target(stop_at)
        if not _is_there(program):
            return
        checked = [_check(program, *pair, stop_at) for pair in self._pairs]
        state = state_files.State.from_dir(moody_blues.resolve_state_dir(home))
        _save(state, _build_of(program), checked, stop_at)
        found = collections.Counter(result for result, _ in checked)
        if found[DIFFERED] or found[FAILED]:
            print(f"warning: the trial of Blood: of {len(checked)} decisions {found[DIFFERED]} differed and "
                  f"{found[FAILED]} failed: {state.blood_cases}", file=sys.stderr)


def _run(command, given, stop_at):
    """(exit code, stdout, stderr). The code is None when it did not end in time or printed more than MOST_BYTES. Then its
    process group is killed."""
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          start_new_session=True) as process:
        try:
            while True:
                try:
                    out, err = process.communicate(given, timeout=max(0, min(LOOK_SECONDS, stop_at - time.monotonic())))
                    return process.returncode, out, err
                except subprocess.TimeoutExpired as e:
                    printed = e.stdout or b""
                    if time.monotonic() >= stop_at or len(printed) + len(e.stderr or b"") > MOST_BYTES:
                        return None, printed, e.stderr or b""
                    given = None  # communicate goes on with the rest
        finally:
            if process.returncode is None:
                # macOS refuses the signal when only a process that ended is left.
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(process.pid, signal.SIGKILL)


def _target(stop_at):
    """Where the program of the current source belongs, or None when build.sh does not say so."""
    try:
        code, out, _ = _run([BUILD, "--target"], b"", stop_at)
    except OSError:
        return None
    return os.fsdecode(out).rstrip("\n") if code == 0 else None


def _is_there(program):
    return program is not None and os.path.isfile(program) and os.access(program, os.X_OK)


def _build_of(program):
    return os.path.basename(os.path.dirname(program))


def _refuse_constant(name):
    raise ValueError(f"{name} is no JSON")


def _ask(program, given, stop_at):
    """(its answer, None), or (what it printed, why that is no answer)."""
    try:
        code, out, err = _run([program], given.encode(), stop_at)
    except OSError as e:
        return "", f"cannot be started: {e.strerror}"
    printed = out.decode(errors="replace")[:PRINTED]
    if code is None:
        return printed, "its output has no end" if len(out) + len(err) > MOST_BYTES else TOO_LATE
    if code != 0:
        return printed, f"exit {code}: {err.decode(errors='replace').strip().split(chr(10))[0][:200]}"
    try:
        answer = json.loads(out.decode(), parse_constant=_refuse_constant)
        json.dumps(answer, ensure_ascii=False).encode()  # half of a surrogate pair cannot be saved
    except (ValueError, RecursionError):
        return printed, "stdout is no JSON"
    return answer, None


def _check(program, given, python, stop_at):
    """(SAME, DIFFERED, FAILED or LEFT_OUT, the case to save or None)."""
    left = stop_at - time.monotonic()
    if left <= 0:
        return LEFT_OUT, None
    python = json.loads(python)
    blood, why = _ask(program, given, stop_at)
    if why == TOO_LATE and left < FAIR_SECONDS:
        return LEFT_OUT, None
    what = why or _first_difference("answer", python, blood)
    if what is None:
        return SAME, None
    result = FAILED if why else DIFFERED
    return result, {"kind": result, "what": what, "facts": json.loads(given), "python": python, "blood": blood}


def _first_difference(path, want, got):
    """The path of the first place where the two JSON values differ, or None. true is not 1, and 1 is not 1.0."""
    if type(want) is not type(got):
        return path
    if isinstance(want, dict):
        for key in [*want, *(key for key in got if key not in want)]:
            place = f"{path}.{key}"
            found = _first_difference(place, want[key], got[key]) if key in want and key in got else place
            if found:
                return found
        return None
    if isinstance(want, list) and len(want) == len(got):
        found = (_first_difference(f"{path}[{i}]", *pair) for i, pair in enumerate(zip(want, got)))
        return next((place for place in found if place), None)
    return None if want == got else path


def _read(path, name):
    """The list of this name in a file of the trial."""
    try:
        return state_files.read_json(path, {name: []})[name]
    except (OSError, ValueError, LookupError, TypeError) as e:
        raise Unreadable(f"{path} cannot be read: {e}") from None


def _save(state, build, checked, stop_at):
    now = state_files.now_iso()
    with state_writer.locked(state, seconds=max(0, round(stop_at - time.monotonic(), 1))) as writer:
        saved = _read(state.blood_cases, "cases")
        builds = _counted(_read(state.blood_counts, "builds"), build, now, [result for result, _ in checked])
        writer.write_blood_counts({"builds": builds})
        cases = _with_new([case for case in saved if case["build"] in {b["build"] for b in builds}],
                          [{"at": now, "build": build, **case} for _, case in checked if case])
        if cases != saved:
            writer.write_blood_cases({"cases": cases})


def _counted(builds, build, now, results):
    """The builds with these results added. This one moves to the end, so that the one unused for longest drops out."""
    new = {"build": build, "first_at": now, "last_at": now, "days": 0, "last_day": None,
           "compared": 0, DIFFERED: 0, FAILED: 0, LEFT_OUT: 0}
    entry = dict(next((b for b in builds if b["build"] == build), new), last_at=now)
    answered = results.count(SAME) + results.count(DIFFERED)
    entry["compared"] += answered
    for name in (DIFFERED, FAILED, LEFT_OUT):
        entry[name] += results.count(name)
    today = now[:10]  # in UTC
    if answered and entry["last_day"] != today:
        entry.update(days=entry["days"] + 1, last_day=today)
    return [*(b for b in builds if b["build"] != build), entry][-BUILDS:]


def _mistake(case):
    """What went wrong in the case, the same for every PR and every place in a list."""
    return WHICH_ONE.sub("[]", case["what"])


def _with_new(cases, new):
    """The first cases win, so that one mistake that repeats every minute does not push out another one."""
    for case in new:
        kind = [_mistake(c) for c in cases if (c["build"], c["kind"]) == (case["build"], case["kind"])]
        if len(kind) < CASES_OF_A_KIND and kind.count(_mistake(case)) < CASES_ALIKE:
            cases = [*cases, case]
    return cases


def report(state):
    """The lines of `state.py blood-trial`."""
    builds, cases = _read(state.blood_counts, "builds"), _read(state.blood_cases, "cases")
    program = _target(time.monotonic() + TELL_SECONDS)
    current = _build_of(program) if program else None
    lines = [] if builds else ["Nothing was ever compared."]
    for b in reversed(builds):
        about = "built from the current decide" if b["build"] == current else "an earlier one, for a decide that is gone"
        lines += [f"build {b['build']}: {about}",
                  f"  from {b['first_at']} to {b['last_at']}, days with a comparison: {b['days']}",
                  f"  {b['compared']} compared, {b[DIFFERED]} differed, {b[FAILED]} failed, {b[LEFT_OUT]} left out"]
    if program is None:
        lines.append(f"Nothing is compared now, because this fails: {BUILD} --target")
    elif not _is_there(program):
        lines.append(f"No program is built from the current decide, so nothing is compared now. This builds it: {BUILD}")
    if cases:
        of_current = sum(case["build"] == current for case in cases)
        lines.append(f"cases: {state.blood_cases} ({of_current} of the current build, {len(cases) - of_current} of earlier "
                     "ones)")
    return lines
