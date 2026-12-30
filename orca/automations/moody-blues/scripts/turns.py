"""What a run of the precheck does with the open PRs: `decide(facts)`, a function of its input alone.

Facts and Answer are JSON, and the classes below are their whole shape. decide reads nothing itself: not a file, not
GitHub, not the clock. What it lacks it asks for. The caller (precheck.py) does what the answer says, adds the result to
the facts, and calls again with all of them, until the answer is "finish":

    look        see which of these artifacts are saved and when, read these file lists  -> facts["looked"]
    compare     carry this PR over to its new head, or say why a worker must look       -> facts["compared"]
    ask_memory  ask whether this machine has the memory for one more worker             -> facts["memory"]
    finish      save this, and start these

Every key is always there, and null is the only sign of a value that is missing. Where an order means something there is a
list; the order of the keys of an object means nothing. A time is text in ISO 8601 with a zone. Where the answer repeats
one, it is the same text, and the PRs that wait are sorted by the text too.

A stack is verified from the bottom up. A PR waits while a PR under it, at any depth, is expected to change without a
person: a verification of the upper PR would be out of date as soon as it does. A lower PR that waits for a person holds
nobody. Python standard library only.
"""
from __future__ import annotations

import datetime
from typing import Literal, TypedDict, Union

import pr_stack

# Where a PR stands with moody-blues itself.
READY, RUNNING, CI_RUNS = "ready", "running", "ci_runs"
VERIFIED, CI_STOPS = "verified", "ci_stops"
OUT_OF_SCOPE, BASELINE = "out_of_scope", "baseline"
Standing = Literal["ready", "running", "ci_runs", "verified", "ci_stops", "out_of_scope", "baseline"]

MOVES = {READY: "it is verified first", RUNNING: "it is being verified", CI_RUNS: "its checks still run"}
STOPS = {VERIFIED: "verified at this head", CI_STOPS: "its checks are not green",
         OUT_OF_SCOPE: "never verified at this head (exclude or path_globs)",
         BASELINE: "never verified at this head (baseline)"}

# GitHub lists no check on a new commit until the first workflow starts, which takes seconds. Far under the minute
# between two prechecks, so that the second one that sees the head decides, also when it starts a little early.
CHECKS_APPEAR = datetime.timedelta(seconds=10)
# A second and later try of the same head waits this long for each worker that ended without a result.
RETRY_AFTER = datetime.timedelta(minutes=30)
# A crash or a restart of crazy-diamond heals at its next precheck, or when the run of its agent ends.
TELL_AFTER = datetime.timedelta(minutes=30)
# written_at has whole seconds, and the clock of the file system runs a little behind.
SAVED_MARGIN = datetime.timedelta(seconds=1)

Key = str  # of a PR: owner/repo#12
Time = str


class Settings(TypedDict):
    require_ci_green: bool
    max_parallel_workers: int


class PullRequest(TypedDict):
    key: Key
    repo: str
    number: int
    head_sha: str
    head_ref: str | None  # null: the branch is in a fork
    base_ref: str
    ci: Literal["green", "pending", "failed", "none"]  # none: it has no check
    # What the config says about the PR. unknown: none of its first files matches path_globs, and it has more files.
    # null: a worker runs on it, so nobody asked.
    scope: Literal["excluded", "wanted", "unwanted", "unknown"] | None


class Moves(TypedDict):
    why: str
    since: Time


class Head(TypedDict):
    head_sha: str
    seen_at: Time  # when a precheck first saw this head
    moves: Moves | None  # why the PR is expected to change without a person, and since when without a break
    needs_worker: str | None  # why it cannot be carried over; null: no comparison has said so
    # The findings of earlier runs that alone keep it from being carried over, unless somebody decided on them, which only
    # crazy-diamond can say. null: no comparison found any while its outlook was unreadable.
    maybe_decided: list[str] | None


class SavedHead(Head):
    waiting: str  # what the PR waits for, or that it waits for nothing, for state.py show


class RunningWorker(TypedDict):
    state: Literal["running"]


class FailedWorkers(TypedDict):
    """All workers of the PR's head so far ended without a result."""
    state: Literal["failed"]
    failures: int
    failed_at: Time


class OutlookPr(TypedDict):
    head_sha: str
    work: str | None  # why crazy-diamond works on it; null: it does not
    work_from: Time | None  # there is work from this time on; null: from no time
    ci: bool  # its checks run, and crazy-diamond fixes a failure


class Outlook(TypedDict):
    """What crazy-diamond will still do by itself, as its outlook.json said at written_at."""
    state: Literal["read"]
    written_at: Time
    prs: dict[Key, OutlookPr]


class UnreadableOutlook(TypedDict):
    """Nobody knows what crazy-diamond will do. It has no prs, so that it cannot pass for one with nothing to do."""
    state: Literal["unreadable"]
    why: str
    since: Time
    reported: bool  # the owner has heard of it


class Looked(TypedDict):
    """The answer to Look, with the PRs that it named."""
    artifacts: dict[Key, bool]  # whether the head has an artifact
    files: dict[Key, bool]  # whether any file matches path_globs; without the PRs whose head has an artifact
    findings_saved_at: dict[Key, Time | None]  # null: the head has no artifact, or one without a finding


class Compared(TypedDict):
    """The answer to Compare. With both null, the PR was carried over."""
    key: Key
    needs_worker: str | None
    maybe_decided: list[str] | None


class Memory(TypedDict):
    waits: str | None  # why no worker may start on this machine now; null: one may


class Facts(TypedDict):
    now: Time
    settings: Settings
    # open: a PR that is ready is compared before it gets a worker. over: no time is left for that, and a PR that was not
    # compared waits for the next run. off: a dry run, in which every PR that is ready would start.
    comparing: Literal["open", "over", "off"]
    prs: list[PullRequest]
    complete: bool  # these are all open PRs
    seen: dict[Key, str]  # the heads that were there before moody-blues
    heads: dict[Key, Head]  # of the last run
    workers: dict[Key, RunningWorker | FailedWorkers]  # also of PRs that are not in prs
    outlook: Outlook | UnreadableOutlook | None  # null: no crazy-diamond works on these PRs
    looked: Looked | None  # null: not yet
    compared: list[Compared]  # in the order of the answers
    memory: Memory | None  # null: not asked


class LookAt(TypedDict):
    key: Key
    files: bool  # without an artifact, all files of the PR are needed


class Look(TypedDict):
    do: Literal["look"]
    artifacts: list[LookAt]
    findings_saved_at: list[Key]


class Compare(TypedDict):
    do: Literal["compare"]
    key: Key


class AskMemory(TypedDict):
    do: Literal["ask_memory"]
    idle: bool  # no worker runs
    standings: dict[Key, Standing]


class Finish(TypedDict):
    do: Literal["finish"]
    standings: dict[Key, Standing]
    heads: dict[Key, SavedHead]
    forget_seen: list[Key]  # the PRs whose head moved, and when all open PRs are known, the closed ones; sorted
    ready: int  # how many PRs may be verified
    free_slots: int
    start: list[Key]  # the first one first; may be more than the free slots
    tell_unreadable: bool  # the owner has to hear that crazy-diamond is unreadable
    wake: bool  # there is something to do for an agent


Answer = Union[Look, Compare, AskMemory, Finish]


def decide(facts: Facts) -> Answer:
    if facts["looked"] is None:
        return _look(facts)
    now, outlook = _time(facts["now"]), facts["outlook"]
    board = _Board(facts, now)
    for result in facts["compared"]:
        board.add_compared(result)
    ready = board.ready()
    if facts["comparing"] != "off":
        compared = [key for key in ready if board.heads[key]["needs_worker"] is not None]
        if facts["comparing"] == "open" and compared != ready:
            return {"do": "compare", "key": next(key for key in ready if key not in compared)}
        ready = compared
    running = sum(worker["state"] == "running" for worker in facts["workers"].values())
    free_slots = max(0, facts["settings"]["max_parallel_workers"] - running)
    if ready and free_slots and facts["memory"] is None:
        return {"do": "ask_memory", "idle": not running, "standings": board.standings}
    memory_waits = facts["memory"] and facts["memory"]["waits"]
    start = ready if free_slots and not memory_waits else []
    tell = _is_unreadable(outlook) and _is_long(outlook, now) and not outlook["reported"]
    said = board.waiting(free_slots, memory_waits)
    return {"do": "finish", "standings": board.standings,
            "heads": {key: {**head, "waiting": said[key]} for key, head in board.heads.items()},
            "forget_seen": _forget_seen(facts), "ready": len(ready), "free_slots": free_slots, "start": start,
            "tell_unreadable": tell, "wake": bool(start or tell)}


def _time(text):
    return datetime.datetime.fromisoformat(text)


def _is_unreadable(outlook):
    return outlook is not None and outlook["state"] == "unreadable"


def _is_long(unreadable, now):
    return now >= _time(unreadable["since"]) + TELL_AFTER


def _forget_seen(facts):
    by_key = {pr["key"]: pr["head_sha"] for pr in facts["prs"]}
    return sorted(key for key, sha in facts["seen"].items()
                  if (by_key[key] != sha if key in by_key else facts["complete"]))


def _ci(facts, pr):
    return pr["ci"] if facts["settings"]["require_ci_green"] else "green"


def _standing_without_look(facts, pr):
    """Where the PR stands, or None when that depends on whether its head has an artifact."""
    worker = facts["workers"].get(pr["key"])
    if worker and worker["state"] == "running":
        return RUNNING
    if pr["scope"] == "excluded":
        return OUT_OF_SCOPE
    if facts["seen"].get(pr["key"]) == pr["head_sha"]:
        return OUT_OF_SCOPE if pr["scope"] == "unwanted" else BASELINE
    return None


def _look(facts):
    outlook = facts["outlook"]
    is_read = outlook is not None and outlook["state"] == "read"
    return {"do": "look",
            "artifacts": [{"key": pr["key"], "files": pr["scope"] == "unknown" and _ci(facts, pr) == "green"}
                          for pr in facts["prs"] if _standing_without_look(facts, pr) is None],
            "findings_saved_at": [pr["key"] for pr in facts["prs"]] if is_read else []}


def _standing(facts, pr, seen_at, now):
    known = _standing_without_look(facts, pr)
    if known:
        return known
    if facts["looked"]["artifacts"][pr["key"]]:
        return VERIFIED
    ci = _ci(facts, pr)
    if ci == "failed" or (ci == "none" and now >= seen_at + CHECKS_APPEAR):
        return CI_STOPS
    if pr["scope"] == "unwanted" or (pr["scope"] == "unknown" and ci == "green" and not facts["looked"]["files"][pr["key"]]):
        return OUT_OF_SCOPE
    return READY if ci == "green" else CI_RUNS


def _head(known, pr, now):
    if known and known["head_sha"] == pr["head_sha"]:
        return dict(known)
    return {"head_sha": pr["head_sha"], "seen_at": now, "moves": None, "needs_worker": None, "maybe_decided": None}


class _Board:
    def __init__(self, facts, now):
        self.now, self.now_text = now, facts["now"]
        self.workers, self.outlook = facts["workers"], facts["outlook"]
        self.findings_saved_at = facts["looked"]["findings_saved_at"]
        self.prs = {pr["key"]: pr for pr in facts["prs"]}
        self.heads = {key: _head(facts["heads"].get(key), pr, facts["now"]) for key, pr in self.prs.items()}
        self.standings = {key: _standing(facts, pr, _time(self.heads[key]["seen_at"]), now)
                          for key, pr in self.prs.items()}
        self.below = pr_stack.below({key: (pr["head_ref"], pr["base_ref"]) for key, pr in self.prs.items()})
        self._note_moves()

    def add_compared(self, result):
        head = self.heads[result["key"]]
        if result["maybe_decided"] is not None:
            head["maybe_decided"] = result["maybe_decided"]
        elif result["needs_worker"] is not None:
            head["needs_worker"] = result["needs_worker"]
        else:
            self.standings[result["key"]] = VERIFIED
            self._note_moves()

    def _crazy_diamond_moves(self, key):
        """Why crazy-diamond is expected to change the PR without a person, or None."""
        if self.outlook is None:
            return None

        def is_news(at):
            return _time(at) > _time(self.outlook["written_at"]) - SAVED_MARGIN

        other = self.outlook["prs"].get(key)
        if other is None:
            if is_news(self.heads[key]["seen_at"]):
                return "crazy-diamond has not looked at it yet"
        elif other["head_sha"] != self.prs[key]["head_sha"]:
            return "crazy-diamond has not looked at its new head yet"
        elif other["work"] is not None:
            return f"crazy-diamond is on it: {other['work']}"
        elif other["work_from"] is not None and self.now >= _time(other["work_from"]):
            return f"crazy-diamond takes it up from {other['work_from']} on"
        saved_at = self.findings_saved_at[key]
        if saved_at is not None and is_news(saved_at):
            return "crazy-diamond has not looked at its verification yet"
        return "its checks still run, and crazy-diamond fixes a failure" if other and other["ci"] else None

    def _note_moves(self):
        """Puts on each head why the PR is expected to change, and since when it has been without a break.
        While crazy-diamond is unreadable, a reason only it can give stays as it was, so that a file that is gone for a
        moment does not start the wait again. After a long time nobody knows whether the reason lasted, so it goes."""
        for key, head in self.heads.items():
            why = MOVES.get(self.standings[key])
            if why is None and _is_unreadable(self.outlook):
                if _is_long(self.outlook, self.now):
                    head["moves"] = None
                continue
            why = why or self._crazy_diamond_moves(key)
            since = head["moves"]["since"] if head["moves"] else self.now_text
            head["moves"] = {"why": why, "since": since} if why else None

    def _blocker(self, key):
        """Why the PR cannot be verified now although its own state allows it, or None."""
        head = self.heads[key]
        if _is_unreadable(self.outlook):
            unknown = f"crazy-diamond's outlook.json cannot be read: {self.outlook['why']}"
            if self.below[key]:
                return f"stacked: waits for {', '.join(sorted(self.below[key]))} below it: {unknown}"
            if head["needs_worker"] is None and head["maybe_decided"]:
                return (f"carry-over: somebody may have decided on findings of earlier runs, "
                        f"{', '.join(head['maybe_decided'])}, and {unknown}")
        for lower in sorted(self.below[key]):
            moves = self.heads[lower]["moves"]
            if moves and self.now < _time(moves["since"]) + pr_stack.WAIT_LIMIT:
                return f"stacked: waits for {lower} below it: {moves['why']}"
        worker = self.workers.get(key)
        if worker:
            again = _time(worker["failed_at"]) + (worker["failures"] - 1) * RETRY_AFTER
            if self.now < again:
                return (f"failed: {worker['failures']} workers ended without a result; "
                        f"the next one starts after {again.isoformat()}")
        return None

    def ready(self):
        """The PRs that may be verified now, the one that has waited longest first. A failed try goes to the back."""
        def waited_since(key):
            worker, pr = self.workers.get(key), self.prs[key]
            return (worker["failed_at"] if worker else self.heads[key]["seen_at"], pr["repo"], pr["number"])
        return sorted((key for key, s in self.standings.items() if s == READY and self._blocker(key) is None),
                      key=waited_since)

    def waiting(self, free_slots, memory_waits):
        """{key: SavedHead.waiting}"""
        said = {}
        starting = [key for key in self.ready() if self.heads[key]["needs_worker"] is not None][:free_slots]
        for key, s in self.standings.items():
            if s != READY:
                said[key] = STOPS.get(s) or MOVES[s]
            elif blocker := self._blocker(key):
                said[key] = blocker
            elif self.heads[key]["needs_worker"] is None:
                said[key] = "ready: not yet compared with its verified head"
            else:
                said[key] = ("ready: waits for a free slot" if key not in starting else
                             f"ready: {memory_waits}" if memory_waits else "ready: starts next")
        return said
