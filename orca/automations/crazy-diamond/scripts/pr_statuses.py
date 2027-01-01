"""The commit status of each PR's head: whether anything is left for crazy-diamond, a person, or CI.

Only precheck.py writes them, from what GitHub and the state files say in that run. A status is success only when nothing is
left, and whatever this file cannot tell counts as left: a ruleset may let GitHub merge on it. Python standard library only.
"""
from __future__ import annotations

import contextlib
import dataclasses
import sys
import time

import closed_pr_links
import commit_status
import crazy_diamond
import github
import model
import open_comments
import outlook
import pr_holds
import pr_search
import reply_ledger
import report_queue
import state_files
import state_writer
import status_text
import verifier_findings
import verifier_questions
import verifier_triage
import worker_queue
from report_to import NOTION
from verification_artifacts import earlier_findings, list_pr_artifacts, standing_findings
from verifier_log import SUGGESTION

AUTOMATION = "crazy-diamond"
# For all writes of one run together. The others are since the precheck started, which the Automation kills after 60 seconds.
WRITE_SECONDS = 10
LAST_READ_AT = 35
LAST_WRITE_AT = 45


@dataclasses.dataclass(frozen=True)
class Judged:
    """What a run of the precheck found out and saved."""
    board: outlook.Outlook
    found: pr_search.Found
    known_heads: dict  # heads.json's prs from before the run


@dataclasses.dataclass(frozen=True)
class Facts:
    """What a run read. open_comments is {pr key: {comment id: updated_at}}, without the PRs whose comments could not all be
    read, and known_heads {pr key: the head an earlier run saw}."""
    prs: tuple
    open_comments: dict
    known_heads: dict
    replies: dict    # replies.json
    questions: list  # verifier_questions.fold
    triage: list
    reports: dict    # reports.json


@dataclasses.dataclass
class Left:
    """What is left on one PR, as parts of a sentence, by who it waits for."""
    nobody: list = dataclasses.field(default_factory=list)  # no worker and no person will come for it
    owner: list = dataclasses.field(default_factory=list)
    time: list = dataclasses.field(default_factory=list)    # ends by itself
    questions: int = 0                                      # to the owner, and open
    suggestions: int = 0                                    # nobody decided on them, and that is as it should be


def _conflict(cfg, pr, left):
    if pr.mergeable == "CONFLICTING":
        _whose(cfg, "conflict", left).append(status_text.CONFLICT)
    elif pr.mergeable != "MERGEABLE":
        left.time.append(status_text.UNKNOWN_CONFLICT)


def _ci(cfg, pr, left):
    if pr.unsuccessful:
        _whose(cfg, "ci_failed", left).append(status_text.ci_failed(pr.unsuccessful))
    if not pr.ci_ended:
        left.time.append(status_text.CI)


def _comments(cfg, facts, pr, left):
    records = (facts.replies["prs"].get(pr.key) or {"comments": {}})["comments"]
    asked = open_comments.waiting_for_owner(records)
    left.questions += len(asked)
    if pr.key not in facts.open_comments:
        left.time.append(status_text.COMMENTS_UNREAD)
        return
    others = facts.open_comments[pr.key].keys() - asked
    if others:
        _whose(cfg, "comment", left).append(status_text.comments(len(others)))


def _standing(cfg, pr):
    """The findings that still stand at the head, or None while its verification is not there or cannot be understood."""
    directory = cfg.verifier_artifacts_dir
    found = verifier_findings.load_verifier_artifact(directory, pr.repo, pr.number, pr.head_sha)
    if found is None:
        return None
    artifacts = list_pr_artifacts(directory, pr.repo, pr.number)
    at = next((i for i, a in enumerate(artifacts) if a["target_sha"] == pr.head_sha), None)
    if at is None:
        return None
    standing = set(standing_findings(artifacts[at], artifacts[at + 1:]))
    findings = [e for e in earlier_findings(artifacts[at:]) if e.fingerprint in standing]
    if standing - {e.fingerprint for e in findings}:
        return None  # the file that says how bad one is has gone
    if found[1]["verdict"] == "fail" and all(e.finding.get("severity") == SUGGESTION for e in findings):
        return None  # it says that something blocks, and not what
    return findings


def _verifier(cfg, facts, pr, left):
    findings = _standing(cfg, pr) if cfg.verifier_artifacts_dir else []
    if findings is None:
        left.time.append(status_text.VERIFICATION)
    standing = {e.fingerprint for e in findings or []}
    closed = verifier_findings.closed_by_worker(facts.questions, pr.repo, pr.number)
    undecided = [(q, fp) for q in facts.questions if (q["repo"], q["pr_number"]) == (pr.repo, pr.number)
                 for fp in q["undecided"] if fp not in closed
                 if q["state"] == verifier_questions.OPEN or fp in standing or not cfg.verifier_artifacts_dir]
    left.questions += len({q["id"] for q, _ in undecided})
    asked = {fp for _, fp in undecided}

    def by_severity(is_suggestion):
        return [{"fingerprint": e.fingerprint} for e in findings or []
                if (e.finding.get("severity") == SUGGESTION) == is_suggestion and e.fingerprint not in asked]

    blocking, suggestions = verifier_findings.left_to_handle(
        cfg.verifier_artifacts_dir, pr.repo, pr.number, pr.head_sha, by_severity(False), by_severity(True), facts.triage,
        facts.questions)
    if cfg.actions["verifier"] == crazy_diamond.NOTIFY:
        unwanted = suggestions  # nobody is told about suggestions alone
    else:
        newest = {e["fingerprint"]: e["disposition"] for e in facts.triage
                  if (e["repo"], e["pr_number"]) == (pr.repo, pr.number)}
        unwanted = [f for f in suggestions if newest.get(f["fingerprint"]) == verifier_triage.NOT_TRIAGED]
    # What a worker says is gone, until a verification from after that raises it.
    said_gone = closed.keys() & {f["fingerprint"] for f in by_severity(True)} - {f["fingerprint"] for f in suggestions}
    left.suggestions = len(unwanted) + len(said_gone)
    count = len(blocking) + len(suggestions) - len(unwanted)
    if count:
        _whose(cfg, "verifier", left).append(status_text.findings(count))


def _whose(cfg, kind, left):
    return left.owner if cfg.actions[kind] == crazy_diamond.NOTIFY else left.nobody


def _left(cfg, facts, pr):
    left = Left()
    if cfg.actions["conflict"] != crazy_diamond.IGNORE:
        _conflict(cfg, pr, left)
    if cfg.actions["ci_failed"] != crazy_diamond.IGNORE:
        _ci(cfg, pr, left)
    if cfg.actions["comment"] != crazy_diamond.IGNORE:
        _comments(cfg, facts, pr, left)
    if cfg.actions["verifier"] != crazy_diamond.IGNORE:
        _verifier(cfg, facts, pr, left)
    if left.questions:
        left.owner.insert(0, status_text.questions(left.questions))
    return left


def judge(cfg, facts, board, pr, *, can_start=True):
    """(state, description) of the status the PR's head should have, or None for no status."""
    if model.is_excluded(cfg, pr):  # also one that was excluded while its worker runs
        return None
    record = board.workers.get(pr.key)
    if record and record["state"] == worker_queue.RUNNING:
        return "pending", status_text.RUNNING
    if pr_holds.blocked(pr.key, pr.head_ref, board.holds, board.now):
        return "pending", status_text.HELD
    if record and record["state"] == worker_queue.QUEUED and (
            outlook.given_up(cfg, record, board.rounds.get(pr.key)) or outlook.round_limit(cfg, board.rounds.get(pr.key))):
        return "failure", status_text.GAVE_UP
    cannot_start = "error", status_text.CANNOT_START
    work = board.work_left(pr.key)
    if record or pr.key in board.with_events or work:
        waits = status_text.waits([status_text.UNKNOWN_CONFLICT]) if work == outlook.MAY_CONFLICT else status_text.WAITS
        return ("pending", waits) if can_start else cannot_start
    if facts.known_heads.get(pr.key) != pr.head_sha:
        return "pending", status_text.NEW  # GitHub may not list the checks of a push yet
    left = _left(cfg, facts, pr)
    if left.nobody:
        return ("failure", status_text.left(left.nobody)) if can_start else cannot_start
    if left.owner:
        return "pending", status_text.owner(left.owner)
    if left.time:
        return "pending", status_text.waits(left.time)
    return "success", status_text.done(left.suggestions)


def _link(cfg, facts, pr):
    """The page of the report on the PR's head, or the PR while there is none."""
    if cfg.report_to.to != NOTION:
        return pr.url
    return report_queue.link_of(facts.reports, report_queue.key_of(pr.repo, pr.number, pr.head_sha)) or pr.url


def publish(cfg, facts, board, started, *, can_start=True, only_lower=False):
    """What commit_status.publish returns for the statuses of the PRs. started is the time.monotonic() at which the
    precheck began. only_lower is for a run that judged nothing: it only takes back a success. The statuses of closed PRs get
    the link to a page that came after the last run (closed_pr_links.py)."""
    heads = []
    for pr in facts.prs:
        wanted = judge(cfg, facts, board, pr, can_start=can_start)
        if only_lower and wanted and wanted[0] == "failure":
            wanted = "pending", status_text.WAITS  # the next full run finds out whether a worker comes
        if wanted:
            heads.append(commit_status.Head(pr.repo, pr.number, _link(cfg, facts, pr), pr.head_sha, pr.checks, *wanted))
    stop_at = min(time.monotonic() + WRITE_SECONDS, started + LAST_WRITE_AT)
    result = commit_status.publish(AUTOMATION, cfg.commit_status, heads, stop_at, only_lower=only_lower)
    if cfg.report_to.to == NOTION:
        _relink_closed(cfg, facts, stop_at)
    return result


def _relink_closed(cfg, facts, stop_at):
    done = closed_pr_links.relink(AUTOMATION, cfg.commit_status, facts.reports, facts.prs, stop_at)
    if done:
        state = state_files.State(cfg.state_dir)
        with contextlib.suppress(state_writer.LockBusy), state_writer.locked(state) as writer:
            writer.write_reports(report_queue.linked(state_files.read_json(state.reports, {}), done))


def _find_open_comments(cfg, found, replies, started):
    """{pr key: open_comments.find} of the PRs crazy-diamond works on, or {} when GitHub does not give all comments."""
    if cfg.actions["comment"] == crazy_diamond.IGNORE:
        return {}
    wanted = [(pr, node) for pr, node in zip(found.prs, found.nodes) if not model.is_excluded(cfg, pr)]
    try:
        pr_search.complete_talk([node for _, node in wanted], started + LAST_READ_AT)
    except github.GhError as e:
        print(f"warning: commit statuses: {e.message}", file=sys.stderr)
        return {}
    return {pr.key: open_comments.find(cfg, found.viewer, model.comments(node),
                                       (replies["prs"].get(pr.key) or {"comments": {}})["comments"]) for pr, node in wanted}


def _read_facts(cfg, state, found, known_heads, started):
    replies, triage = reply_ledger.load(state), verifier_triage.read_log(state.verifier_triage)
    return Facts(prs=found.prs, open_comments=_find_open_comments(cfg, found, replies, started),
                 known_heads={key: head["head_sha"] for key, head in known_heads.items()}, replies=replies, triage=triage,
                 reports=state_files.read_json(state.reports, {}),
                 questions=verifier_questions.fold(verifier_questions.read_log(state.verifier_questions), triage))


def publish_judged(cfg, state, judged, started):
    """publish at the end of a run that judged the PRs. It comes after everything the run saves, so that no change waits for
    it, and adds the open comments to seen.json. A PR that closed since the run saved may be gone from there, and stays gone."""
    facts = _read_facts(cfg, state, judged.found, judged.known_heads, started)
    with contextlib.suppress(state_writer.LockBusy), state_writer.locked(state) as writer:
        seen = state_files.read_json(state.seen)
        for key in facts.open_comments.keys() & seen["prs"].keys():
            seen["prs"][key]["open_comments"] = facts.open_comments[key]
        writer.write_seen(seen)
    return publish(cfg, facts, judged.board, started)


def publish_from_saved(cfg, state, started, **how):
    """publish in a run that judged nothing. It reads GitHub, takes the state files as they are, and saves none. Whatever
    GitHub does not give is only a warning."""
    if state_files.read_json(state.seen) is None:
        return [], False
    try:
        found = pr_search.read_open(cfg)
    except github.GhError as e:
        print(f"warning: commit statuses: {e.message}", file=sys.stderr)
        return [], False
    known_heads = (state_files.read_json(state.heads) or {}).get("prs") or {}
    return publish(cfg, _read_facts(cfg, state, found, known_heads, started),
                   outlook.load(cfg, state, state_files.utcnow()), started, **how)
