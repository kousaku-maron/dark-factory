"""Whether the worker behind a record that says "running" is still there.

A bot writes {"state": "running", "run", "dispatch", "started_at"} for each worker it starts and takes the record away
when the worker reports. When the agent that would hear the report dies, the record stays. So the precheck asks Orca
about the dispatch, and a record whose worker ended goes away without a person. Time alone decides only when Orca cannot
be asked, and for a record that never got its dispatch.

"run" names one start of a worker. A command that carries another run than the record's comes from a worker or an agent
whose record is already gone, and must change nothing. Python standard library only.
"""
from __future__ import annotations

import datetime
import json
import shutil
import subprocess
import time
import uuid

ASK_EVERY = datetime.timedelta(minutes=5)
# How long the agent has to handle the report of a worker that ended, before its record counts as lost. It is also how long
# Orca has to find the worker again: after a restart it can say that a worker ended which still works.
REPORT_GRACE = datetime.timedelta(minutes=10)
# How long the agent has between `state.py next` and the dispatch in the record.
START_LIMIT = datetime.timedelta(minutes=15)
NO_ANSWER_LIMIT = datetime.timedelta(hours=6)
ASK_SECONDS = 10  # for all records of one precheck together

ALIVE, ENDED = "alive", "ended"
ENDED_UNHANDLED = "the worker ended, and no agent handled its report"


def new_run():
    return uuid.uuid4().hex[:12]


def _parse(text):
    return datetime.datetime.fromisoformat(text)


def _dispatch_state(dispatch, timeout):
    """ALIVE, ENDED, or None when Orca gives no answer or cannot tell. A dispatch Orca does not know has ended. One that
    failed while its terminal lives may still be at work: Orca also calls a worker failed that was slow to start."""
    orca = shutil.which("orca")
    if orca is None:
        return None
    try:
        r = subprocess.run([orca, "orchestration", "worker-show", "--dispatch", dispatch, "--json"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=timeout)
        answer = json.loads(r.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    if not isinstance(answer, dict):
        return None
    error, result = answer.get("error"), answer.get("result")
    if isinstance(error, dict):
        return ENDED if error.get("code") == "dispatch_not_found" else None
    if answer.get("ok") is not True or not isinstance(result, dict) or not isinstance(result.get("state"), str):
        return None
    state, liveness = result["state"], result.get("liveness")
    if state == "succeeded" or liveness == "exited":
        return ENDED
    if result.get("stage") == "settled" or state in ("failed", "abandoned", "stopped"):
        return None if liveness in ("live", "unverifiable") else ENDED
    return None if liveness == "unverifiable" else ALIVE


def _agent_saw_end(record):
    """True after without_report. An end that Orca told of always has the time of that answer."""
    return bool(record.get("ended_at")) and not record.get("asked_at")


def _grace_end(record):
    return _parse(record["ended_at"]) + REPORT_GRACE


def _ask_at(record):
    """When Orca is asked about the worker next. Whether an ended one is lost takes an answer from after its grace."""
    asked_at = _parse(record.get("asked_at") or record["started_at"])
    if record.get("ended_at") and asked_at < _grace_end(record):
        return min(asked_at + ASK_EVERY, _grace_end(record))
    return asked_at + ASK_EVERY


def ask_orca(records, now):
    """{run: ALIVE, ENDED, or None} for the running records it is time to ask about. Call it outside the state lock."""
    answers, stop_at = {}, time.monotonic() + ASK_SECONDS
    for record in sorted(records, key=lambda r: r.get("asked_at") or r["started_at"]):
        if not record.get("dispatch") or _agent_saw_end(record) or now < _ask_at(record):
            continue
        left = stop_at - time.monotonic()
        if left <= 0:
            break
        answers[record["run"]] = _dispatch_state(record["dispatch"], left)
    return answers


def without_report(record, now):
    """The record after an agent saw that the worker ended without a report. The next precheck that begins gives it up,
    whatever Orca says: a worker that stopped without a report leaves its terminal open, and Orca calls it alive for as
    long."""
    return dict(record, ended_at=now.isoformat(), asked_at=None)


def check(record, answers, now, no_answer_limit=NO_ANSWER_LIMIT):
    """(the record as it is now, why its worker is lost or None). answers is what ask_orca returned. A worker that Orca
    says nothing clear about for no_answer_limit is lost; with None it counts as alive for as long. now is from before
    the PRs were read: a worker whose end an agent saw later may have pushed a newer head than the one that was read.
    Times are whole seconds, so an end in the same second as now may be later too."""
    if _agent_saw_end(record):
        return record, ENDED_UNHANDLED if now > _parse(record["ended_at"]) else None
    if not record.get("dispatch"):
        lost = now >= _parse(record["started_at"]) + START_LIMIT
        return record, "the agent run ended before it recorded a dispatch" if lost else None
    if record["run"] in answers:
        answer = answers[record["run"]]
        record = dict(record, asked_at=now.isoformat(),
                      silent_since=None if answer else record.get("silent_since") or now.isoformat())
        if answer is None and no_answer_limit and now >= _parse(record["silent_since"]) + no_answer_limit:
            return record, "Orca could say nothing about the worker for 6 hours"
        if answer == ALIVE:
            record["ended_at"] = None
        elif answer == ENDED:
            record["ended_at"] = record.get("ended_at") or now.isoformat()
    if record.get("ended_at") and not record.get("silent_since") and _parse(record["asked_at"]) >= _grace_end(record):
        return record, ENDED_UNHANDLED
    return record, None
