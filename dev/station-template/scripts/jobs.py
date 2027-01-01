#!/usr/bin/env python3
"""A station that fixes the CI that fails on open pull requests, and what a verification found in them.

lib/station.py says how the base calls it. Python standard library only.
"""
from __future__ import annotations

import dataclasses
import datetime
import json
import os
import subprocess
import sys
import time

SCRIPTS_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(SCRIPTS_DIR, "..", "..", "..", "lib")))
import pr_stack  # noqa: E402
import state_writer  # noqa: E402
import station  # noqa: E402
from station import COMMON_SETTINGS, Answer, Input, Mistake, Refused, Stop, Stuck  # noqa: E402

STATION = os.path.basename(os.path.dirname(SCRIPTS_DIR))
FIX = "fix"
SUGGESTIONS = ("issue", "fix")  # what becomes of a PR whose verification has suggestions and nothing that blocks
MAX_ROUNDS = 3
GH_SECONDS = 20


@dataclasses.dataclass(frozen=True)
class Settings:
    authors: tuple
    fix_suggestions: bool


def read_settings(settings, mistakes):
    for name in settings:
        if name not in (*COMMON_SETTINGS, "only_suggestions"):
            mistakes.append(Mistake((name,), "there is no such item. This station has only_suggestions"))
    suggestions = settings.get("only_suggestions", "issue")
    if suggestions not in SUGGESTIONS:
        mistakes.append(Mistake(("only_suggestions",), f"must be {' or '.join(SUGGESTIONS)}, not {json.dumps(suggestions)}"))
    return Settings(tuple(a.lower() for a in settings.get("authors", ["@me"])), suggestions == "fix")


# ---------------------------------------------------------------- the memory

def read_memory(folder):
    try:
        with open(state_writer.memory_path(folder), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"counted": {}, "pulls": {}}


def take_in(memory, given, pulls):
    """The memory with the new results, and without the PRs that are not open any more."""
    now = int(time.time())
    results, counted = given.finished.new(memory["counted"], now)
    entries = {n: entry for n, entry in memory["pulls"].items() if int(n) in pulls}
    numbers = {station.pr_job_id(STATION, FIX, given.repository, n): str(n) for n in pulls}
    for result in results:
        if result.id not in numbers:
            continue
        entry = entries.setdefault(numbers[result.id], {"handled": [], "rounds": 0, "gave_up": None, "told": None})
        entry["handled"] = sorted({*entry["handled"], *result.inputs})
        entry["rounds"] += 1
        if entry["rounds"] >= MAX_ROUNDS and entry["gave_up"] is None:
            entry["gave_up"] = now
    return {"counted": counted, "pulls": entries}


# ---------------------------------------------------------------- the jobs

def open_pulls(github):
    return {p["number"]: p for p in github["pulls"] if p["state"] == "OPEN"}


def find(snapshot, github, memory):
    """The Answer. A PR that the station gave up on is stuck in place of its job."""
    pulls, jobs, stuck = open_pulls(github), [], []
    below = pr_stack.below({f"{snapshot.repository}#{n}": (None if p["fork"] else p["head"]["ref"], p["base"]["ref"])
                            for n, p in pulls.items()})
    for number, pull in pulls.items():
        if not pull["complete"] or not is_wanted(pull, snapshot.settings.authors, github["viewer"]):
            continue
        entry = memory["pulls"].get(str(number), {"handled": [], "gave_up": None})
        inputs = [i for i in inputs_of(pull, snapshot) if i.id not in entry["handled"]]
        if not inputs:
            continue
        job = station.pr_job(
            STATION, FIX, snapshot.repository, number, pull["head"]["sha"], inputs, since(pull, github), 1, needs_worker=True,
            pr_access="changes", below=[int(key.rpartition("#")[2]) for key in below[f"{snapshot.repository}#{number}"]])
        if entry["gave_up"] is None:
            jobs.append(job)
        else:
            stuck.append(Stuck(job.id, job.subject, str(entry["gave_up"]), f"{MAX_ROUNDS} rounds of fixes did not get it done"))
    return Answer(tuple(jobs), tuple(stuck))


def is_wanted(pull, authors, viewer):
    """One from a fork counts only when the viewer opened it, because a worker runs its code on the owner's computer."""
    author = pull["author"]
    if author is None:  # the account was deleted
        return False
    login = author["login"].lower()
    if "@me" in authors and login == viewer.lower():
        return True
    return (f"{login}[bot]" if author["kind"] == "Bot" else login) in authors and not pull["fork"]


def inputs_of(pull, snapshot):
    sha = pull["head"]["sha"]
    failed = dict.fromkeys(c["name"] for c in pull["checks"] if c["conclusion"] == "FAILURE")  # two workflows may have a check of the same name
    inputs = [Input(station.input_id("ci", sha[:7], name), "ci_failed", {"check": name}) for name in failed]
    findings = [f for n in snapshot.notes if (n.kind, n.pr, n.sha) == ("verification", pull["number"], sha)
                for f in n.data.get("findings", [])]
    if any(f["severity"] == "blocking" for f in findings) or (findings and snapshot.settings.fix_suggestions):
        inputs.append(Input(station.input_id("verification", sha[:7]), "verification", {"findings": findings}))
    job_id = station.pr_job_id(STATION, FIX, snapshot.repository, pull["number"])
    inputs += [Input(station.input_id("answer", q.item), "answer", {"item": q.item, "events": q.events})
               for q in snapshot.questions if q.id == job_id and q.events]
    return inputs


def since(pull, github):
    """When the first check of the commit began, or without one when GitHub was read."""
    started = [c["started_at"] for c in pull["checks"] if c["started_at"]] or [github["read_at"]]
    return min(int(datetime.datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp()) for at in started)


def scan(given):
    github = given.github()
    if given.look:
        memory = take_in(read_memory(given.memory), given, open_pulls(github))
    else:
        with state_writer.locked(given.memory) as writer:
            memory = take_in(read_memory(given.memory), given, open_pulls(github))
            writer.write_memory(memory)
    return find(given, github, memory)


# ---------------------------------------------------------------- publish and retry

def publish(snapshot):
    """Puts an error on the commit of each PR that is stuck, once."""
    memory, changed = read_memory(snapshot.memory), False
    for stuck in find(snapshot, snapshot.github(), memory).stuck:
        number, sha = str(stuck.subject["pr"]), stuck.subject["sha"]
        if memory["pulls"][number]["told"] == sha:
            continue
        if gh(f"repos/{snapshot.repository}/pulls/{number}", "--jq", ".head.sha") != sha:
            continue
        gh(f"repos/{snapshot.repository}/statuses/{sha}", "-f", "state=error", "-f", f"context={STATION}",
           "-f", f"description={stuck.reason}")
        with state_writer.locked(snapshot.memory) as writer:
            now = read_memory(snapshot.memory)
            if number in now["pulls"]:
                now["pulls"][number]["told"] = sha
                writer.write_memory(now)
                changed = True
    return changed


def gh(*args):
    done = subprocess.run(["gh", "api", *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=GH_SECONDS)
    if done.returncode == 4:
        raise Stop("gh is not logged in", "run `gh auth login`")
    if done.returncode:
        raise RuntimeError(f"gh api {args[0]}: {done.stderr.strip()}")
    return done.stdout.strip()


def retry(call, job_id):
    with state_writer.locked(call.memory) as writer:
        memory = read_memory(call.memory)
        for number, entry in memory["pulls"].items():
            if entry["gave_up"] is not None and station.pr_job_id(STATION, FIX, call.repository, number) == job_id:
                entry.update(rounds=0, gave_up=None)
                return writer.write_memory(memory)
    raise Refused(f"{job_id} is not stuck")


if __name__ == "__main__":
    sys.exit(station.main(sys.argv[1:], read_settings=read_settings, scan=scan, publish=publish, retry=retry))
