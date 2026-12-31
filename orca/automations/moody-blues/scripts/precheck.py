#!/usr/bin/env python3
"""Finds the open PRs that need read-only verification and writes <state>/pending.json.

    precheck.py [--home DIR] [--agent ID] [--skills-home DIR] [--dry-run]

One `gh api graphql` call reads the newest open PRs of the configured `authors` (default: you) in the configured
repositories. When a PR has more than 100 checks, further calls read the rest. A PR from a fork counts only when it is
yours.
PRs are filtered by baseline recorded head_sha (<state>/seen.json), exclude rules, require_ci_green,
path_globs (fetching paginated PR files only when a PR has more than 100 changed files), and whether
an immutable artifact already exists for the PR's current head_sha. turns.decide says which of them may be verified now: a
stack goes from the bottom up. It has no I/O: facts.py reads what it needs to know, and this file does what it answers.
A PR whose own diff is the verified one gets its artifact here, without a worker (carry_over.py). The others go to
pending.json when a worker slot is free and this machine has room for one more worker (machine_gate.py,
which writes in a folder of its own under /tmp).

What crazy-diamond will still do on the PRs is in the file `crazy_diamond_outlook` names. While that cannot be read, the
PRs it matters for wait. <state>/outlook_unreadable.json says since when, and after 30 minutes pending.json has
`outlook_unreadable`, next to the PRs that may start (maybe none), until `state.py ack-outlook-unreadable`.

It asks Orca about the workers that workers.json says run (worker_runs.py), so that a worker that died holds neither a
slot nor its PR.

Before querying PRs, when the Coding Agent is known (claude, antigravity, or codex), precheck
verifies that each enabled pstack skill exists under the agent's skill/plugin directories
(--skills-home, MOODY_BLUES_SKILLS_HOME, or HOME). When any skill is missing, it records
<state>/missing_skills.json and writes pending.json with `prs: []` and `missing_skills` once
until `state.py ack-missing-skills` marks it reported or the missing set changes. This runs before
baseline recording so a missing skill never writes <state>/seen.json.

When <state>/seen.json does not exist, the first run records every open PR's current head_sha
(including excluded, non-green, and path_globs-unmatched PRs) into <state>/seen.json and wakes
nobody (exit 1). On subsequent runs, PRs whose head_sha matches <state>/seen.json are skipped,
while new PRs and PRs whose head_sha moved are evaluated normally. --dry-run skips writing or
removing state files.

With report_to: notion, each run first starts send_reports.py when a report is due, or while the columns in Notion are
wrong, and does not wait for it.

With publish_commit_status, the run writes the commit statuses of the PRs' heads (pr_statuses.py) once the rest is done,
also when no worker can start. --dry-run prints them on stderr.

Last of all, the Blood program, when one is built from the current source, decides on the same facts, and what differs is
saved (blood_trial.py). The run acts on the answers of turns.decide only. --dry-run compares nothing.

Exit codes: 0 wrote pending.json (with --dry-run: it would be written); 1 nothing to do, busy, or
baseline recorded; 2 usage; 10 config; 11 gh auth; 12 GitHub API or gh failure; 13 a commit status that
GitHub refuses or something else writes. A stop (10 and up) is printed as `stopped (<code> <kind>): <message>`
and written to <state>/stop.json. Code 13 stops nothing: a run that has PRs to start exits 0 and only records it.
14 stops nothing either and is not in stop.json: it takes the place of 1 while <state>/columns.json says that the columns in
Notion are wrong, and `columns (14): <message>` says what the owner has to change.
"""
from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import sys
import time

import artifact_fields
import artifact_store
import blood_trial
import carry_over
import cli_args
import facts
import github
import installed_skills
import machine_gate
import model
import moody_blues
import pr_authors
import pr_checks
import pr_statuses
import report_columns
import report_queue
import report_sender
import report_to
import state_files
import state_writer
import turns
import worker_runs

SENDER = os.path.join(moody_blues.SCRIPTS_DIR, "send_reports.py")
BUSY_PENDING_SECONDS = 15 * 60
# For all comparisons of one run together. The Automation kills the precheck after 60 seconds, and a killed one starts
# nothing at all.
CARRY_OVER_SECONDS = 15
STOP_CODES = {"config": 10, "auth": 11, "api": 12, "status": 13}
WRONG_COLUMNS = 14
_MISSING = object()

PR_FIELDS = f"""
      number url title isDraft isCrossRepository headRefName headRefOid baseRefName baseRef {{ target {{ oid }} }}
      repository {{ nameWithOwner }}
      {pr_authors.AUTHOR_FIELDS}
      labels(first: 20) {{ nodes {{ name }} }}
      commits(last: 1) {{ nodes {{ commit {{ oid {pr_checks.ROLLUP_FIELDS} }} }} }}
      files(first: {github.MAX_FILES}) {{ totalCount nodes {{ path }} }}"""


class Stop(Exception):
    def __init__(self, kind, message, *, cannot_start=False):
        super().__init__(message)
        self.kind = kind
        self.code = STOP_CODES[kind]
        self.message = message
        self.cannot_start = cannot_start  # what the workers need cannot be resolved


def split_repo(repo):
    owner, name = repo.split("/", 1)
    return owner, name


def search_query(cfg):
    """(query, search string, {alias: repo}) for the GraphQL call that finds the PRs."""
    aliases = {f"r{i}": repo for i, repo in enumerate(cfg.repositories)}
    checks = "".join(
        f'\n  {a}: repository(owner: "{split_repo(r)[0]}", name: "{split_repo(r)[1]}") {{ nameWithOwner }}'
        for a, r in aliases.items()
    )
    query = (
        f"query($q: String!) {{\n  viewer {{ login }}{checks}\n"
        f"  search(query: $q, type: ISSUE, first: {github.MAX_PRS}) {{\n    issueCount\n"
        f"    nodes {{ ... on PullRequest {{{PR_FIELDS}\n    }} }}\n  }}\n}}"
    )
    q = f"is:pr is:open {pr_authors.search_terms(cfg.authors)} archived:false sort:updated-desc " + " ".join(
        f"repo:{r}" for r in cfg.repositories
    )
    return query, q, aliases


def age(path):
    try:
        return time.time() - os.path.getmtime(path)
    except FileNotFoundError:
        return None


def busy(state):
    """True while an agent starts the workers of pending.json, or is about to."""
    pending = age(state.pending)
    return pending is not None and pending < BUSY_PENDING_SECONDS


def parse_seen(data, path):
    """Validates seen.json shape and returns (baseline_at, {pr_key: head_sha})."""
    if not isinstance(data, dict):
        raise Stop("config", f"{path}: seen.json must be an object")
    baseline_at = data.get("baseline_at")
    prs = data.get("prs")
    if not isinstance(baseline_at, str) or not baseline_at.strip():
        raise Stop("config", f"{path}: seen.json missing valid baseline_at")
    if not isinstance(prs, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in prs.items()):
        raise Stop("config", f"{path}: seen.json prs must be a mapping of PR key to head_sha")
    return baseline_at, dict(prs)


def check_workers(cfg, workers, answers, now):
    """workers.json without the records that are settled. A worker that ended without an artifact for its head leaves a
    failed record, so that its slot is free and the PR gets another worker."""
    kept = {}
    for key, record in workers.items():
        repo, number = key.rsplit("#", 1)
        if os.path.lexists(artifact_store.artifact_path(cfg.artifacts_dir, repo, int(number), record["head_sha"])):
            continue
        if record["state"] == state_files.RUNNING:
            record, why = worker_runs.check(record, answers, now)
            if why:
                record = state_files.failed_record(record, now)
                print(f"verified again: {key}: {why}", file=sys.stderr)
        kept[key] = record
    return kept


def track_unreadable(state, outlook, path, now, *, dry_run):
    """The outlook that facts.read_outlook gave. An unreadable one gets the time since which it has been so without a
    break, and whether the owner has heard of it, from outlook_unreadable.json."""
    with state_writer.locked(state, dry_run=dry_run) as writer:
        if outlook is None or outlook["state"] != "unreadable":
            writer.write_outlook_unreadable(None)
            return outlook
        print(f"warning: crazy-diamond's {path} cannot be read: {outlook['why']}", file=sys.stderr)
        known = state_files.read_json(state.outlook_unreadable) or {"since": now.isoformat(), "reported": False}
        writer.write_outlook_unreadable(
            {"since": known["since"], "why": outlook["why"], "path": path, "reported": known["reported"]})
    return {**outlook, "since": known["since"], "reported": known["reported"]}


def try_carry_over(cfg, pr, decided, stop_at, dry_run) -> turns.Compared:
    try:
        why = carry_over.carry_over(cfg, pr, decided, stop_at, dry_run=dry_run)
    except carry_over.MaybeDecided as e:
        return {"key": pr.key, "needs_worker": None, "maybe_decided": e.findings}
    return {"key": pr.key, "needs_worker": why, "maybe_decided": None}


def look_and_carry_over(cfg, prs, known, decided, decide, *,
                        dry_run) -> tuple[turns.Facts, turns.AskMemory | turns.Finish]:
    """Does what turns.decide answers, until only the room on this machine is open. Returns the facts it knows by then,
    and the answer to them. prs is {key: model.PR}, decided comes from facts.read_outlook, and decide is
    turns.decide or one that does the same."""
    while True:
        answer = decide(known)
        if answer["do"] == "look":
            known = {**known, "looked": facts.look(cfg, prs, answer)}
            stop_at = time.monotonic() + CARRY_OVER_SECONDS
        elif answer["do"] != "compare":
            return known, answer
        elif known["compared"] and time.monotonic() > stop_at:
            known = {**known, "comparing": "over"}
        else:
            key = answer["key"]
            result = try_carry_over(cfg, prs[key], None if decided is None else decided.get(key) or {}, stop_at,
                                    dry_run)
            why = result["needs_worker"]
            if why and known["compared"] and time.monotonic() > stop_at:
                known = {**known, "comparing": "over"}  # it got no fair share of the time, and is the first in the next run
                continue
            known = {**known, "compared": [*known["compared"], result]}
            if result["maybe_decided"] is None:
                print(f"{key}: {f'needs a worker: {why}' if why else 'carried over to the new head'}", file=sys.stderr)


def pending_data(cfg, prs, worker_launch, **more):
    return {"generated_at": state_files.now_iso(), "prs": prs, "checks": dict(cfg.checks),
            "skills": list(cfg.enabled_skills()), "artifacts_dir": cfg.artifacts_dir,
            "max_parallel_workers": cfg.max_parallel_workers, **more, **worker_launch}


def find_missing_skills(cfg, worker_launch, skills_home):
    """The missing_skills of pending.json, or None when every skill is there or nobody knows the Coding Agent."""
    agent = (worker_launch.get("worker_model") or {}).get("agent")
    if not agent:
        return None
    missing, searched = installed_skills.find_missing_skills(
        agent, cfg.pstack_skills(), installed_skills.resolve_skills_home(skills_home))
    return {"agent": agent, "skills": missing, "searched": searched} if missing else None


def missing_skills_record(state, missing):
    """What missing_skills.json says about them. The same ones keep their time, and whether the owner has heard of them."""
    prev = state_files.read_json(state.missing_skills) or {}
    same = prev.get("agent") == missing["agent"] and sorted(prev.get("skills") or []) == sorted(missing["skills"])
    return {"agent": missing["agent"], "skills": sorted(missing["skills"]), "searched": missing["searched"],
            "since": prev["since"] if same and prev.get("since") else state_files.now_iso(),
            "reported": bool(same and prev.get("reported"))}


def check_missing_skills(cfg, state, worker_launch, skills_home, dry_run=False):
    """Returns None to proceed, 0 if pending.json was written with missing_skills, or 1 if already reported."""
    missing = find_missing_skills(cfg, worker_launch, skills_home)
    if not missing:
        with state_writer.locked(state, dry_run=dry_run) as writer:
            writer.write_missing_skills(None)
        return None
    payload = pending_data(cfg, [], worker_launch, missing_skills=missing)
    with state_writer.locked(state, dry_run=dry_run) as writer:
        record = missing_skills_record(state, missing)
        if record["reported"]:
            writer.write_pending(None)
            print(f"missing skills already reported for {missing['agent']}: {', '.join(missing['skills'])}")
            return 1
        writer.write_missing_skills(record)
        writer.write_pending(payload)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def read_seen(state):
    """(baseline_at, {pr_key: head_sha}) of seen.json, or None before the first run."""
    try:
        data = state_files.read_json(state.seen, default=_MISSING)
    except ValueError as e:
        raise Stop("config", f"{state.seen}: invalid JSON: {e}") from None
    except OSError as e:
        raise Stop("config", f"{state.seen}: cannot read: {e}") from None
    return None if data is _MISSING else parse_seen(data, state.seen)


@contextlib.contextmanager
def github_stops():
    """What fails on GitHub, or makes no sense in its answer, stops the run."""
    try:
        yield
    except github.GhError as e:
        raise Stop(e.kind, e.message) from None
    except artifact_fields.ArtifactError as e:
        raise Stop("api", str(e)) from None


@github_stops()
def read_prs(cfg):
    """(the open PRs, whether these are all of them)."""
    query, q, aliases = search_query(cfg)
    data = github.graphql(query, {"q": q}, repo_aliases=aliases)
    search = data.get("search")
    if not isinstance(search, dict):
        raise Stop("api", "GitHub GraphQL response missing search object")
    pr_nodes = pr_authors.keep_wanted([n for n in search.get("nodes") or [] if n and "number" in n], cfg.authors,
                                      data["viewer"]["login"])
    github.complete_contexts(pr_nodes)
    prs = [model.parse_pr(n) for n in pr_nodes]
    raw_count = search.get("issueCount")
    has_count = isinstance(raw_count, int) and not isinstance(raw_count, bool)
    if has_count and raw_count > github.MAX_PRS:
        print(
            f"warning: {raw_count} open PRs; checking the {github.MAX_PRS} most recently updated",
            file=sys.stderr,
        )
    return prs, has_count and raw_count <= github.MAX_PRS


def record_baseline(cfg, state, *, dry_run):
    baseline_prs = {pr.key: pr.head_sha for pr in read_prs(cfg)[0]}
    with state_writer.locked(state, dry_run=dry_run) as writer:
        writer.write_seen({"baseline_at": state_files.now_iso(), "prs": baseline_prs})
        writer.write_pending(None)
    print(
        f"baseline{' (dry-run): would record' if dry_run else ': recorded'} {len(baseline_prs)} PRs; "
        "only new PRs or new commits from now on wake the agent"
    )


@dataclasses.dataclass(frozen=True)
class Judged:
    """The open PRs as one run found them."""
    prs: dict  # {key: model.PR}
    records: dict  # workers.json
    last_heads: dict  # heads.json of the last run
    facts: turns.Facts
    answer: turns.AskMemory | turns.Finish

    @property
    def standings(self):
        return self.answer["standings"]


@github_stops()
def judge(cfg, state, seen_prs, decide, *, dry_run, compare=None, outlook_of=None):
    """The Judged of now. A PR that can do without a worker got its artifact, and workers.json is up to date. With dry_run
    nothing is saved. compare: whether PRs are compared with their verified head, by default without dry_run.
    outlook_of(now) gives what facts.read_outlook does, by default that and outlook_unreadable.json is up to date."""
    now = state_files.utcnow()
    running = [r for r in (state_files.read_json(state.workers) or {}).values() if r["state"] == state_files.RUNNING]
    answers = worker_runs.ask_orca(running, now)
    prs, complete = read_prs(cfg)
    by_key = {pr.key: pr for pr in prs}
    with state_writer.locked(state, dry_run=dry_run) as writer:
        workers = check_workers(cfg, state_files.read_json(state.workers) or {}, answers, now)
        workers = {key: r for key, r in workers.items() if r["state"] == state_files.RUNNING or (
            by_key[key].head_sha == r["head_sha"] if key in by_key else not complete)}
        writer.write_workers(workers)
    heads = (state_files.read_json(state.heads) or {}).get("prs") or {}
    if outlook_of:
        outlook, decided = outlook_of(now)
    else:
        outlook, decided = facts.read_outlook(cfg.crazy_diamond_outlook, now)
        outlook = track_unreadable(state, outlook, cfg.crazy_diamond_outlook, now, dry_run=dry_run)
    known, answer = look_and_carry_over(cfg, by_key, facts.gather(
        cfg, by_key, complete=complete, seen=seen_prs, heads=heads, workers=workers, outlook=outlook,
        now=now, compare=not dry_run if compare is None else compare), decided, decide, dry_run=dry_run)
    return Judged(by_key, workers, heads, known, answer)


def heads_to_save(judged, heads):
    """The PRs of heads.json. An entry has maybe_decided only when there is something in it."""
    def entry(key, head):
        last = judged.last_heads.get(key) or {}
        return {**(last if last.get("head_sha") == head["head_sha"] else {}),
                **{name: value for name, value in head.items() if name != "maybe_decided" or value}}
    return {key: entry(key, heads[key]) for key in judged.prs}


def start_sender(cfg, state, home):
    """Starts the process that writes the reports that are due to Notion, and that looks whether wrong columns are right by
    now. Says which reports failed the last time."""
    if os.path.exists(state.columns):
        with state_writer.locked(state) as writer:
            if not wrong_columns(cfg, state):  # it is about a database that the reports do not go to
                writer.write_columns(None)
    if cfg.report_to.to != report_to.NOTION:
        return
    reports = state_files.read_json(state.reports) or {}
    due = report_queue.waiting(reports)
    for key in due:
        if reports[key]["error"]:
            print(f"warning: the report of {key} is not in Notion and is tried again: {reports[key]['error']}",
                  file=sys.stderr)
    columns = wrong_columns(cfg, state)
    if columns:
        print(report_columns.warning(columns), file=sys.stderr)
    if due or columns:
        report_sender.start(SENDER, home)


def wrong_columns(cfg, state):
    """The columns.json about the database that the reports go to, or None."""
    columns = state_files.read_json(state.columns)
    return columns if report_columns.is_about(columns, cfg.report_to) else None


def resolve_launch(cfg, home, agent, *, check_quota):
    try:
        return moody_blues.resolve_worker_launch(cfg, home, agent=agent, check_quota=check_quota)
    except moody_blues.ConfigError as e:
        raise Stop("config", str(e), cannot_start=True) from None


@dataclasses.dataclass(frozen=True)
class Outcome:
    """How a run ended that did not stop."""
    code: int  # 0 or 1
    board: Judged | None = None  # None: the run did not judge the PRs
    cannot_start: bool = False  # a skill is missing, so no worker can start
    busy: bool = False


def check_config(cfg, home, agent=None):
    """How to start a worker, without a look at the quota, or raises Stop."""
    public = report_to.public_problem(cfg.report_to, cfg.repositories)
    if public:
        raise Stop("config", public, cannot_start=True)
    return resolve_launch(cfg, home, agent, check_quota=False)


def save_heads(writer, judged, answer, seen):
    """Saves what the run found out about the heads. seen is from read_seen."""
    baseline_at, seen_prs = seen
    writer.write_heads({"checked_at": judged.facts["now"], "prs": heads_to_save(judged, answer["heads"])})
    if answer["forget_seen"]:
        writer.write_seen({"baseline_at": baseline_at, "prs": {
            key: sha for key, sha in seen_prs.items() if key not in answer["forget_seen"]}})


def pending_prs(cfg, judged, answer, keys):
    """The prs of pending.json."""
    prs = []
    for pr in (judged.prs[key] for key in keys):
        review_mode, previous_sha = artifact_store.resolve_review_mode(
            cfg.artifacts_dir, pr.repo, pr.number, pr.head_sha
        )
        prs.append(dict(pr.to_dict(review_mode=review_mode, previous_sha=previous_sha),
                        needs_worker=answer["heads"][pr.key]["needs_worker"]))
    return prs


def run(cfg, state, home, decide, agent=None, skills_home=None, dry_run=False):
    """Returns the Outcome, or raises Stop."""
    if busy(state):
        print("busy: a run is about to start workers")
        return Outcome(1, busy=True)
    worker_launch = check_config(cfg, home, agent)
    skill_rc = check_missing_skills(cfg, state, worker_launch, skills_home, dry_run=dry_run)
    if skill_rc is not None:
        return Outcome(skill_rc, cannot_start=True)

    seen = read_seen(state)
    if seen is None:
        record_baseline(cfg, state, dry_run=dry_run)
        return Outcome(1)

    judged = judge(cfg, state, seen[1], decide, dry_run=dry_run)
    answer, memory_waits = judged.answer, None
    if answer["do"] == "ask_memory":
        gate = machine_gate.ask_for_worker(machine_gate.LOOK if dry_run else machine_gate.RESERVE, cfg.state_dir,
                                           idle=answer["idle"])
        memory_waits = None if gate.start else str(gate)
        answer = decide({**judged.facts, "memory": {"waits": memory_waits}})
    with state_writer.locked(state, dry_run=dry_run) as writer:
        save_heads(writer, judged, answer, seen)
        if not answer["wake"]:
            writer.write_pending(None)
    if not answer["wake"]:
        print(f"nothing to do: {answer['ready']} PRs may be verified, {answer['free_slots']} worker slots are free"
              + (f", but {memory_waits}" if memory_waits else ""))
        return Outcome(1, judged)

    prs = pending_prs(cfg, judged, answer, answer["start"])
    worker_launch = resolve_launch(cfg, home, agent, check_quota=True)
    outlook = judged.facts["outlook"]
    payload = pending_data(cfg, prs, worker_launch, **(
        {"outlook_unreadable": {"since": outlook["since"], "why": outlook["why"], "path": cfg.crazy_diamond_outlook}}
        if answer["tell_unreadable"] else {}))
    with state_writer.locked(state, dry_run=dry_run) as writer:
        writer.write_pending(payload)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return Outcome(0, judged)


def stop_record(state, stop):
    """What stop.json says about the Stop. One that goes on keeps its time, whether the owner has heard of it, and when
    jobs.py handed it to an agent."""
    previous = state_files.read_json(state.stop) or {}
    same = previous.get("code") == stop.code and previous.get("message") == stop.message
    return {
        "code": stop.code,
        "kind": stop.kind,
        "message": stop.message,
        "since": previous["since"] if same else state_files.now_iso(),
        "reported": bool(previous.get("reported")) if same else False,
        **({"taken_at": previous["taken_at"]} if same and "taken_at" in previous else {}),
    }


def record_stop(state, stop):
    with state_writer.locked(state) as writer:
        writer.write_stop(stop_record(state, stop))


def stop_of(state, look):
    """What stop.json would say after look(), which saves nothing, or None."""
    try:
        look()
    except Stop as e:
        return stop_record(state, e)
    saved = state_files.read_json(state.stop)
    return saved if saved and saved["kind"] == "status" else None  # only a run that writes the statuses knows better


def report_stop(state, stop, *, dry_run):
    """Records and prints the Stop, and returns its exit code."""
    if not dry_run:
        record_stop(state, stop)
    line = f"stopped ({stop.code} {stop.kind}): {stop.message}"
    print(line)
    print(line, file=sys.stderr)
    return stop.code


def clear_stop(state, *, keep_status, dry_run):
    with state_writer.locked(state, dry_run=dry_run) as writer:
        if not (keep_status and (state_files.read_json(state.stop) or {}).get("kind") == "status"):
            writer.write_stop(None)


def end(cfg, state, outcome):
    """The exit code of a run without a Stop."""
    columns = wrong_columns(cfg, state)
    if outcome.code != 1 or outcome.busy or not columns:
        return outcome.code
    line = f"columns ({WRONG_COLUMNS}): {columns['message']}"
    print(line)
    print(line, file=sys.stderr)
    return WRONG_COLUMNS


def say_cannot_start(cfg, state, started, *, dry_run):
    """Writes the commit statuses of a run in which no worker can start. That is what the owner hears about, so whatever
    fails here is only a warning, and what judge finds is not saved."""
    try:
        seen = read_seen(state)
        if seen is None:
            return
        board = judge(cfg, state, seen[1], turns.decide, dry_run=True)
    except Stop as e:
        problems = [e.message]
    else:
        problems, _ = pr_statuses.publish(cfg, board, started, can_start=False, dry_run=dry_run)
    for problem in problems:
        print(f"warning: commit statuses: {problem}", file=sys.stderr)


def main(argv):
    started = time.monotonic()
    home, rest = cli_args.home_arg(argv)
    agent, rest = cli_args.agent_arg(rest)
    skills_home, rest = cli_args.skills_home_arg(rest)
    dry_run, rest = cli_args.dry_run_arg(rest)
    if rest:
        return cli_args.usage_exit(
            "usage: precheck.py [--home DIR] [--agent ID] [--skills-home DIR] [--dry-run]"
        )
    trial = blood_trial.Trial(started)
    try:
        decide = turns.decide if dry_run else trial.decide
        code = run_and_record(home, started, lambda cfg, state: run(
            cfg, state, home, decide, agent=agent, skills_home=skills_home, dry_run=dry_run), dry_run=dry_run)
    except state_writer.LockBusy as e:
        print(f"busy: {e}")
        code = 1
    trial.compare(home)
    return code


def load(home):
    """(the config, the State), or raises Stop."""
    try:
        cfg = moody_blues.load_config(home)
    except moody_blues.ConfigError as e:
        raise Stop("config", str(e)) from None
    return cfg, state_files.State.from_dir(cfg.state_dir)


def run_and_record(home, started, run, *, dry_run=False):
    """The exit code of run(cfg, state), which returns an Outcome. A Stop is in stop.json, which goes away with the next run
    that has none. The commit statuses come last, so that nothing waits for them."""
    state = state_files.State.from_dir(os.path.join(home, moody_blues.DEFAULT_STATE_DIR))
    try:
        cfg, state = load(home)
        if not dry_run:
            start_sender(cfg, state, home)
        outcome = run(cfg, state)
    except Stop as e:
        code = report_stop(state, e, dry_run=dry_run)
        if e.cannot_start and cfg.publish_commit_status:
            say_cannot_start(cfg, state, started, dry_run=dry_run)
        return code
    if not cfg.publish_commit_status:
        clear_stop(state, keep_status=False, dry_run=dry_run)
        return end(cfg, state, outcome)
    problems, judged = [], False
    if outcome.board:
        problems, judged = pr_statuses.publish(cfg, outcome.board, started, dry_run=dry_run)
    if not problems:
        clear_stop(state, keep_status=not judged, dry_run=dry_run)
        if outcome.cannot_start:
            say_cannot_start(cfg, state, started, dry_run=dry_run)
        return end(cfg, state, outcome)
    stop = Stop("status", "; ".join(problems))
    if outcome.code == 1:
        return report_stop(state, stop, dry_run=dry_run)
    # Workers start all the same. A later run with nothing to start tells the owner.
    if not dry_run:
        record_stop(state, stop)
    print(f"warning: commit statuses: {stop.message}", file=sys.stderr)
    return outcome.code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
