#!/usr/bin/env python3
"""Opens the issues that workers recorded for the suggestions left on merged PRs. No AI.

    suggestion_issues.py [--home DIR]

What has to become an issue is in verifier-triage.jsonl: a finding whose newest record says "issue", with the title and the
body. issues.json says what became of it, {"<OWNER/REPO>#<number>/<fingerprint>": {"tried_at", "issue": its URL or null,
"error"}}. state.py record-merged opens the issues of its round at once, and the precheck starts this script, without waiting
for it, while one is not open yet.

A finding gets one issue, also when this process dies at any point. One process at a time looks for the issue of a finding
among those on GitHub, by the mark in its first line, and opens one only when there is none. "tried_at" is saved before that
write, and for 10 minutes after it only the look is repeated, because the write may still arrive.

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

WAIT = datetime.timedelta(minutes=10)  # for a write with no known end
LOOK_SECONDS = 120
READ_TIMEOUT = 30


def saved_issues(state):
    return state_files.read_json(state.issues, {})


def key_of(entry):
    """The key of the finding of a triage record in issues.json."""
    return issue_text.subject(entry["repo"], entry["pr_number"], entry["fingerprint"])


def undelivered(cfg, state):
    """{pr key: [record of a finding that has to become an issue and has none yet]}, in the configured repositories."""
    issues, left = saved_issues(state), {}
    for entry in {key_of(e): e for e in verifier_triage.read_log(state.verifier_triage)}.values():
        if (entry["disposition"] == verifier_triage.ISSUE and entry["repo"] in cfg.repositories
                and not issues.get(key_of(entry), {}).get("issue")):
            left.setdefault(f"{entry['repo']}#{entry['pr_number']}", []).append(entry)
    return left


def start_if_due(cfg, state, home):
    """Starts this script when an issue is not open yet, and warns about each that failed before."""
    left = undelivered(cfg, state)
    issues = saved_issues(state)
    for key in (key_of(entry) for entries in left.values() for entry in entries):
        if issues.get(key, {}).get("error"):
            print(f"warning: the issue for the suggestion {key} could not be opened and is tried again: "
                  f"{issues[key]['error']}", file=sys.stderr)
    if left:
        report_sender.start(__file__, home)


def report_url_of(cfg, state, repo, number, sha):
    """The page in Notion of the report on that commit, or None while there is none."""
    if cfg.report_to.to != NOTION:
        return None
    return report_queue.link_of(state_files.read_json(state.reports, {}), report_queue.key_of(repo, number, sha))


def _recent(at):
    return at is not None and state_files.utcnow() < state_files.parse_iso(at) + WAIT


def _look(repo, number, fingerprints):
    """{fingerprint: the URL of its issue} from GitHub, without the findings that have none. Issues come newest first, and
    none from before the merge is one of them."""
    owner, name = map(json.dumps, repo.split("/", 1))
    marks = {fp: issue_text.mark(repo, number, fp) for fp in fingerprints}
    urls, after, stop_at = {}, "", time.monotonic() + LOOK_SECONDS
    while True:
        data = github.graphql(
            f"query {{\n  merged: repository(owner: {owner}, name: {name}) {{ pullRequest(number: {number}) {{ mergedAt }}\n"
            f"    issues(first: 100, orderBy: {{field: CREATED_AT, direction: DESC}}{after}) {{ "
            "pageInfo { hasNextPage endCursor } nodes { url body createdAt viewerDidAuthor } } }\n}", timeout=READ_TIMEOUT)
        merged_at, issues = data["merged"]["pullRequest"]["mergedAt"], data["merged"]["issues"]
        if merged_at is None:
            raise github.GhError("api", f"{repo}#{number} is not merged")
        since_merge = [i for i in model.nodes(issues) if i["createdAt"] >= merged_at]
        for issue in since_merge:
            urls.update({fp: issue["url"] for fp, line in marks.items()
                         if issue["viewerDidAuthor"] and (issue["body"] or "").startswith(line)})
        if len(urls) == len(marks) or len(since_merge) < len(issues["nodes"]) or not issues["pageInfo"]["hasNextPage"]:
            return urls
        if time.monotonic() > stop_at:
            raise github.GhError("api", f"the issues since the merge were not read in {LOOK_SECONDS} seconds")
        after = f", after: {json.dumps(issues['pageInfo']['endCursor'])}"


def _save(state, key, **fields):
    with state_writer.locked(state) as writer:
        issues = saved_issues(state)
        new = {"tried_at": None, "issue": None, "error": None}
        writer.write_issues({**issues, key: {**new, **issues.get(key, {}), **fields}})


def _open(cfg, state, entry):
    """Opens the issue of a finding that has none on GitHub, unless one may be on its way there."""
    key, repo, number = key_of(entry), entry["repo"], entry["pr_number"]
    if _recent(saved_issues(state).get(key, {}).get("tried_at")):
        return
    _save(state, key, tried_at=state_files.now_iso())
    report_url = report_url_of(cfg, state, repo, number, entry["target_sha"])
    title = entry["issue"]["title"]
    body = issue_text.post_body(repo, number, entry["fingerprint"], entry["issue"]["body"], report_url)
    problems = issue_text.forbidden(f"{title}\n{body}", report_url)
    if problems:
        raise ValueError(f"it was not opened, because of what is in it (line 1 is the title): {'; '.join(problems)}")
    _save(state, key, issue=reply_github.open_issue(repo, title, body), error=None)


def deliver(cfg, state, only=None):
    """Finds or opens the issue of each finding of undelivered, or with only those of that PR, and saves what became of it.
    Raises LockBusy when another process opens issues."""
    with state_writer.opening_issues(state):
        for pr_key, entries in undelivered(cfg, state).items():
            if only not in (None, pr_key):
                continue
            try:
                urls = _look(entries[0]["repo"], entries[0]["pr_number"], [e["fingerprint"] for e in entries])
            except Exception as e:  # nobody reads the output of this process
                for entry in entries:
                    _save(state, key_of(entry), error=_said(e))
                continue
            for entry in entries:
                try:
                    if entry["fingerprint"] in urls:
                        _save(state, key_of(entry), issue=urls[entry["fingerprint"]], error=None)
                    else:
                        _open(cfg, state, entry)
                except state_writer.LockBusy:
                    raise
                except Exception as e:
                    _save(state, key_of(entry), error=_said(e))


def _said(error):
    return f"{type(error).__name__}: {error}"


def main(argv):
    home, rest = cli_args.home_arg(argv)
    if rest:
        return cli_args.usage_exit("usage: suggestion_issues.py [--home DIR]")
    try:
        cfg = crazy_diamond.load_config(home)
    except crazy_diamond.ConfigError as e:
        print(e, file=sys.stderr)
        return 10
    try:
        deliver(cfg, state_files.State(cfg.state_dir))
    except state_writer.LockBusy as e:
        print(f"busy: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
