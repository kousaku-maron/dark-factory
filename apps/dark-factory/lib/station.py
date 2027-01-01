"""What the jobs.py of a station is built on: how dark-factory, the base, calls it, and the shape of what the two tell each
other.

    jobs.py settings      says what is wrong with the settings
    jobs.py scan          takes in what came of earlier jobs, and says every job there is now
    jobs.py publish       writes to GitHub and the tickets, and says whether the base has to scan again
    jobs.py retry <id>    takes up again what the station gave up on

The input is one JSON object on stdin. It may hold more than is read here.

    exit 0    the answer is one JSON object on stdout
    exit 1    with {"stop": {"why", "fix"}} on stdout, the station cannot work until the owner puts something right.
              With nothing there, it crashed
    exit 2    a wrong call or a wrong input, which stderr names
    exit 3    `retry` was refused, and nothing changed

What the station prints goes to stderr. The output of a program that it starts does not, so capture that. Python standard library only, and it runs on Python 3.9.
"""
from __future__ import annotations

import contextlib
import dataclasses
import json
import sys
from typing import Any

WRONG_CALL, REFUSED = 2, 3
USAGE = "usage: jobs.py settings | scan | publish | retry <id>    with one JSON object on stdin"
# The base checks these and passes on the ones that somebody wrote, so they are no unknown items to a station.
COMMON_SETTINGS = ("authors", "max_workers")
# The base deleted a counted result that is not in the input any more, and never gives it again. Only a scan that hung since
# before that may still hold it.
COUNTED_FOR_SECONDS = 24 * 60 * 60


class Stop(Exception):
    """The station cannot work until the owner puts something right. The base tells them, once."""

    def __init__(self, why, fix):
        super().__init__(f"{why}: {fix}")
        self.why = why
        self.fix = fix


class Refused(Exception):
    """What `retry` names is not stuck. Nothing was written."""


class WrongInput(Exception):
    """The input does not have the shape that the base and a station agreed on. It names the place."""


# ---------------------------------------------------------------- what the base says

@dataclasses.dataclass(frozen=True)
class Mistake:
    at: tuple  # the path in the settings, such as ("actions", "comment")
    what: str


@dataclasses.dataclass(frozen=True)
class Box:
    box: str
    repository: str  # OWNER/REPO
    settings: Any    # what the read_settings of the station made


@dataclasses.dataclass(frozen=True)
class Context(Box):
    """What `dark-factory context` prints. The connections are for a write, and the base reads what is outside."""
    bot: str
    memory: str             # the folder of the station's own files
    source: dict            # {"kind", "connection"}
    tickets: dict | None    # {"kind", "connection", "table"}
    reports: dict | None    # {"kind", "connection", "database"}


@dataclasses.dataclass(frozen=True)
class Call(Box):
    memory: str  # the folder of the station's own files, the same for every box in which the bot has the station


@dataclasses.dataclass(frozen=True)
class Work:
    """A job that was handed out and is not over."""
    id: str
    run: str
    state: str
    inputs: tuple  # the ids of the inputs it was handed with


@dataclasses.dataclass(frozen=True)
class Question:
    """A job that ended with a question to the owner. Show its answer() among the inputs, also when the item is closed: only a new
    input starts the job again, and the base deletes the question once a result has the newest one."""
    id: str
    run: str
    item: int
    inputs: tuple
    open: bool
    events: list  # what the owner wrote below the question, the oldest first, and empty without an answer

    def answer(self):
        """The Input `answer:<item>:<newest event>`, or None without an answer. What the owner adds later makes a new one, with
        everything they wrote."""
        if not self.events:
            return None
        return Input(f"answer:{self.item}:{self.events[-1]['event']}", "answer", {"item": self.item, "events": self.events})


@dataclasses.dataclass(frozen=True)
class Note:
    """What a station leaves about a commit for every station. Go by the kind, not by who wrote it."""
    kind: str
    pr: int
    sha: str
    data: Any
    at: str | None


@dataclasses.dataclass(frozen=True)
class Snapshot(Call):
    """What the base knows at the moment of the call."""
    outside: dict  # {"github", "tickets"}: each {"path"} of what the base read there last, or None
    work: tuple
    questions: tuple
    notes: tuple

    def github(self):
        if self.outside["github"] is None:
            raise WrongInput("outside.github is null, and this station needs it")
        return self._outside("github")

    def tickets(self):
        """None in a box without a source of tickets, or whose tickets are the issues of github()."""
        return None if self.outside["tickets"] is None else self._outside("tickets")

    def _outside(self, name):
        try:
            with open(self.outside[name]["path"], encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError) as e:
            raise WrongInput(f"outside.{name}.path cannot be read: {e}") from None


@dataclasses.dataclass(frozen=True)
class Result:
    """What came of a run that is done. An input that is not in it was not dealt with."""
    id: str
    run: str
    inputs: tuple
    result: Any  # the JSON that the worker reported, or None


class Finished:
    """The results that the base has not deleted yet. Some of them may have been counted by an earlier scan."""

    def __init__(self, results):
        self._results = results

    def new(self, counted, now):
        """([the Results that were not counted yet], the counted to save). counted is {run: when a counted result was last
        here}, in seconds like now.

        Save counted in the same file, and in the same write, as what the results change. A crash between two writes would
        count a result twice, or lose it. A result comes again when a scan died after its write and before the base saved
        its answer."""
        here = {r.run: r for r in self._results}
        kept = {run: when for run, when in counted.items() if now - when <= COUNTED_FOR_SECONDS}
        return [r for run, r in here.items() if run not in counted], {**kept, **dict.fromkeys(here, now)}


@dataclasses.dataclass(frozen=True)
class Scan(Snapshot):
    look: bool  # somebody only looks, so nothing may be written
    finished: Finished


# ---------------------------------------------------------------- what a station answers

@dataclasses.dataclass(frozen=True)
class Input:
    """One thing that a job has to deal with. The id stays the same for as long as it is the same thing. Make it with
    input_id, because a worker reports the ids of several inputs with commas between them."""
    id: str
    kind: str
    data: dict

    def __post_init__(self):
        if not self.id or "," in self.id or self.id != self.id.strip():
            raise ValueError(f"no worker could report the input {self.id!r}: make its id with input_id")


def input_id(*parts):
    """The parts with colons between them, and with a comma, as a check on GitHub may have in its name, as %2C."""
    return ":".join(str(part).strip().replace("%", "%25").replace(",", "%2C") for part in parts)


@dataclasses.dataclass(frozen=True)
class Job:
    id: str
    action: str
    subject: dict             # {"repository"}, with "pr" and "sha", "issue", or "ticket"
    inputs: tuple
    since_seconds: int
    priority: int             # the smallest goes first
    needs_worker: bool = False
    pr_access: str = "none"   # changes | reads | none
    below: tuple = ()         # the open PRs that the one of the job is stacked on
    blocked: str | None = None  # why it cannot start now

    def __post_init__(self):
        if not self.inputs:
            raise ValueError(f"the job {self.id} has no input, so nobody could report it as done")

    def to_dict(self):
        return {"id": self.id, "action": self.action, "subject": self.subject,
                "state": "ready" if self.blocked is None else "blocked", "reason": self.blocked,
                "since_seconds": self.since_seconds, "priority": self.priority, "needs_worker": self.needs_worker,
                "pr_access": self.pr_access, "below": list(self.below), "inputs": [dataclasses.asdict(i) for i in self.inputs]}


@dataclasses.dataclass(frozen=True)
class Stuck:
    """What the station gave up on, and `retry` takes up again."""
    id: str
    subject: dict  # like that of a Job
    version: str   # stays while it is stuck in the same way, and never comes back once the station took it up again
    reason: str    # for the owner


@dataclasses.dataclass(frozen=True)
class Answer:
    jobs: tuple
    stuck: tuple = ()

    def __post_init__(self):
        ids = [j.id for j in self.jobs]
        twice = sorted({i for i in ids if ids.count(i) > 1})
        if twice:
            raise ValueError(f"two jobs have the id {', '.join(twice)}")


def pr_job_id(station, action, repository, pr):
    """Without the commit: a new one changes the subject and the inputs of the same job."""
    return f"{station}.{action}/{repository}/pr-{pr}"


def pr_job(station, action, repository, pr, sha, inputs, since_seconds, priority, *, below=(), **more):
    return Job(pr_job_id(station, action, repository, pr), action, {"repository": repository, "pr": pr, "sha": sha},
               tuple(inputs), since_seconds, priority, below=tuple(sorted(below)), **more)


# ---------------------------------------------------------------- reading the input

# A kind is a type, where object takes any JSON, [kind] for a list, {item: kind} for an object, (kind, None) for what may be
# null, or the one text that is right. An item whose name ends in "?" may be missing.
_BOX = {"box": str, "repository": str, "settings": dict}
_CONNECTION = {"kind": str, "connection": (str, None)}
_CONTEXT = {
    **_BOX,
    "bot": str,
    "memory": str,
    "source": _CONNECTION,
    "tickets": ({**_CONNECTION, "table": (dict, None)}, None),
    "reports": ({**_CONNECTION, "database": (str, None)}, None),
}
_CALL = {**_BOX, "memory": str}
_FILE = ({"path": str}, None)
_SNAPSHOT = {
    **_CALL,
    "outside": {"github": _FILE, "tickets": _FILE},
    "work": [{"id": str, "run": str, "state": str, "inputs": [str]}],
    "questions": [{"id": str, "run": str, "item": int, "inputs": [str], "open": bool, "events": list}],
    "notes": [{"kind": str, "pr": int, "sha": str, "data": object, "at?": (str, None)}],
}
_SCAN = {
    **_SNAPSHOT,
    "look": bool,
    "finished": [{"id": str, "run": str, "state": "done", "inputs": [str], "result": object}],
}
_NAMES = {str: "text", int: "int", bool: "bool", list: "list", dict: "object"}


def _parse(text, kind):
    try:
        value = json.loads(text)
    except ValueError as e:
        raise WrongInput(f"the input is no JSON: {e}") from None
    return _checked(value, kind, "")


def _checked(value, kind, at):
    """The value with the items that kind names, and no others."""
    if kind is object:
        return value
    if isinstance(kind, tuple):
        return None if value is None else _checked(value, kind[0], at)
    if isinstance(kind, str):
        if value != kind:
            raise WrongInput(f'{at} is not "{kind}"')
        return value
    wanted = kind if isinstance(kind, type) else type(kind)
    if type(value) is not wanted:  # isinstance takes a bool for an int
        raise WrongInput(f"{at or 'the input'} is no {_NAMES[wanted]}")
    if isinstance(kind, list):
        return tuple(_checked(v, kind[0], f"{at}[{i}]") for i, v in enumerate(value))
    if isinstance(kind, dict):
        return {name.rstrip("?"): _item(value, name, inner, at) for name, inner in kind.items()}
    return value


def _item(value, name, kind, at):
    key = name.rstrip("?")
    place = f"{at}.{key}" if at else key
    if key in value:
        return _checked(value[key], kind, place)
    if key == name:
        raise WrongInput(f"{place} is missing")
    return None


def _with_settings(said, read_settings):
    mistakes = []
    settings = read_settings(said["settings"], mistakes)
    if mistakes:
        raise Stop("the settings are wrong: " + "; ".join(f"{'.'.join(map(str, m.at))}: {m.what}" for m in mistakes),
                   f"correct them in the config.yaml of the box {said['box']}")
    return {**said, "settings": settings}


def _with_records(said, read_settings):
    return {**_with_settings(said, read_settings),
            "work": tuple(Work(**w) for w in said["work"]),
            "questions": tuple(Question(**q) for q in said["questions"]),
            "notes": tuple(Note(**n) for n in said["notes"])}


def read_context(text, read_settings):
    """The Context that `dark-factory context` printed, for a script that a bot or a worker starts. Raises WrongInput, or Stop
    for wrong settings."""
    return Context(**_with_settings(_parse(text, _CONTEXT), read_settings))


def _read_snapshot(text, read_settings):
    return Snapshot(**_with_records(_parse(text, _SNAPSHOT), read_settings))


def _read_scan(text, read_settings):
    said = _with_records(_parse(text, _SCAN), read_settings)
    finished = Finished([Result(r["id"], r["run"], r["inputs"], r["result"]) for r in said["finished"]])
    return Scan(**{**said, "finished": finished})


# ---------------------------------------------------------------- the command line

def main(argv, *, read_settings, scan, publish, retry=None):
    """Runs one command and returns its exit code.

    read_settings(settings, mistakes)    returns the station's own settings, and appends a Mistake for each thing that is
                                         wrong. It reads nothing outside
    scan(Scan)                           returns an Answer. It writes only its memory, and not even that in a look
    publish(Snapshot)                    returns whether it changed the memory
    retry(Call, id)                      raises Refused when the id is not stuck
    """
    try:
        with contextlib.redirect_stdout(sys.stderr):
            code, said = 0, _run(argv, read_settings, scan, publish, retry)
    except WrongInput as e:
        print(e, file=sys.stderr)
        return WRONG_CALL
    except Refused as e:
        print(f"nothing was taken up again: {e}", file=sys.stderr)
        return REFUSED
    except Stop as e:
        code, said = 1, {"stop": {"why": e.why, "fix": e.fix}}
    print(json.dumps(said))
    return code


def _run(argv, read_settings, scan, publish, retry):
    if argv == ["settings"]:
        mistakes = []
        read_settings(_parse(sys.stdin.buffer.read(), {"settings": dict})["settings"], mistakes)
        return {"mistakes": [{"at": list(m.at), "what": m.what} for m in mistakes]}
    if argv == ["scan"]:
        answer = scan(_read_scan(sys.stdin.buffer.read(), read_settings))
        return {"jobs": [j.to_dict() for j in answer.jobs], "stuck": [dataclasses.asdict(s) for s in answer.stuck]}
    if argv == ["publish"]:
        return {"again": bool(publish(_read_snapshot(sys.stdin.buffer.read(), read_settings)))}
    if retry and len(argv) == 2 and argv[0] == "retry":
        retry(Call(**_with_settings(_parse(sys.stdin.buffer.read(), _CALL), read_settings)), argv[1])
        return {}
    raise WrongInput(USAGE)
