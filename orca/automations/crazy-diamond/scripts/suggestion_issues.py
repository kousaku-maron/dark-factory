#!/usr/bin/env python3
"""Opens one issue for the suggestions that are left on a merged PR, with only_suggestions: issue. No AI.

    suggestion_issues.py [--home DIR]

The precheck notes each PR it sees merged in suggestion-issues.json, {pr key: {"merged_seen_at", "tried_at", "issue",
"error"}}, and starts this script while one has no "issue" yet. It never waits for it.

A PR gets one issue, also when this script dies at any point. One process at a time looks for the issue of a PR among those
on GitHub, by the mark in its first line, and opens one only when there is none. "tried_at" is saved before that write, and
for 10 minutes after it only the look is repeated, because the write may still arrive.

Exit codes: 0 done; 1 busy, because another one runs or a command keeps state.lock; 2 usage; 10 config.
"""
import datetime
import json
import sys
import time

import cli_args
import crazy_diamond
import github
import issue_text
import model
import reply_github
import report_queue
import report_sender
import state_files
import state_writer
import verifier_triage
from report_to import NOTION
from repo_visibility import is_private, read_visibility
from verification_artifacts import (
    earlier_findings, list_pr_artifacts, parse_iso_timestamp, said_about, standing_findings,
)
from verifier_log import SUGGESTION

WAIT = datetime.timedelta(minutes=10)  # for a write with no known end, and for a report on its way to Notion
LOOK_SECONDS = 120
READ_TIMEOUT = 30


def wanted(cfg):
    return (cfg.only_suggestions == crazy_diamond.ISSUE and bool(cfg.verifier_artifacts_dir)
            and cfg.actions["verifier"] != crazy_diamond.IGNORE)


def note_merged(writer, state, keys):
    """Saves that these PRs were merged. One that is there already stays as it is."""
    new = {"merged_seen_at": state_files.now_iso(), "tried_at": None, "issue": None, "error": None}
    writer.write_suggestion_issues({**dict.fromkeys(keys, new), **_read(state)})


def start_if_due(cfg, state, home):
    """Starts this script when a merged PR has no issue yet, and warns about each that failed before."""
    if not wanted(cfg):
        return
    issues = _read(state)
    waiting = _waiting(issues)
    for key in waiting:
        if issues[key]["error"]:
            print(f"warning: the issue for the suggestions of {key} could not be opened and is tried again: "
                  f"{issues[key]['error']}", file=sys.stderr)
    if waiting:
        report_sender.start(__file__, home)


def left_over(artifacts, triage):
    """The EarlierFindings of the suggestions that are left at the commit of artifacts[0]. artifacts are those of one PR,
    newest first, and triage its records, oldest first."""
    standing = set(standing_findings(artifacts[0], artifacts[1:]))
    said, newest = said_about(artifacts), {e["fingerprint"]: e for e in triage}
    return [e for e in earlier_findings(artifacts) if e.fingerprint in standing and e.finding.get("severity") == SUGGESTION
            and not _settled(newest.get(e.fingerprint), said[e.fingerprint], artifacts)]


def _settled(record, said, artifacts):
    """Whether the newest record of a finding settles it. One that says it is fixed does not, once a verification with the
    fix saw it again: that of the commit of the fix or of a later one, or without the former, one made after the record."""
    if record is None:
        return False
    if record["disposition"] != verifier_triage.FIXED:
        return record["disposition"] in verifier_triage.SUPPRESSING_DISPOSITIONS
    fix = next((a for a in artifacts if a["target_sha"].lower().startswith(record["commit_sha"].lower())), None)
    since = parse_iso_timestamp(fix["created_at"] if fix else record["recorded_at"])
    return not any(parse_iso_timestamp(a["created_at"]) >= since and entry.get("status") != "not_checked"
                   for a, entry in said)


def _read(state):
    return state_files.read_json(state.suggestion_issues, {})


def _waiting(issues):
    return [key for key, entry in issues.items() if not entry["issue"]]


def _recent(at):
    return at is not None and state_files.utcnow() < state_files.parse_iso(at) + WAIT


def _look(repo, number):
    """(the merged PR as a node, the URL of its issue or None) from GitHub, or (None, None) when the PR is not merged.
    Issues come newest first, and none from before the merge is this one."""
    owner, name = map(json.dumps, repo.split("/", 1))
    after, stop_at = "", time.monotonic() + LOOK_SECONDS
    while True:
        data = github.graphql(
            f"query {{\n  merged: repository(owner: {owner}, name: {name}) {{ pullRequest(number: {number}) {{ number state "
            "mergedAt isDraft headRefName headRefOid repository { nameWithOwner } labels(first: 20) { nodes { name } } }\n"
            f"    issues(first: 100, orderBy: {{field: CREATED_AT, direction: DESC}}{after}) {{ "
            "pageInfo { hasNextPage endCursor } nodes { url body createdAt viewerDidAuthor } } }\n}", timeout=READ_TIMEOUT)
        pull, issues = data["merged"]["pullRequest"], data["merged"]["issues"]
        if pull["state"] != "MERGED":
            return None, None
        since_merge = [i for i in model.nodes(issues) if i["createdAt"] >= pull["mergedAt"]]
        for issue in since_merge:
            if issue["viewerDidAuthor"] and issue_text.is_marked(issue["body"], repo, number):
                return pull, issue["url"]
        if len(since_merge) < len(issues["nodes"]) or not issues["pageInfo"]["hasNextPage"]:
            return pull, None
        if time.monotonic() > stop_at:
            raise github.GhError("api", f"the issues since the merge were not read in {LOOK_SECONDS} seconds")
        after = f", after: {json.dumps(issues['pageInfo']['endCursor'])}"


def _verified(cfg, repo, number, head_sha):
    """The artifacts of the PR from the one of the merged commit on, newest first. Without one, all of them: a suggestion
    of the last verified commit is not known to be gone."""
    artifacts = list_pr_artifacts(cfg.verifier_artifacts_dir, repo, number)
    at = next((i for i, a in enumerate(artifacts) if a["target_sha"].lower() == head_sha.lower()), 0)
    return artifacts[at:]


def _save(state, key, entry):
    """Replaces the entry of one PR, and None deletes it."""
    with state_writer.locked(state) as writer:
        issues = {k: v for k, v in _read(state).items() if k != key}
        writer.write_suggestion_issues({**issues, key: entry} if entry else issues)


def _advance(cfg, state, key):
    """Opens or finds the issue of one merged PR and saves it, drops a PR that gets none, or leaves it to a later run."""
    repo, number = key.rsplit("#", 1)
    number, entry = int(number), _read(state)[key]
    if repo not in cfg.repositories:
        return _save(state, key, None)
    pull, url = _look(repo, number)
    if url:
        return _save(state, key, {**entry, "issue": url, "error": None})
    if pull is None or model.is_excluded(cfg, model.parse_pr(pull)):
        return _save(state, key, None)
    artifacts = _verified(cfg, repo, number, pull["headRefOid"])
    triage = [e for e in verifier_triage.read_log(state.verifier_triage) if (e["repo"], e["pr_number"]) == (repo, number)]
    found = left_over(artifacts, triage) if artifacts else []
    if not found:
        return _save(state, key, None)
    sha, report_url = artifacts[0]["target_sha"], None
    if cfg.report_to.to == NOTION:
        reports, report = state_files.read_json(state.reports, {}), report_queue.key_of(repo, number, sha)
        report_url = report_queue.link_of(reports, report)
        if not report_url and reports.get(report, {}).get("due") and _recent(entry["merged_seen_at"]):
            return None
    if _recent(entry["tried_at"]):
        return None
    entry = {**entry, "tried_at": state_files.now_iso()}
    _save(state, key, entry)
    private = is_private(read_visibility([repo]).get(repo))  # last, because it may change while the rest is read
    body = issue_text.body(repo, number, found, pull["headRefOid"], sha, report_url, private=private)
    url = reply_github.open_issue(repo, issue_text.title(number, len(found)), body)
    return _save(state, key, {**entry, "issue": url, "error": None})


def open_all(cfg, state):
    for key in _waiting(_read(state)):
        try:
            _advance(cfg, state, key)
        except Exception as e:  # nobody reads the output of this process
            _save(state, key, {**_read(state)[key], "error": f"{type(e).__name__}: {e}"})


def main(argv):
    home, rest = cli_args.home_arg(argv)
    if rest:
        return cli_args.usage_exit("usage: suggestion_issues.py [--home DIR]")
    try:
        cfg = crazy_diamond.load_config(home)
    except crazy_diamond.ConfigError as e:
        print(e, file=sys.stderr)
        return 10
    if not wanted(cfg):
        return 0
    state = state_files.State(cfg.state_dir)
    try:
        with state_writer.opening_issues(state):
            open_all(cfg, state)
    except state_writer.LockBusy as e:
        print(f"busy: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
