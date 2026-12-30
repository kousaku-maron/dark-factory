#!/usr/bin/env python3
"""Finds the open PRs that need read-only verification and writes <state>/pending.json.

    precheck.py [--home DIR] [--agent ID] [--skills-home DIR] [--dry-run]

One `gh api graphql` call reads the newest open PRs of the configured `authors` (default: you) in the configured
repositories. When a PR has more than 100 checks, further calls read the rest. A PR from a fork counts only when it is
yours.
PRs are filtered by baseline recorded head_sha (<state>/seen.json), exclude rules, require_ci_green,
path_globs (fetching paginated PR files only when a PR has more than 100 changed files), and whether
an immutable artifact already exists for the PR's current head_sha. turns.py then decides which of them may be
verified now: a stack goes from the bottom up. A PR whose own diff is the verified one gets its artifact here,
without a worker (carry_over.py). The others go to pending.json when a worker slot is free and the memory of this machine
has room for one more worker (machine_gate.py, which writes in a folder of its own under /tmp).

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

With publish_commit_status, the run ends with the commit statuses of the PRs' heads (pr_statuses.py), also when no worker
can start. --dry-run prints them on stderr.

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
import datetime
import json
import os
import sys
import time

import artifact_fields
import artifact_store
import carry_over
import cli_args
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


def prune_seen(seen_prs, prs, *, complete):
    """Drops PRs whose head_sha moved, and (when all open PRs were returned) closed PRs."""
    by_key = {pr.key: pr.head_sha for pr in prs}
    return {
        key: sha
        for key, sha in seen_prs.items()
        if (key in by_key and by_key[key] == sha) or (not complete and key not in by_key)
    }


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


def track_heads(prev_heads, prs, now):
    heads = {}
    for pr in prs:
        prev = prev_heads.get(pr.key) or {}
        heads[pr.key] = prev if prev.get("head_sha") == pr.head_sha else {
            "head_sha": pr.head_sha, "seen_at": now.isoformat(), "moves": None, "needs_worker": None}
    return heads


def track_unreadable(state, crazy, path, now, *, dry_run):
    """(crazy, what the owner has to hear or None). An Unreadable gets the time since which it has been so without a
    break, from outlook_unreadable.json."""
    with state_writer.locked(state, dry_run=dry_run) as writer:
        if not isinstance(crazy, turns.Unreadable):
            writer.write_outlook_unreadable(None)
            return crazy, None
        print(f"warning: crazy-diamond's {path} cannot be read: {crazy.why}", file=sys.stderr)
        known = state_files.read_json(state.outlook_unreadable) or {"since": now.isoformat(), "reported": False}
        crazy = dataclasses.replace(crazy, since=datetime.datetime.fromisoformat(known["since"]))
        told = {"since": known["since"], "why": crazy.why, "path": path}
        writer.write_outlook_unreadable({**told, "reported": known["reported"]})
    return crazy, told if crazy.is_long(now) and not known["reported"] else None


def take_turns(cfg, prs, seen_prs, workers, heads, crazy, now, *, carry):
    """The Turns of this run, after every PR that may be verified now and can do without a worker got its artifact. With
    carry False nothing is compared or saved. heads gets why each PR that was compared needs a worker."""
    by_key = {pr.key: pr for pr in prs}
    standings = {
        key: turns.standing(cfg, pr, seen_sha=seen_prs.get(key), record=workers.get(key),
                            seen_at=datetime.datetime.fromisoformat(heads[key]["seen_at"]), now=now)
        for key, pr in by_key.items()}
    decided, findings_saved = {}, {}
    if isinstance(crazy, turns.CrazyDiamond):
        decided = crazy.decided
        findings_saved = {key: turns.findings_saved_at(cfg.artifacts_dir, pr) for key, pr in by_key.items()}
    board = turns.Turns(prs=by_key, standings=standings, records=workers, heads=heads, crazy=crazy,
                        findings_saved=findings_saved, now=now)
    board.note_moves()
    compared, stop_at = 0, time.monotonic() + CARRY_OVER_SECONDS
    while carry:
        key = next((k for k in board.ready() if heads[k]["needs_worker"] is None), None)
        if key is None or (compared and time.monotonic() > stop_at):
            break
        compared += 1
        try:
            why = carry_over.carry_over(cfg, by_key[key], None if isinstance(crazy, turns.Unreadable)
                                        else decided.get(key) or {}, stop_at)
        except carry_over.MaybeDecided as e:
            heads[key]["maybe_decided"] = e.findings
            continue
        if why and compared > 1 and time.monotonic() > stop_at:
            break  # it got no fair share of the time, and is the first in the next run
        heads[key]["needs_worker"] = why
        print(f"{key}: {'carried over to the new head' if why is None else f'needs a worker: {why}'}", file=sys.stderr)
        if why is None:
            board.standings[key] = turns.VERIFIED
            board.note_moves()
    return board


def check_missing_skills(cfg, state, worker_launch, skills_home, dry_run=False):
    """Returns None to proceed, 0 if pending.json was written with missing_skills, or 1 if already reported."""
    agent = (worker_launch.get("worker_model") or {}).get("agent")
    if not agent:
        return None
    effective_home = installed_skills.resolve_skills_home(skills_home)
    missing, searched = installed_skills.find_missing_skills(agent, cfg.pstack_skills(), effective_home)
    if not missing:
        with state_writer.locked(state, dry_run=dry_run) as writer:
            writer.write_missing_skills(None)
        return None
    sorted_missing = sorted(missing)
    payload = {
        "generated_at": state_files.now_iso(),
        "prs": [],
        "checks": dict(cfg.checks),
        "skills": list(cfg.enabled_skills()),
        "artifacts_dir": cfg.artifacts_dir,
        "max_parallel_workers": cfg.max_parallel_workers,
        "missing_skills": {
            "agent": agent,
            "skills": missing,
            "searched": searched,
        },
        **worker_launch,
    }
    with state_writer.locked(state, dry_run=dry_run) as writer:
        prev = state_files.read_json(state.missing_skills) or {}
        same = prev.get("agent") == agent and sorted(prev.get("skills") or []) == sorted_missing
        if same and prev.get("reported"):
            writer.write_pending(None)
            print(f"missing skills already reported for {agent}: {', '.join(missing)}")
            return 1
        writer.write_missing_skills({
            "agent": agent,
            "skills": sorted_missing,
            "searched": searched,
            "since": prev["since"] if same and prev.get("since") else state_files.now_iso(),
            "reported": False,
        })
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
    board: turns.Turns
    complete: bool  # the board has every open PR
    unreadable: dict | None  # what track_unreadable has for the owner


@github_stops()
def judge(cfg, state, seen_prs, *, dry_run):
    """The Judged of now. A PR that can do without a worker got its artifact, and workers.json and outlook_unreadable.json
    are up to date. With dry_run nothing is saved or compared."""
    now = state_files.utcnow()
    running = [r for r in (state_files.read_json(state.workers) or {}).values() if r["state"] == state_files.RUNNING]
    answers = worker_runs.ask_orca(running, now)
    prs, complete = read_prs(cfg)
    with state_writer.locked(state, dry_run=dry_run) as writer:
        workers = check_workers(cfg, state_files.read_json(state.workers) or {}, answers, now)
        by_key = {pr.key: pr for pr in prs}
        workers = {key: r for key, r in workers.items() if r["state"] == state_files.RUNNING or (
            by_key[key].head_sha == r["head_sha"] if key in by_key else not complete)}
        writer.write_workers(workers)
    heads = track_heads((state_files.read_json(state.heads) or {}).get("prs") or {}, prs, now)
    path = cfg.crazy_diamond_outlook
    crazy, unreadable = track_unreadable(state, turns.read_crazy_diamond(path, now), path, now, dry_run=dry_run)
    board = take_turns(cfg, prs, seen_prs, workers, heads, crazy, now, carry=not dry_run)
    return Judged(board, complete, unreadable)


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
    board: turns.Turns | None = None  # None: the run did not judge the PRs
    cannot_start: bool = False  # a skill is missing, so no worker can start
    busy: bool = False


def run(cfg, state, home, agent=None, skills_home=None, dry_run=False):
    """Returns the Outcome, or raises Stop."""
    if busy(state):
        print("busy: a run is about to start workers")
        return Outcome(1, busy=True)
    public = report_to.public_problem(cfg.report_to, cfg.repositories)
    if public:
        raise Stop("config", public, cannot_start=True)
    worker_launch = resolve_launch(cfg, home, agent, check_quota=False)
    skill_rc = check_missing_skills(cfg, state, worker_launch, skills_home, dry_run=dry_run)
    if skill_rc is not None:
        return Outcome(skill_rc, cannot_start=True)

    seen = read_seen(state)
    if seen is None:
        record_baseline(cfg, state, dry_run=dry_run)
        return Outcome(1)
    baseline_at, seen_prs = seen

    judged = judge(cfg, state, seen_prs, dry_run=dry_run)
    board, unreadable = judged.board, judged.unreadable
    ready = [board.prs[key] for key in board.ready() if dry_run or board.heads[key]["needs_worker"]]
    pruned_seen = prune_seen(seen_prs, board.prs.values(), complete=judged.complete)
    running = sum(r["state"] == state_files.RUNNING for r in board.records.values())
    free_slots = max(0, cfg.max_parallel_workers - running)
    memory_waits = None
    if ready and free_slots:
        gate = machine_gate.ask_for_worker(machine_gate.LOOK if dry_run else machine_gate.RESERVE, cfg.state_dir,
                                           idle=not running)
        memory_waits = None if gate.start else str(gate)
    starting = ready if free_slots and not memory_waits else []
    idle = not starting and not unreadable
    said = board.waiting(free_slots, memory_waits)
    with state_writer.locked(state, dry_run=dry_run) as writer:
        writer.write_heads({"checked_at": board.now.isoformat(), "prs": {
            key: dict(head, waiting=said[key]) for key, head in board.heads.items()}})
        if pruned_seen != seen_prs:
            writer.write_seen({"baseline_at": baseline_at, "prs": pruned_seen})
        if idle:
            writer.write_pending(None)
    if idle:
        print(f"nothing to do: {len(ready)} PRs may be verified, {free_slots} worker slots are free"
              + (f", but {memory_waits}" if memory_waits else ""))
        return Outcome(1, board)

    prs_payload = []
    for pr in starting:
        review_mode, previous_sha = artifact_store.resolve_review_mode(
            cfg.artifacts_dir, pr.repo, pr.number, pr.head_sha
        )
        prs_payload.append(dict(pr.to_dict(review_mode=review_mode, previous_sha=previous_sha),
                                needs_worker=board.heads[pr.key]["needs_worker"]))

    worker_launch = resolve_launch(cfg, home, agent, check_quota=True)
    payload = {
        "generated_at": state_files.now_iso(),
        "prs": prs_payload,
        "checks": dict(cfg.checks),
        "skills": list(cfg.enabled_skills()),
        "artifacts_dir": cfg.artifacts_dir,
        "max_parallel_workers": cfg.max_parallel_workers,
        **({"outlook_unreadable": unreadable} if unreadable else {}),
        **worker_launch,
    }
    with state_writer.locked(state, dry_run=dry_run) as writer:
        writer.write_pending(payload)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return Outcome(0, board)


def record_stop(state, stop):
    with state_writer.locked(state) as writer:
        previous = state_files.read_json(state.stop) or {}
        same = previous.get("code") == stop.code and previous.get("message") == stop.message
        writer.write_stop({
            "code": stop.code,
            "kind": stop.kind,
            "message": stop.message,
            "since": previous["since"] if same else state_files.now_iso(),
            "reported": bool(previous.get("reported")) if same else False,
        })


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
        board = judge(cfg, state, seen[1], dry_run=True).board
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
    try:
        return run_and_record(home, started, agent=agent, skills_home=skills_home, dry_run=dry_run)
    except state_writer.LockBusy as e:
        print(f"busy: {e}")
        return 1


def run_and_record(home, started, *, agent, skills_home, dry_run):
    """The exit code of the run. A Stop is in stop.json, which goes away with the next run that has none. The commit
    statuses come last, so that nothing waits for them."""
    state = state_files.State.from_dir(os.path.join(home, moody_blues.DEFAULT_STATE_DIR))
    try:
        try:
            cfg = moody_blues.load_config(home)
        except moody_blues.ConfigError as e:
            raise Stop("config", str(e)) from None
        state = state_files.State.from_dir(cfg.state_dir)
        if not dry_run:
            start_sender(cfg, state, home)
        outcome = run(cfg, state, home, agent=agent, skills_home=skills_home, dry_run=dry_run)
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
