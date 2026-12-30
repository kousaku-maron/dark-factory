"""Reads the open issues of the configured repository from GitHub into the ledger it is given. Writes no file.

Each run judges every open issue of the authors in `issues.authors` again (issue_trust.py). One to take joins the ledger
as a ticket with one task. For one already there, the ticket's `active` says whether it is still one to work on: routing
leaves a ticket that is not active alone, and precheck.py takes its bundle out of the queue. The text of an issue that is
not to be trusted never gets into the ledger. Python standard library only.
"""
from __future__ import annotations

import concurrent.futures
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

READERS = 8  # issues read at once, so that a long list fits in the time that Orca gives a precheck
NOT_TRUSTED = ("somebody who is not in issues.authors changed its text, or not every change of it could be read. It "
               "stays so for good: to have it fixed, open a new issue with the text")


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
    reader = issues.Repository(cfg.repository)
    listed = {work_ledger.issue_id(cfg.repository, i["number"]): i["number"]
              for i in reader.open_issues() if issue_trust.is_listed(i["author"], names)}
    was_active = {tid for tid, ticket in ledger["tickets"].items() if ticket["active"]}
    to_judge = [tid for tid in listed if not _is_put_aside(ledger, tid)]

    def judge(tid):
        return issues.judged(reader, listed[tid], names, issues.own_pulls(reader, ledger, tid, viewer))

    with concurrent.futures.ThreadPoolExecutor(READERS) as pool:
        found = dict(zip(to_judge, pool.map(judge, to_judge)))
    for tid, (issue, verdict) in sorted(found.items(), key=lambda kv: listed[kv[0]]):
        _record(cfg, ledger, tid, issue, verdict, names, now)
    for tid, ticket in ledger["tickets"].items():
        if tid not in listed:
            ticket["active"] = False
    return _changed(cfg, ledger, was_active, {tid: verdict for tid, (_, verdict) in found.items()})


def _is_put_aside(ledger, tid):
    """Whether nothing goes on with the issue until the owner says so, so that it need not be read each time."""
    return ledger["tasks"].get(tid, {}).get("state") in (work_ledger.SKIPPED, work_ledger.STOPPED)


def _record(cfg, ledger, tid, issue, verdict, names, now):
    problem = issue_trust.issue_problem(issue, names)
    only_the_text = problem is not None and verdict.reasons == (problem,)
    title = f"#{issue['number']}" if problem else issue["title"]
    if tid not in ledger["tickets"]:
        if verdict.action != issue_trust.TAKE and not only_the_text:
            return
        by_bot = issue["author"]["__typename"] == "Bot"
        url = f"https://github.com/{cfg.repository}/issues/{issue['number']}"
        work_ledger.add_issue(ledger, tid, url, title, by_bot, now)
    ticket, task = ledger["tickets"][tid], ledger["tasks"][tid]
    ticket["active"] = verdict.action == issue_trust.TAKE
    if not problem:
        ticket["title"] = task["title"] = title
    if only_the_text and task["state"] in (work_ledger.UNLABELED, work_ledger.OPEN):
        work_ledger.stop_and_ask(task, NOT_TRUSTED)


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
