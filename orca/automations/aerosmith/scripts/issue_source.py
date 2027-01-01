"""Reads the open issues of the configured repository from GitHub into the ledger it is given. Writes no file.

Each run judges every open issue of the authors in `issues.authors` (issue_trust.py), and reads in full only those that
changed since the last read (issue_reads.py). One to take joins the ledger as a ticket with one task. For one already
there, the ticket's `active` says whether it is still one to work on: routing leaves a ticket that is not active alone,
and precheck.py takes its bundle out of the queue. Nothing that other authors wrote gets into the ledger. Python standard
library only.
"""
from __future__ import annotations

import concurrent.futures
import dataclasses
import glob
import os

import aerosmith
import github
import issue_reads
import issue_trust
import issues
import own_work
import work_ledger
from stops import Stop
from yaml_subset import YamlError, parse_yaml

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


class Judge:
    """Reads issues of the repository, and judges them by the config and the bot's own work in the ledger."""

    def __init__(self, cfg, ledger):
        self.reader, self.ledger, self.repository = issues.Repository(cfg.repository), ledger, cfg.repository
        self.viewer = github.gh_user()
        self.names = issue_trust.trusted(cfg.issue_authors, self.viewer)
        self.assignee = issue_trust.account(cfg.issue_assignee, self.viewer)

    def basis(self, tid):
        """All that a verdict rests on besides GitHub."""
        own = [(b["pr"] or {}).get("url") or b.get("branch") for b in self.ledger["bundles"].values() if b["goal"] == tid]
        return {"viewer": self.viewer, "authors": sorted(self.names), "assignee": self.assignee,
                "own": sorted(filter(None, own))}

    def judged(self, tid):
        """(the issues.Judged, the numbers of the bot's own PRs for it), all read now."""
        own = issues.own_pulls(self.reader, self.ledger, tid, self.viewer)
        return issues.judged(self.reader, _number(tid), self.names, self.assignee, own), own


def _number(tid):
    return int(tid.rsplit("#", 1)[1])


def _at_once(read, tids):
    with concurrent.futures.ThreadPoolExecutor(READERS) as pool:
        return dict(zip(tids, pool.map(read, tids)))


def verdicts_now(cfg, ledger, numbers):
    """{number: issue_trust.Verdict} of these issues, read now."""
    if not numbers:
        return {}
    judge = Judge(cfg, ledger)
    found = _at_once(judge.judged, [work_ledger.issue_id(cfg.repository, number) for number in numbers])
    return {_number(tid): judged.verdict for tid, (judged, _) in found.items()}


def take_in(cfg, ledger, now, anew=False):
    """Takes the open issues into the ledger. An issue that did not change since the last read is not read again, unless
    anew. Returns (the `changed` entries of the issues with a worker at work that are no longer ones to work on, the ids
    of the open issues, whoever wrote them)."""
    try:
        return _take_in(cfg, ledger, now, anew)
    except github.GhError as e:
        raise Stop("github", str(e)) from None


def _take_in(cfg, ledger, now, anew):
    judge = Judge(cfg, ledger)
    found = {work_ledger.issue_id(cfg.repository, i["number"]): i for i in judge.reader.open_issues()}
    listed = {tid: i["updatedAt"] for tid, i in found.items() if issue_trust.is_listed(i["author"], judge.names)}
    was_active = {tid for tid, ticket in ledger["tickets"].items() if ticket["active"]}
    # Nothing goes on with one that is put aside until the owner says so, so it need not be read. One that stopped without a
    # question to the owner is read all the same, because jobs.py says which of them are still to be worked on.
    to_judge = [tid for tid in listed
                if not work_ledger.is_put_aside(ledger, tid) or work_ledger.stopped_untold(ledger["tasks"][tid])]
    reads = _reads(judge, {tid: listed[tid] for tid in to_judge}, now, anew)
    for tid, read in sorted(reads.items(), key=lambda kv: _number(kv[0])):
        _record(cfg, ledger, tid, read, now)
    ledger["issue_reads"] = {tid: dataclasses.asdict(read) for tid, read in reads.items()}
    for tid, ticket in ledger["tickets"].items():
        if tid not in listed:
            ticket["active"] = False
    return _changed(cfg, ledger, was_active, {tid: read.verdict for tid, read in reads.items()}), frozenset(found)


def _reads(judge, updated_at, now, anew):
    """{id: issue_reads.Read} of the issues in updated_at, {id: updatedAt}: the saved one where it still holds."""
    pulls = [(p, issue_trust.worked_on(p)) for p in judge.reader.open_pulls()
             if issue_trust.can_hold_up(p, judge.repository, judge.names)]
    open_at = {p["url"]: p["updatedAt"] for p, _ in pulls}

    def working_on(tid, own):
        return {p["url"]: p["updatedAt"] for p, keys in pulls if tid in keys and github.pr_number(p["url"]) not in own}

    def read_now(tid):
        judged, own = judge.judged(tid)
        return issue_reads.Read(
            title=judged.issue["title"], reopened_at=issues.reopened_at(judged.issue), verdict=judged.verdict,
            basis=judge.basis(tid), own=sorted(own), updated_at=judged.issue["updatedAt"],
            pulls={**working_on(tid, own), **judged.linked}, read_at=now)

    kept = {}
    for tid in () if anew else updated_at:
        read = issue_reads.saved(judge.ledger, tid)
        if read and not read.is_due(now) and (read.updated_at, read.basis) == (updated_at[tid], judge.basis(tid)):
            kept[tid] = read
    others = github.pulls_at({url for read in kept.values() for url in read.pulls if url not in open_at}, "updatedAt")
    pull_at = {**{url: pull["updatedAt"] for url, pull in others.items()}, **open_at}
    kept = {tid: read for tid, read in kept.items()
            if read.pulls == {**working_on(tid, read.own), **{url: pull_at.get(url) for url in read.pulls}}}
    return {**kept, **_at_once(read_now, [tid for tid in updated_at if tid not in kept])}


def _record(cfg, ledger, tid, read, now):
    take = read.verdict.action == issue_trust.TAKE
    if tid not in ledger["tickets"]:
        if not take:
            return
        url = f"https://github.com/{cfg.repository}/issues/{_number(tid)}"
        work_ledger.add_issue(ledger, tid, url, read.title, now)
    ledger["tickets"][tid].update(active=take, title=read.title)
    ledger["tasks"][tid].update(title=read.title, reopened_at=read.reopened_at)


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
