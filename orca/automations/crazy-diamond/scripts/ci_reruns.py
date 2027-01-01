"""Starts a failed run of GitHub Actions again, once and without asking, when no change of the PR can have failed it.

That is so when every failed job of the run either got no machine or failed only in steps that `ci_reruns` in the config
names as setup. The jobs it names as summaries do not count. Only the conclusions of the steps decide, never a log. Any other
failure, or one that cannot be read, goes to a worker as without this file.

GitHub ends a job that got no machine as cancelled, and its run as failed. When no other job of the run failed, no check of
the PR did, so no worker hears of that run. It is started again by the same rules, or left as it is.

reruns.json has an entry for each attempt that had ended when it was read:
{"<OWNER/REPO>/<run>/<attempt>": {"at", "setup": [names of the setup steps that failed], "rerun"}}. It is saved before GitHub
is asked. So after a crash in between, nothing is started a second time: the failure goes to a worker once RERUN_WAIT is over.
Python standard library only.
"""
from __future__ import annotations

import dataclasses
import datetime
import fnmatch
import re
import sys

import crazy_diamond
import github
import model
import pr_events
import state_files
import state_writer
from pr_checks import GOOD_CONCLUSIONS, unsuccessful

RERUN_WAIT = datetime.timedelta(minutes=10)  # until a run that was started again shows up as running
WINDOW = datetime.timedelta(days=7)
MAX_SETUP_FAILURES = 3  # of one step in WINDOW: this one is not started again, because the step itself may be broken
CALL_SECONDS = 10  # Orca kills a precheck that takes 60
RERUN, WAIT, HAND_OVER = "rerun", "wait", "hand_over"


@dataclasses.dataclass(frozen=True)
class Attempt:
    """The newest attempt of a run."""
    number: int
    ended: bool
    setup: tuple    # the names of the setup steps that failed
    external: bool  # something failed, and nothing that the PR can have changed


def read_attempt(repo, run, rules):
    [page] = github.rest(f"repos/{repo}/actions/runs/{run}/jobs?per_page=100", timeout=CALL_SECONDS)
    return attempt_of(page["jobs"], page["total_count"], rules)


def attempt_of(jobs, total, rules):
    def is_good(x):
        return (x["conclusion"] or "").upper() in GOOD_CONCLUSIONS

    def named(name, globs):
        return any(fnmatch.fnmatchcase(name, glob) for glob in globs)

    setup, external = set(), []
    for job in jobs:
        if is_good(job) or named(job["name"], rules.summary_jobs):
            continue
        steps = job.get("steps") or []
        failed = {step["name"] for step in steps if not is_good(step)}
        in_setup = {name for name in failed if named(name, rules.setup_steps)}
        setup |= in_setup
        no_machine = not steps and not job.get("runner_id")
        external.append(no_machine or (bool(failed) and failed == in_setup))
    return Attempt(number=max((job["run_attempt"] for job in jobs), default=1),
                   ended=all(job["status"] == "completed" for job in jobs), setup=tuple(sorted(setup)),
                   external=bool(external) and all(external) and len(jobs) == total)


def decide(saved, repo, run, attempt, now):
    """(RERUN, WAIT, or HAND_OVER, the new entry of the attempt or None)"""
    def at(entry):
        return state_files.parse_iso(entry["at"])

    first = saved.get(f"{repo}/{run}/1") or {}
    if first.get("rerun") and now < at(first) + RERUN_WAIT and (attempt.number == 1 or not attempt.ended):
        return WAIT, None
    if not attempt.ended or f"{repo}/{run}/{attempt.number}" in saved:
        return HAND_OVER, None
    before = [name for key, entry in saved.items() if key.startswith(f"{repo}/") and now < at(entry) + WINDOW
              for name in entry["setup"]]
    rerun = (attempt.external and attempt.number == 1
             and all(before.count(name) + 1 < MAX_SETUP_FAILURES for name in attempt.setup))
    return (RERUN if rerun else HAND_OVER), {"at": now.isoformat(), "setup": list(attempt.setup), "rerun": rerun}


def run_ids(pr, urls):
    """The ids of the GitHub Actions runs of the PR's repository that these URLs of checks lead to."""
    found = (re.match(rf"https://[^/]+/{re.escape(pr.repo)}/actions/runs/(\d+)(?:/|$)", url) for url in urls)
    return {m[1] for m in found if m}


def failed_runs(pr, seen_pr):
    """The runs with a failed check that no event had yet."""
    reported = pr_events.reported_failures(seen_pr, pr)
    return run_ids(pr, [check.url for check in pr.failing if check.name not in reported])


def only_cancelled_runs(pr):
    """The runs that failed although none of their checks did, because a job was cancelled. A run that somebody or a new
    push cancelled did not fail: GitHub calls the run itself cancelled."""
    cancelled = [c.get("detailsUrl") or "" for c in unsuccessful(pr.checks)
                 if c.get("conclusion") == "CANCELLED" and (c.get("checkSuite") or {}).get("conclusion") == "FAILURE"]
    return run_ids(pr, cancelled) - run_ids(pr, [check.url for check in pr.failing])


def is_settled(saved, repo, run, now):
    """Whether the run will not be started again, whatever its jobs say now. No event tells that an only cancelled run was
    looked at, so without this each precheck would read it once more."""
    return any(key.startswith(f"{repo}/{run}/")
               and (not entry["rerun"] or now >= state_files.parse_iso(entry["at"]) + RERUN_WAIT)
               for key, entry in saved.items())


def rerun(cfg, state, prs, seen_prs, now, *, dry_run=False):
    """Starts the runs of these PRs again that decide() says. Returns the keys of the PRs whose CI failures wait for such a
    run. With dry_run it only returns the keys."""
    waiting, before = set(), state_files.read_json(state.reruns, {})
    for pr in prs:
        rules = cfg.ci_reruns.get(pr.repo)
        if rules is None or cfg.actions["ci_failed"] == crazy_diamond.IGNORE or model.is_excluded(cfg, pr):
            continue
        cancelled = {run for run in only_cancelled_runs(pr) if not is_settled(before, pr.repo, run, now)}
        for run in sorted(failed_runs(pr, seen_prs.get(pr.key) or {}) | cancelled):
            try:
                attempt = read_attempt(pr.repo, run, rules)
            except github.GhError as e:
                print(f"warning: {pr.key}: the jobs of run {run} cannot be read: {e.message}", file=sys.stderr)
                continue
            with state_writer.locked(state, dry_run=dry_run) as writer:
                saved = state_files.read_json(state.reruns, {})
                what, entry = decide(saved, pr.repo, run, attempt, now)
                if entry and not dry_run:
                    writer.write_reruns({f"{pr.repo}/{run}/{attempt.number}": entry,
                                         **{key: e for key, e in saved.items()
                                            if now < state_files.parse_iso(e["at"]) + WINDOW}})
            if what != HAND_OVER:
                waiting.add(pr.key)
            if what == RERUN and not dry_run:
                start_again(pr, run, attempt)
    return waiting


def start_again(pr, run, attempt):
    try:
        github.rest("--method", "POST", f"repos/{pr.repo}/actions/runs/{run}/rerun-failed-jobs", timeout=CALL_SECONDS)
    except github.GhError as e:  # it may have started all the same
        print(f"warning: {pr.key}: run {run} could not be started again: {e.message}", file=sys.stderr)
        return
    print(f"rerun: {pr.key}: run {run}: {', '.join(attempt.setup) or 'no machine for a job'}")
