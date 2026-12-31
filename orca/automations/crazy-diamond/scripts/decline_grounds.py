"""The grounds of a decline: which step of the triage let a worker decline a verifier finding, and its evidence.

skills/crazy-diamond/SKILL.md has the steps and says what each field holds. A command checks what a worker gives as a
whole, against the saved output of its run. A log only has to have the shape, and a decline from before grounds existed
has none. Python standard library only.
"""
from __future__ import annotations

import os
import re

import crazy_diamond  # noqa: F401  (puts orca/lib on sys.path)
import verification_text
from record_fields import TriageError, as_count, as_line, as_list, as_object, as_text, too_long

NOT_WRONG, LEAVES_NO_TRACE = "not_wrong", "leaves_no_trace"
SIDES = ("users", "operators", "other_code")
KEYS = {
    NOT_WRONG: ("step", "seen", *SIDES, "team_rules"),
    LEAVES_NO_TRACE: ("step", "seen", "returns", "run"),
}
FIX_PLACES, NO_TRACE_YET, BY_RELEASE = "fix_places", "no_trace_yet", "by_release"
RUN_KEYS = ("command", "wrong", "right")
OUTPUT_FILE = "output_file"
MIN_LINE = 10
FILE_RE = re.compile(r"\S*[^\s./][./][^\s./]\S*|\.\S+")


def _before_merge(step, returns):
    return ((*KEYS[step], FIX_PLACES) if step == NOT_WRONG else KEYS[step]), ()


def _after_merge(step, returns):
    """The merged code runs already. So it is late to compare a fix now with one later, and a mistake that ends with a
    release may have left its trace."""
    return ((*KEYS[step], NO_TRACE_YET) if returns == BY_RELEASE else KEYS[step]), ()


def _saved(step, returns):
    return KEYS[step], (FIX_PLACES,) if step == NOT_WRONG else (NO_TRACE_YET,) if returns == BY_RELEASE else ()


def _shape(raw, where, run_keys, keys_of):
    """The grounds in their shape. keys_of(step, returns) gives (the keys they need, those they may have)."""
    if not isinstance(raw, dict):
        raise TriageError(f"{where}: must be an object")
    step = raw.get("step")
    if step not in tuple(KEYS):
        raise TriageError(f"{where}.step: must be one of {', '.join(KEYS)}, got {step!r}")
    returns = raw.get("returns") if step == LEAVES_NO_TRACE else None
    as_object(raw, where, *keys_of(step, returns))
    grounds = {"step": step, "seen": as_line(raw["seen"], f"{where}.seen")}
    if step == NOT_WRONG:
        places = {}
        if FIX_PLACES in raw:
            places = as_object(raw[FIX_PLACES], f"{where}.fix_places", ("now", "later", "why"))
            places = {FIX_PLACES: {**{key: as_count(places[key], f"{where}.fix_places.{key}") for key in ("now", "later")},
                                   "why": as_line(places["why"], f"{where}.fix_places.why")}}
        return {
            **grounds,
            **{key: as_line(raw[key], f"{where}.{key}") for key in SIDES},
            "team_rules": [as_line(rule, f"{where}.team_rules[{i}]")
                           for i, rule in enumerate(as_list(raw["team_rules"], f"{where}.team_rules", 1))],
            **places,
        }
    if returns not in verification_text.DECLINE_RETURNS:
        raise TriageError(f"{where}.returns: must be one of {', '.join(verification_text.DECLINE_RETURNS)}, "
                          f"got {returns!r}")
    run = as_object(raw["run"], f"{where}.run", run_keys)
    if NO_TRACE_YET in raw:
        grounds[NO_TRACE_YET] = as_line(raw[NO_TRACE_YET], f"{where}.{NO_TRACE_YET}")
    return {**grounds, "returns": returns,
            "run": {key: (as_line if key in ("wrong", "right") else as_text)(run[key], f"{where}.run.{key}")
                    for key in run_keys}}


def _run_problems(run, path, where):
    if run["wrong"] == run["right"]:
        return [f"{where}: wrong and right are the same line, so the run does not show it coming right"]
    try:
        if not os.path.isfile(path):
            raise OSError("no such file")
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = [line.strip() for line in f.read().splitlines()]
    except OSError as e:
        return [f"{where}.{OUTPUT_FILE}: cannot read {path!r} ({e}); save the whole output of the run there"]
    if not any(lines):
        return [f"{where}.{OUTPUT_FILE}: {path!r} is empty; save the whole output of the run there"]
    missing = [f"{where}.{key}: must be a whole line of {OUTPUT_FILE}, copied as it is there, got {run[key]!r}"
               for key in ("wrong", "right") if run[key] not in lines]
    newest_first = lines[::-1]
    if not missing and newest_first.index(run["wrong"]) < newest_first.index(run["right"]):
        return [f"{where}.right: must come after the last wrong line in {OUTPUT_FILE}; run it until it stays right"]
    return missing


def _problems(grounds, where, reason):
    lines = {key: grounds[key] for key in ("seen", *SIDES, NO_TRACE_YET) if key in grounds}
    problems = [too_long(grounds["seen"], f"{where}.seen", "the record's detail")]
    if grounds["step"] == NOT_WRONG:
        places = grounds.get(FIX_PLACES)
        if places:
            lines["fix_places.why"] = places["why"]
        problems += [f"{where}.team_rules[{i}]: must be the path of a file of rules you read, got {rule!r}"
                     for i, rule in enumerate(grounds["team_rules"]) if not FILE_RE.fullmatch(rule)]
        if len(set(grounds["team_rules"])) < len(grounds["team_rules"]):
            problems.append(f"{where}.team_rules: names a file twice")
        if places and places["later"] > places["now"]:
            problems.append(f"{where}.fix_places: a later fix touches more places ({places['later']}) than one now "
                            f"({places['now']}), so step 1 does not allow the decline; go to step 3")
    problems += [f"{where}.{key}: at least {MIN_LINE} characters, got {len(text)}; say what you read or saw"
                 for key, text in lines.items() if len(text) < MIN_LINE]
    if grounds["step"] == LEAVES_NO_TRACE:
        lines["run.command"] = grounds["run"]["command"]
    said = {" ".join(reason.split()): "the reason"} if isinstance(reason, str) else {}
    for key, text in lines.items():
        other = said.setdefault(" ".join(text.split()), key)
        if other != key:
            problems.append(f"{where}.{key}: says the same as {other}; each field needs its own evidence")
    return [problem for problem in problems if problem]


def _misplaced(where, disposition, actor):
    return TriageError(f"{where}: only for a worker's wontfix, got {disposition!r} by {actor!r}")


def _takes_grounds(disposition, actor):
    return disposition == "wontfix" and actor == "worker"


def parse_saved(raw, disposition, actor):
    """The grounds of a log line, or None when it has none."""
    if raw is None:
        return None
    if not _takes_grounds(disposition, actor):
        raise _misplaced("grounds", disposition, actor)
    return _shape(raw, "grounds", RUN_KEYS, _saved)


def parse_given(raw, where, disposition, actor, reason, *, after_merge=False):
    """The grounds to save with a record that a command makes, or None when the record needs none. after_merge is for a
    record about a merged PR. Raises TriageError with every problem of well-formed grounds."""
    keys_of = _after_merge if after_merge else _before_merge
    if not _takes_grounds(disposition, actor):
        if raw is None:
            return None
        raise _misplaced(where, disposition, actor)
    if raw is None:
        shapes = " or ".join(f"{{{', '.join(keys_of(step, None)[0])}}} with step {step}" for step in KEYS)
        instead = (f"With returns {BY_RELEASE} they need {NO_TRACE_YET} too. Without them, make it an issue or ask the "
                   "owner with a question" if after_merge else
                   "Without them, and for a blocking finding, fix it or ask the owner with a question")
        raise TriageError(f"{where}: a worker's wontfix needs the step that allows it and its evidence: {shapes}. "
                          f"{instead}")
    grounds = _shape(raw, where, (*RUN_KEYS, OUTPUT_FILE), keys_of)
    problems = _problems(grounds, where, reason)
    if grounds["step"] == LEAVES_NO_TRACE:
        output_file = grounds["run"].pop(OUTPUT_FILE)
        problems += _run_problems(grounds["run"], output_file, f"{where}.run")
    if problems:
        raise TriageError("\n".join(problems))
    return grounds
