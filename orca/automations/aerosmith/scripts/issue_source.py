"""Reads the open issues of the configured repository from GitHub into the ledger it is given. Writes no file.

Each run judges every open issue of the authors in `issues.authors` again (issue_trust.py). One to take joins the ledger
as a ticket with one task. For one already there, the ticket's `active` says whether it is still one to work on: routing
leaves a ticket that is not active alone, and precheck.py takes its bundle out of the queue. Nothing that other
authors wrote gets into the ledger. Python standard library only.
"""
from __future__ import annotations

import concurrent.futures
import datetime
import glob
import os

import aerosmith
import github
import issue_trust
import issues
import own_work
import work_ledger
from stops import Stop
from yaml_subset import YamlError, parse_yaml

JUDGE_STOPPED_EVERY = datetime.timedelta(minutes=10)
READERS = 8  # issues read at once, so that a long list fits in the time that Orca gives a precheck


def check_sole_bot(home, cfg):
    """Raises Stop when another bot of this machine works on the same repository, because both would fix one issue."""
    root = os.environ.get("ORCA_BOTS_ROOT") or os.path.dirname(os.path.realpath(home))
    own = os.path.realpath(aerosmith.config_path(home))
    for path in sorted(glob.glob(os.path.join(glob.escape(root), "*", aerosmith.CONFIG_REL))):
        if os.path.realpath(path) == own:
            continue
        try:
            with open(path, encoding="utf-8") as f:
                other = parse_yaml(f.read())
        except (OSError, YamlError):
            continue  # its own precheck stops on that config
        if isinstance(other, dict) and str(other.get("repository")).lower() == cfg.repository.lower():
            raise Stop("config", f"another bot works on {cfg.repository} too ({path}); only one bot may take its "
                                 "issues")


def take_in(cfg, ledger, now):
    """Takes a fresh read of the open issues into the ledger; returns the `changed` entries of the issues with a worker
    at work that are no longer ones to work on."""
    try:
        return _take_in(cfg, ledger, now)
    except github.GhError as e:
        raise Stop("github", str(e)) from None


def _take_in(cfg, ledger, now):
    viewer = github.gh_user()
    names = issue_trust.trusted(cfg.issue_authors, viewer)
    assignee = issue_trust.account(cfg.issue_assignee, viewer)
    reader = issues.Repository(cfg.repository)
    listed = {work_ledger.issue_id(cfg.repository, i["number"]): i["number"]
              for i in reader.open_issues() if issue_trust.is_listed(i["author"], names)}
    was_active = {tid for tid, ticket in ledger["tickets"].items() if ticket["active"]}
    # Nothing goes on with one that is put aside until the owner says so, so it need not be read each time. One that stopped
    # without a question to the owner is read now and then, because jobs.py says which of them are still to be worked on.
    to_judge = [tid for tid in listed
                if not work_ledger.is_put_aside(ledger, tid) or _is_due(ledger["tasks"][tid], now)]

    def judge(tid):
        return issues.judged(reader, listed[tid], names, assignee, issues.own_pulls(reader, ledger, tid, viewer))

    with concurrent.futures.ThreadPoolExecutor(READERS) as pool:
        found = dict(zip(to_judge, pool.map(judge, to_judge)))
    for tid, (issue, verdict) in sorted(found.items(), key=lambda kv: listed[kv[0]]):
        _record(cfg, ledger, tid, issue, verdict, now)
        if work_ledger.is_put_aside(ledger, tid):
            ledger["tasks"][tid]["judged_at"] = now
    for tid, ticket in ledger["tickets"].items():
        if tid not in listed:
            ticket["active"] = False
    return _changed(cfg, ledger, was_active, {tid: verdict for tid, (_, verdict) in found.items()})


def _is_due(task, now):
    def time(text):
        return datetime.datetime.fromisoformat(text)

    return work_ledger.stopped_untold(task) and (
        "judged_at" not in task or time(now) - time(task["judged_at"]) >= JUDGE_STOPPED_EVERY)


def _record(cfg, ledger, tid, issue, verdict, now):
    take = verdict.action == issue_trust.TAKE
    if tid not in ledger["tickets"]:
        if not take:
            return
        by_bot = issue["author"]["__typename"] == "Bot"
        url = f"https://github.com/{cfg.repository}/issues/{issue['number']}"
        work_ledger.add_issue(ledger, tid, url, issue["title"], by_bot, now)
    ledger["tickets"][tid].update(active=take, title=issue["title"])
    ledger["tasks"][tid].update(title=issue["title"], reopened_at=issues.reopened_at(issue))


def _changed(cfg, ledger, was_active, verdicts):
    out = []
    for bid, b in work_ledger.bundles(ledger, (work_ledger.RUNNING,)):
        tid = b["goal"]
        ticket = ledger["tickets"][tid]
        if ticket["active"] or tid not in was_active:
            continue
        if tid in verdicts:
            reason = issues.reasons_text(verdicts[tid])
        elif (own_work.pr_from(cfg.repository, b["branch"]) or {}).get("state") == "merged":
            continue  # the worker's own PR closed the issue, and its report is still to come
        else:
            reason = "the issue is closed, or its author is no longer in issues.authors"
        out.append({"id": tid, "ticket": {"id": tid, "url": ticket["url"], "title": ticket["title"]}, "bundles": [bid],
                    "reason": reason})
    return out
