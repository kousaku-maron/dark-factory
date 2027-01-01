"""When a commit status of crazy-diamond may say success: only when nothing is left on the PR. Every combination of what can
be left goes through pr_statuses.judge beside an answer worked out here from the names of the cases alone.
"""
import dataclasses
import datetime
import itertools
import json
import os
import shutil
import sys
import tempfile
import unittest

import test_crazy_diamond as base
from test_crazy_diamond import REPO, check, comment, minutes_ago, pr_node, running, verifier_artifact

sys.path.insert(0, base.SCRIPTS)
import crazy_diamond  # noqa: E402
import model  # noqa: E402
import open_comments  # noqa: E402
import outlook  # noqa: E402
import pr_statuses  # noqa: E402
from commit_status import MAX_DESCRIPTION, marked_url  # noqa: E402

KEY = f"{REPO}#1"
HEAD, OLD_HEAD, NEXT_HEAD = "a" * 40, "b" * 40, "c" * 40
NOW = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
KINDS = ("conflict", "ci_failed", "comment", "verifier")
POLICY = {"needs_owner": "draft", "wont_fix": "draft", "wont_fix_allowed": "draft", "fixed": "draft", "agree": "react"}

# What a case means for the status: nothing is left, it ends by itself, it waits for the owner, or nobody comes for it.
DONE, TIME, OWNER, NOBODY = "done", "time", "owner", "nobody"


def action_run(name, conclusion, at, workflow="CI", suite="COMPLETED"):
    c = check(name, conclusion) if conclusion else running(name)
    return {**c, "startedAt": f"2026-12-14T{at}:00:00Z", "checkSuite": {
        "status": suite, "app": {"slug": "github-actions"}, "workflowRun": {"event": "push", "workflow": {"name": workflow}}}}


def mark(automation, state="FAILURE"):
    return {"__typename": "StatusContext", "context": automation, "state": state, "description": "",
            "targetUrl": marked_url(f"https://github.com/{REPO}/pull/1", automation)}


PASSED = check("ci", "SUCCESS")
IN_CANCELLED_RUN = action_run("gate", "FAILURE", "05")
IN_CANCELLED_RUN["checkSuite"]["conclusion"] = "CANCELLED"
MERGEABLE = {"MERGEABLE": {DONE}, "CONFLICTING": {NOBODY}, "UNKNOWN": {TIME}}
CHECKS = {
    "none yet": ([], {TIME}),
    "only marks": ([mark("moody-blues"), mark("crazy-diamond", "PENDING")], {TIME}),
    "passed, beside failed marks": ([PASSED, mark("moody-blues"), mark("crazy-diamond")], {DONE}),
    "skipped": ([check("ci", "SKIPPED"), check("lint", "NEUTRAL")], {DONE}),
    "failed": ([PASSED, check("lint")], {NOBODY}),
    "a failed status": ([PASSED, {"__typename": "StatusContext", "context": "ci/build", "state": "ERROR"}], {NOBODY}),
    "cancelled": ([check("ci", "CANCELLED")], {NOBODY}),
    "failed in a cancelled run": ([IN_CANCELLED_RUN], {NOBODY}),
    "running": ([PASSED, running("lint")], {TIME}),
    "failed and running": ([check("ci"), running("lint")], {NOBODY, TIME}),
    "failed, then passed": ([action_run("ci", "SUCCESS", "05"), action_run("ci", "FAILURE", "04")], {DONE}),
    "passed, then cancelled": ([action_run("ci", "CANCELLED", "05"), action_run("ci", "SUCCESS", "04")], {NOBODY}),
    "failed, then running": ([action_run("ci", "FAILURE", "04"), action_run("ci", None, "05", suite="IN_PROGRESS")], {TIME}),
    "passed, with a job to come": ([action_run("ci", "SUCCESS", "05", suite="IN_PROGRESS")], {TIME}),
    "failed in another workflow": ([action_run("ci", "SUCCESS", "05"), action_run("ci", "FAILURE", "04", "Nightly")], {NOBODY}),
}


def reply(cid, *kinds, written=None, at="2026-12-14T01:00:00Z", **finding):
    findings = [{"id": f"R{i}", "kind": kind, "text": "x", **finding} for i, kind in enumerate(kinds, 1)]
    return {cid: {"comment": {"id": cid, "type": "issue_comment", "url": "", "updated_at": at, "thread": None, "root": None,
                              "author": "bob", "class": "human"},
                  "policy": POLICY, "changed_at": at, "findings": findings, "written": written, "sending": None, "why": None}}


def thread(*comments, resolved=False):
    return {"id": "T1", "isResolved": resolved, "path": "a.py", "comments": {"nodes": list(comments)}}


LATER = "2026-12-14T02:00:00Z"
COMMENTS = {  # name -> (fields of the PR node, records in replies.json, what is left)
    "none": ({}, {}, {DONE}),
    "one of the owner": ({"comments": [comment("C1", author="alice")]}, {}, {DONE}),
    "open": ({"comments": [comment("C1")]}, {}, {NOBODY}),
    "open in a thread": ({"threads": [thread(comment("C1"))]}, {}, {NOBODY}),
    "replied to": ({"comments": [comment("C1")]}, reply("C1", "fixed", written={"as": "text"}), {DONE}),
    "edited after the reply": ({"comments": [comment("C1", at=LATER)]}, reply("C1", "fixed", written={"as": "text"}), {NOBODY}),
    "a question is open": ({"comments": [comment("C1")]}, reply("C1", "needs_owner", question="?"), {OWNER}),
    "a question is open in a resolved thread": (
        {"threads": [thread(comment("C1"), resolved=True)]}, reply("C1", "needs_owner", question="?"), {OWNER}),
    "the owner wants a change": (
        {"comments": [comment("C1")]}, reply("C1", "needs_owner", question="?", owner={"decision": "fix"}), {OWNER}),
    "unread": (None, {}, {TIME}),
}

FAIL = {"skill": "s", "severity": "blocking", "file": "a.py", "line": 1, "summary": "crash", "failure_path": "x"}
IDEA = {"skill": "s", "severity": "suggestion", "file": "a.py", "line": 2, "summary": "name"}


def triaged(finding, disposition, actor, commit_sha=None):
    return {"repo": REPO, "pr_number": 1, "fingerprint": fingerprint(finding), "disposition": disposition, "actor": actor,
            "severity": finding["severity"], "commit_sha": commit_sha, "recorded_at": NOW.isoformat(), "reason": "why"}


def fingerprint(finding):
    return base.expected_fingerprint("s", finding["file"], finding["summary"])


def asked(finding, answered_by=None, at="2026-12-20T10:30:00Z"):
    """A question about the finding. The verification of OLD_HEAD is from before at, and that of HEAD from after it."""
    answer = answered_by and {"recorded_at": at, "option": None, "text": "why", "actor": answered_by}
    return {"repo": REPO, "pr_number": 1, "id": "Q1", "recorded_at": "2026-12-20T09:00:00Z", "answer": answer,
            "state": "answered" if answer else "open", "undecided": [fingerprint(finding)]}


VERIFIER = {  # name -> ({head: artifact fields}, triage, questions, what is left); None: no verifier_artifacts_dir
    "off": (None, [], [], {DONE}),
    "off, and a worker closed a question": (None, [triaged(IDEA, "needs_human", "worker")], [asked(IDEA, "worker")], {DONE}),
    "not verified yet": ({}, [], [], {TIME}),
    "only an older head is verified": ({OLD_HEAD: {"verdict": "pass", "findings": []}}, [], [], {TIME}),
    "passed": ({HEAD: {"verdict": "pass", "findings": []}}, [], [], {DONE}),
    "blocking": ({HEAD: {"findings": [FAIL]}}, [], [], {NOBODY}),
    "blocking, a worker says fixed": ({HEAD: {"findings": [FAIL]}}, [triaged(FAIL, "fixed", "worker", HEAD)], [], {NOBODY}),
    "blocking, declined by the owner": ({HEAD: {"findings": [FAIL]}}, [triaged(FAIL, "wontfix", "owner")], [], {DONE}),
    "blocking, sent to another PR": ({HEAD: {"findings": [FAIL]}}, [triaged(FAIL, "follow_up", "owner")], [], {DONE}),
    "blocking, asked": ({HEAD: {"findings": [FAIL]}}, [], [asked(FAIL)], {OWNER}),
    "blocking, answered": ({HEAD: {"findings": [FAIL]}}, [], [asked(FAIL, "owner")], {OWNER}),
    "asked, and the head is not verified": ({}, [], [asked(FAIL)], {OWNER, TIME}),
    "asked, and the head no longer has it": ({HEAD: {"verdict": "pass", "findings": []}}, [], [asked(FAIL)], {OWNER}),
    "blocking, its question closed by a worker": (
        {HEAD: {"findings": [FAIL]}}, [triaged(FAIL, "needs_human", "worker")], [asked(FAIL, "worker")], {NOBODY}),
    "a suggestion, asked": (
        {HEAD: {"verdict": "pass", "findings": [IDEA]}}, [triaged(IDEA, "needs_human", "worker")], [asked(IDEA)], {OWNER}),
    "a suggestion, answered": (
        {HEAD: {"verdict": "pass", "findings": [IDEA]}}, [triaged(IDEA, "needs_human", "worker")], [asked(IDEA, "owner")],
        {OWNER}),
    "a suggestion, found again after a worker closed its question": (
        {HEAD: {"verdict": "pass", "findings": [IDEA]}}, [triaged(IDEA, "needs_human", "worker")], [asked(IDEA, "worker")],
        {NOBODY}),
    "a suggestion, its question closed by a worker after this verification": (
        {HEAD: {"verdict": "pass", "findings": [IDEA]}}, [triaged(IDEA, "needs_human", "worker")],
        [asked(IDEA, "worker", at="2026-12-20T12:00:00Z")], {DONE}),
    "a suggestion, its question closed by a worker, and the head is not verified": (
        {}, [triaged(IDEA, "needs_human", "worker")], [asked(IDEA, "worker")], {TIME}),
    "blocking of an earlier run": (
        {OLD_HEAD: {"findings": [FAIL]}, HEAD: {"verdict": "pass", "findings": [], "past_findings": [
            {"fingerprint": fingerprint(FAIL), "status": "not_checked"}]}}, [], [], {NOBODY}),
    "blocking of an earlier run, solved": (
        {OLD_HEAD: {"findings": [FAIL]}, HEAD: {"verdict": "pass", "findings": [], "past_findings": [
            {"fingerprint": fingerprint(FAIL), "status": "resolved"}]}}, [], [], {DONE}),
    "a past finding nobody can read any more": (
        {HEAD: {"verdict": "pass", "findings": [], "past_findings": [{"fingerprint": "c" * 16, "status": "remains"}]}},
        [], [], {TIME}),
    "it fails for no reason": ({HEAD: {"verdict": "fail", "findings": []}}, [], [], {TIME}),
    "a suggestion": ({HEAD: {"verdict": "pass", "findings": [IDEA]}}, [], [], {NOBODY}),
    "a suggestion, declined": (
        {HEAD: {"verdict": "pass", "findings": [IDEA]}}, [triaged(IDEA, "wontfix", "worker")], [], {DONE}),
    "a suggestion, past the round limit": (
        {HEAD: {"verdict": "pass", "findings": [IDEA]}}, [triaged(IDEA, "not_triaged", "precheck")], [], {DONE}),
    "a suggestion, fixed after this verification": (
        {HEAD: {"verdict": "pass", "findings": [IDEA]}}, [triaged(IDEA, "fixed", "worker", NEXT_HEAD)], [], {DONE}),
    "a suggestion, found again after the fix": (
        {HEAD: {"verdict": "pass", "findings": [IDEA]}}, [triaged(IDEA, "fixed", "worker", HEAD)], [], {NOBODY}),
    "a suggestion, found again after the fix and past the round limit": (
        {HEAD: {"verdict": "pass", "findings": [IDEA]}},
        [triaged(IDEA, "fixed", "worker", HEAD), triaged(IDEA, "not_triaged", "precheck")], [], {DONE}),
}

QUEUED = {"state": "queued", "seq": 1, "queued_at": minutes_ago(1), "head_ref": "feature/1", "base_ref": "main", "events": []}
RECORDS = {  # name -> (record in workers.json, its state in the status or None when it does not decide)
    "none": (None, None),
    "queued": (QUEUED, "pending"),
    "queued for a day": ({**QUEUED, "queued_at": minutes_ago(24 * 60)}, "pending"),
    "lost once": ({**QUEUED, "lost": [{}]}, "pending"),
    "lost three times": ({**QUEUED, "lost": [{}] * 3}, "failure"),
    "running": ({**QUEUED, "state": "running", "started_at": minutes_ago(1)}, "pending"),
    "running for a day": ({**QUEUED, "state": "running", "started_at": minutes_ago(24 * 60)}, "pending"),
    "stopped by a push": ({**QUEUED, "state": "moved"}, "pending"),
}


class World:
    """One PR and everything crazy-diamond knows of it. The names are those of the cases above."""

    def __init__(self, homes, mergeable="MERGEABLE", checks="passed, beside failed marks", comments="none", verifier="off",
                 record="none", actions=None, excluded=False, held=False, event=False, limited=False, known=True):
        directory = homes.get(verifier)
        self.cfg = crazy_diamond.parse_config({"repositories": [REPO], "actions": actions or {}, "exclude": {"labels": ["skip"]}},
                                              "/bot")
        self.cfg = dataclasses.replace(self.cfg, verifier_artifacts_dir=directory)
        fields, records, _ = COMMENTS[comments]
        node = pr_node(1, sha=HEAD, mergeable=mergeable, checks=CHECKS[checks][0], labels=["skip"] if excluded else [],
                       **(fields or {}))
        self.pr = model.parse_pr(node)
        found = {} if fields is None else {KEY: open_comments.find(self.cfg, "alice", model.comments(node), records)}
        _, triage, questions, _ = VERIFIER[verifier]
        self.facts = pr_statuses.Facts(prs=(self.pr,), open_comments=found, known_heads={KEY: HEAD if known else OLD_HEAD},
                                       replies={"prs": {KEY: {"comments": records}}}, questions=questions, triage=triage, reports={})
        worker = RECORDS[record][0]
        # seen says that every change on the PR was given to a worker: what the status finds left has no other trace.
        self.board = outlook.Outlook(
            cfg=self.cfg, workers={KEY: worker} if worker else {}, seen={KEY: {"verifier": {"sha": HEAD}}},
            heads={KEY: {"head_sha": HEAD, "head_ref": "feature/1", "base_ref": "main", "due": None}},
            holds={"h1": {"repo": REPO, "target": "1", "until": minutes_ago(-60)}} if held else {},
            rounds={KEY: {"rounds": {"total": 20}}} if limited else {}, triage=triage, questions=questions,
            now=NOW,
            events=[{"kind": "conflict", "action": "fix", "pr": {"key": KEY}}] if event else [])

    def judge(self, **how):
        return pr_statuses.judge(self.cfg, self.facts, self.board, self.pr, **how)


class Judge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = tempfile.mkdtemp(prefix="status-judgment.")
        cls.addClassCleanup(shutil.rmtree, root)
        cls.homes = {}
        for i, (name, (artifacts, *_)) in enumerate(VERIFIER.items()):
            if artifacts is None:
                continue
            cls.homes[name] = os.path.join(root, str(i))
            os.mkdir(cls.homes[name])
            for sha, fields in artifacts.items():
                data = {**verifier_artifact(sha=sha), "created_at": f"2026-12-20T1{sha == HEAD:d}:00:00Z", **fields}
                with open(os.path.join(cls.homes[name], f"{REPO.replace('/', '__')}__1__{sha}.json"), "w") as f:
                    json.dump(data, f)

    def judge(self, can_start=True, **case):
        result = World(self.homes, **case).judge(can_start=can_start)
        if result:
            self.assertTrue(0 < len(result[1]) <= MAX_DESCRIPTION and "\n" not in result[1], result)
        return result and result[0]

    @staticmethod
    def expected(left, can_start=True):
        if NOBODY in left:
            return "failure" if can_start else "error"
        return "pending" if left & {OWNER, TIME} else "success"

    @staticmethod
    def left(actions, mergeable, checks, comments, verifier):
        """What is left on the PR, with what the action of its kind makes of it."""
        found = {"conflict": MERGEABLE[mergeable], "ci_failed": CHECKS[checks][1], "comment": COMMENTS[comments][2],
                 "verifier": VERIFIER[verifier][3]}
        whole = set()
        for kind, left in found.items():
            action = actions.get(kind)
            if action == "ignore":
                continue
            if kind == "verifier" and verifier in (
                    "a suggestion", "a suggestion, found again after the fix",
                    "a suggestion, found again after a worker closed its question") and action == "notify":
                continue
            whole |= {OWNER if one == NOBODY and action == "notify" else one for one in left}
        return whole

    def test_every_combination_of_what_can_be_left(self):
        states = set()
        for actions in ({}, dict.fromkeys(KINDS, "notify"), dict.fromkeys(KINDS, "ignore"), {"comment": "ignore"},
                        {"ci_failed": "notify", "verifier": "skill:x"}):
            for case in itertools.product(MERGEABLE, CHECKS, COMMENTS, VERIFIER):
                named = dict(zip(("mergeable", "checks", "comments", "verifier"), case))
                left = self.left(actions, **named)
                state = self.judge(actions=actions, **named)
                states.add(state)
                if state != self.expected(left):
                    self.fail(f"{state}, not {self.expected(left)}: {actions} {named}")
        self.assertEqual(states, {"success", "failure", "pending"})

    def test_what_a_worker_a_hold_and_a_new_head_make_of_it(self):
        """With each of them nothing, one thing, or many things are left. Only a PR that has none of them may be success."""
        lefts = ({}, {"mergeable": "CONFLICTING"}, {"checks": "failed"}, {"comments": "open"}, {"comments": "a question is open"},
                 {"checks": "running", "comments": "open", "verifier": "blocking"})
        for left, record, excluded, held, event, limited, known, can_start in itertools.product(
                lefts, RECORDS, *([(False, True)] * 6)):
            case = dict(left, record=record, excluded=excluded, held=held, event=event, limited=limited, known=known)
            state = self.judge(can_start, **case)
            decided = RECORDS[record][1]
            if excluded:
                expected = None
            elif record.startswith("running") or held:
                expected = "pending"
            elif decided == "failure" or (limited and RECORDS[record][0] and RECORDS[record][0]["state"] == "queued"):
                expected = "failure"
            elif decided or event:
                expected = "pending" if can_start else "error"
            elif not known:
                expected = "pending"
            else:
                expected = self.expected(self.left({}, **{
                    "mergeable": "MERGEABLE", "checks": "skipped", "comments": "none", "verifier": "off", **left}), can_start)
            if state != expected:
                self.fail(f"{state}, not {expected}: {case} {can_start=}")

    def test_the_number_of_suggestions_nobody_decided_on_is_in_the_sentence(self):
        for case in ({"verifier": "a suggestion, past the round limit"},
                     {"verifier": "a suggestion, its question closed by a worker after this verification"},
                     {"verifier": "a suggestion", "actions": {"verifier": "notify"}}):
            with self.subTest(case):
                self.assertEqual(World(self.homes, **case).judge(), ("success", "残っているものはありません（対応していない提案 1 件）"))

    def test_the_sentences(self):
        for case, expected in (
                ({"record": "running"}, "worker が対応しています"),
                ({"held": True}, "ほかの作業が終わるのを待っています"),
                ({"record": "queued"}, "対応の順番を待っています"),
                ({"known": False}, "新しいコミットを確認しています"),
                ({"record": "lost three times"}, "修正の上限に達したか、worker が続けて止まりました。オーナーの対応が必要です"),
                ({"mergeable": "CONFLICTING", "checks": "failed", "comments": "open", "verifier": "blocking"},
                 "残っています: コンフリクト、CI の失敗 1 件、終わっていないコメント 1 件、検証の指摘 1 件"),
                ({"comments": "a question is open", "verifier": "blocking, asked"},
                 "オーナーの返事か対応を待っています: 質問 2 件"),
                ({"mergeable": "UNKNOWN", "checks": "running", "comments": "unread", "verifier": "not verified yet"},
                 "待っています: コンフリクトの有無の確認、CI の結果、コメントの読み込み、検証の結果"),
                ({}, "残っているものはありません")):
            with self.subTest(case):
                self.assertEqual(World(self.homes, **case).judge()[1], expected)


class OpenComments(unittest.TestCase):
    def open(self, records=None, viewer="alice", config=None, **fields):
        cfg = crazy_diamond.parse_config({"repositories": [REPO], **(config or {})}, "/bot")
        return set(open_comments.find(cfg, viewer, model.comments(pr_node(1, **fields)), records or {}))

    def test_which_comments_count(self):
        said = [comment("C1"), comment("C2", author="alice"), comment("C3", author="rev", bot=True), comment("C4", body="[no-bot]")]
        self.assertEqual(self.open(comments=said), {"C1", "C3", "C4"})
        self.assertEqual(self.open(comments=said, config={"comment_authors": ["rev[bot]"]}), {"C3"})
        self.assertEqual(self.open(comments=said, config={"replies": {"human": {"exclude": ["[no-bot]"]}}}), {"C1", "C3"})

    def test_a_resolved_thread_and_a_hidden_comment_are_finished(self):
        self.assertEqual(self.open(threads=[thread(comment("C1"), comment("C2"))]), {"C1", "C2"})
        self.assertEqual(self.open(threads=[thread(comment("C1"), comment("C2"), resolved=True)]), set())
        self.assertEqual(self.open(threads=[thread(comment("C1"), {**comment("C2"), "isMinimized": True})],
                                   comments=[{**comment("C3"), "isMinimized": True}]), {"C1"})

    def test_a_later_answer_of_the_owner_in_the_thread(self):
        def answered(**mine):
            return self.open(threads=[thread(comment("C1", body="Rename?"), {**comment("M1", author="Alice", at=LATER), **mine})])
        self.assertEqual(answered(body="No."), set())
        self.assertEqual(answered(body="No.", state="PENDING"), {"C1"})
        self.assertEqual(answered(createdAt="2026-12-14T00:00:00Z"), {"C1"})
        self.assertEqual(answered(createdAt="2026-12-14T01:00:00Z"), {"C1"})
        self.assertEqual(answered(body="Done.\n\n<!-- crazy-diamond reply:C1 -->"), set())
        self.assertEqual(answered(body="Done.\n\n<!-- crazy-diamond reply:C9 -->"), {"C1"})
        self.assertEqual(self.open(threads=[thread(comment("C1")), {**thread(comment("M1", author="alice", at=LATER)), "id": "T2"}],
                                   comments=[comment("M2", author="alice", at=LATER)]), {"C1"})
        self.assertEqual(self.open(threads=[thread(comment("C1", at="2026-12-14T03:00:00Z"),
                                                   comment("M1", author="alice", at=LATER))]), {"C1"})

    def test_an_answer_of_somebody_else_finishes_nothing(self):
        self.assertEqual(self.open(threads=[thread(comment("C1"), comment("C2", author="carol", at=LATER))]), {"C1", "C2"})
        self.assertEqual(self.open(comments=[
            comment("C1"), comment("C2", author="carol", at=LATER, body="<!-- crazy-diamond reply:C1 -->")]), {"C1", "C2"})

    def test_an_answer_in_the_conversation_says_what_it_is_about(self):
        def answered(body, asked="Please rename this.\n\nok"):
            return self.open(comments=[comment("C1", body=asked), comment("M1", author="alice", at=LATER, body=body)]) == set()
        for body in ("> Please rename this.\n\nNo.", "> ok\nYes", ">please\n> rename this.", "See https://example.com/comment/C1",
                     "<!-- crazy-diamond reply:C1 -->"):
            with self.subTest(body):
                self.assertTrue(answered(body))
        for body in ("No.", "", "Please rename this.", "> o\nNo", "> name\nNo", "> Another line", ">\n>\nNo",
                     "> Please rename this.\n\n<!-- crazy-diamond reply:C2 -->"):
            with self.subTest(body):
                self.assertFalse(answered(body))
        review = {**comment("R1", body="Please rename this."), "state": "CHANGES_REQUESTED"}
        self.assertEqual(self.open(reviews=[review], comments=[
            comment("M1", author="alice", at=LATER, body="> Please rename this.\nNo")]), set())


if __name__ == "__main__":
    unittest.main()
