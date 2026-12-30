"""The links of the commit statuses of closed pull requests, for the bots that write a page about each verified commit.

    done = relink("my-automation", "verification", reports, open_prs, stop_at)     # then save report_queue.linked(…, done)

A PR that passes may be merged before the page of its report is there, and its status then opens the PR for good, because
an Automation writes the statuses of open PRs only. relink makes such a status open the page, and keeps its state and its
description. The precheck calls it, because nothing else writes the statuses of an Automation: no other process can turn
one to failure between the read and the write here.
Python standard library only.
"""
from __future__ import annotations

import json
import random
import sys
import time

import commit_status
import report_queue
from commit_status import CommitStatus, CommitStatusError


def relink(automation, name, reports, open_prs, stop_at):
    """{key: page} of the pages of report_queue.unlinked that need no link any more. The others are for a later run: those
    of open_prs, whose statuses commit_status.publish writes, of PRs that GitHub says are open, of a write that may work
    later, and of what stop_at, a time.monotonic(), leaves no time for. Each open PR has a repo, a number, and a head_sha."""
    known_open = {(pr.repo, which) for pr in open_prs for which in (pr.number, pr.head_sha.lower())}
    done = {}
    pages = list(report_queue.unlinked(reports).items())
    random.shuffle(pages)  # so that no run spends its time on the same open PRs as the last one
    for key, page in pages:
        repo, number, sha = report_queue.split_key(key)
        if known_open & {(repo, number), (repo, sha)}:
            continue
        if time.monotonic() >= stop_at:
            break
        try:
            if _relink_one(automation, name, repo, number, sha, report_queue.link_of(reports, key), stop_at):
                done[key] = page
        except CommitStatusError as e:
            after = "it keeps its link" if e.refused else "a later run tries again"
            print(f"warning: the commit status of the closed {repo}#{number} does not open its report, and {after}: {e}",
                  file=sys.stderr)
            if e.refused:
                done[key] = page
    return done


def _relink_one(automation, name, repo, number, sha, link, stop_at):
    """Whether the status needs no link any more. That it is still open is asked last, right before the write."""
    status = next((s for s in _read(f"/repos/{repo}/commits/{sha}/status?per_page=100", stop_at)["statuses"]
                   if s["context"] == name), None)
    target = commit_status.marked_url(link, automation)
    if not status or status["target_url"] == target or commit_status.automation_in(status["target_url"]) != automation:
        return True
    if _read(f"/repos/{repo}/pulls/{number}", stop_at)["state"] != "closed":
        return False
    commit_status.write_commit_status(repo, sha, name, CommitStatus(status["state"], status["description"], target),
                                      timeout=_left(stop_at))
    return True


def _read(endpoint, stop_at):
    try:
        return json.loads(commit_status.gh_api(endpoint, timeout=_left(stop_at)))
    except ValueError as e:
        raise CommitStatusError(f"GitHub gave no JSON for {endpoint}: {e}") from None


def _left(stop_at):
    return max(0.001, stop_at - time.monotonic())
