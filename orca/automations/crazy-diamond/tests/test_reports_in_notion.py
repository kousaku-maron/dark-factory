"""Where the verification-triage goes: with every report_to, what of it GitHub gets, and with report_to: notion, the pages,
the links of the commit statuses, and what a Notion that fails does to them.

The scripts run against tests/fake_gh.py and orca/lib/tests/fake_codex.py. The precheck starts send_reports.py as it does
for a real bot, and each test waits for that process to end. Notion answers it only after the precheck has ended, so that
what the precheck reads last does not depend on which of the two is faster.
"""
import contextlib
import datetime
import json
import os
import subprocess
import sys
import time
import unittest

import test_crazy_diamond as base
from test_crazy_diamond import OTHER_REPO, REPO, check, pr_node
from test_verifier_questions import PUSHED, SHA1, SHA2, QuestionHome, fp, question, record

import crazy_diamond  # noqa: F401  (puts orca/lib on sys.path)
import report_queue

sys.path.insert(0, os.path.join(base.HERE, "..", "..", "..", "lib", "tests"))
import fake_codex
import races

CRASH, SPLIT = "marker-crash an empty cart ends in an error", "marker-split the total is computed twice"
REASON, ANSWER, NOTE = "marker-reason", "marker-answer", "marker-note"
MARKERS = (CRASH, SPLIT, REASON, ANSWER, NOTE)
PR_URL = f"https://github.com/{REPO}/pull/1"
MARK = "#automation-status=crazy-diamond"
PASSED = check("ci", "SUCCESS")
UNKNOWN = {"fail_visibility": {"exit": 1, "stderr": "HTTP 503"}}
PUBLIC = {"visibility": {REPO: "PUBLIC"}}


class ReportHome(QuestionHome):
    """In a public repository, with the reports in Notion. PR 1 is at SHA1, where two findings wait."""
    codex = None  # the program instead of the fake one

    def setUp(self):
        super().setUp()
        self.notion = fake_codex.FakeNotion(self.home)
        self.addCleanup(self.wait_for_sender)
        self.write_fixture({**self.fx, **PUBLIC})
        self.report_to("notion")

    def report_to(self, to, **notion):
        self.configure(report_to=to, publish_commit_status="true", notion={
            "link_name": "Work", "data_source": f"collection://{fake_codex.DATA_SOURCE_ID}", **notion})

    def script_env(self, **more):
        # setUp of the base runs the precheck before there is a Notion.
        notion = self.notion.env if hasattr(self, "notion") else {}
        return super().script_env(**{**notion, **({"CODEX_BIN": self.codex} if self.codex else {}), **more})

    def run_script(self, name, *args, **kwargs):
        # setUp of the base runs the precheck before there is a Notion.
        held = "precheck" in name and hasattr(self, "notion")
        with self.notion.held() if held else contextlib.nullcontext():
            return super().run_script(name, *args, **kwargs)

    def senders(self):
        """The processes of this bot home that send reports."""
        found = subprocess.run(["ps", "-axww", "-o", "args="], capture_output=True, text=True, check=True).stdout
        return [line for line in found.splitlines() if "send_reports.py" in line and self.home in line]

    def wait_for_sender(self):
        stop_at = time.monotonic() + 100
        while self.senders():
            self.assertLess(time.monotonic(), stop_at, "send_reports.py did not end")
            time.sleep(0.05)

    def tick(self):
        """One minute: a precheck, an agent that only claims what it found, and the end of what the precheck started."""
        r = self.precheck()
        self.assertNotIn("Traceback", r.stderr)
        if self.state_file("pending.json"):
            self.assertEqual(self.run_script("state.py", "claim").returncode, 0)
            self.drop_claim()
        self.wait_for_sender()
        return r

    def at(self, sha, *findings, **fields):
        self.verify(sha, *findings, **fields)
        self.set_prs(pr_node(1, sha=sha, checks=[PASSED]))

    def two_findings(self):
        self.at(SHA1, (CRASH, "blocking"), (SPLIT, "suggestion"))

    def ask_and_decline(self):
        self.round([question(CRASH)], [record(SPLIT, "wontfix", reason=REASON)])

    def later_run(self):
        self.at(SHA2, created_at="2026-12-21T10:00:00Z", past_findings=[
            {"fingerprint": fp(CRASH), "status": "remains", "checked_by": "verifier", "title": CRASH, "status_note": NOTE},
            {"fingerprint": fp(SPLIT), "status": "resolved", "checked_by": "verifier", "title": SPLIT}])

    def reports_file(self):
        return self.state_file("reports.json") or {}

    def entry(self, sha=SHA1):
        return self.reports_file()[report_queue.key_of(REPO, 1, sha)]

    def ten_minutes_pass(self):
        """Until then a report whose last write failed is not tried again (report_queue.ready)."""
        def earlier(reports):
            for entry in reports.values():
                if entry["tried_at"]:
                    tried_at = datetime.datetime.fromisoformat(entry["tried_at"]) - datetime.timedelta(minutes=10)
                    entry["tried_at"] = tried_at.isoformat()

        if self.reports_file():
            self.edit_state("reports.json", earlier)

    def pages(self):
        """[(commit, result, blocking findings, content)]"""
        return [(p["properties"]["コミット"], p["properties"]["結果"], p["properties"]["マージを止める指摘"], p["content"])
                for p in self.notion.pages]

    def links(self):
        """The target URL of each commit status crazy-diamond wrote, in order."""
        return [json.loads(c["stdin"])["target_url"] for c in self.calls() if "POST" in c["full_argv"]]

    def page_link(self, at=0):
        return f"https://app.notion.com/p/{self.notion.pages[at]['id']}{MARK}"

    def puts(self):
        return [c for c in self.calls() if "PUT" in c["full_argv"]]


class WhatReachesGitHub(ReportHome):
    """Every way a report is made, with each report_to and each state of the repository and of Notion."""

    def tick(self):
        """Later than the wait of a report that failed, so that each one is tried again."""
        self.ten_minutes_pass()
        return super().tick()

    def every_way(self):
        """A round with a question, the answer, a decision of the owner outside of it, the report of the precheck on a later
        commit, and publish-triage. Returns what the last one printed."""
        self.two_findings()
        self.tick()
        self.ask_and_decline()
        self.tick()
        self.answer("Q1", "--answer", ANSWER)
        self.tick()
        self.record_as_owner(CRASH, "wontfix")
        self.later_run()
        self.tick()
        self.tick()
        r = self.run_script("state.py", "publish-triage", "--repo", REPO, "--pr", "1")
        self.wait_for_sender()
        self.tick()
        self.assertEqual(len(self.triage()), 3)
        return json.loads(r.stdout)["result"]

    def assert_nothing_leaked(self):
        self.assertEqual(self.puts(), [])
        said = json.dumps(self.calls(), ensure_ascii=False)
        self.assertGreater(len(self.links()), 0)
        for marker in ("marker-", fp(CRASH), fp(SPLIT)):
            self.assertNotIn(marker, said)

    def test_in_a_private_repository_github_gets_it_all(self):
        """The only case that sends something, so the others can fail."""
        self.report_to("github")
        self.write_fixture({**self.fx, "visibility": {}})
        self.assertEqual(self.every_way(), "current")
        said = json.dumps([json.loads(c["stdin"]) for c in self.puts()], ensure_ascii=False)
        for marker in MARKERS:
            self.assertIn(marker, said)
        self.assertEqual({json.loads(c["stdin"])["commit_oid"] for c in self.puts()}, {SHA1, SHA2})
        self.assertEqual((self.reports_file(), self.notion.starts), ({}, []))

    def test_a_public_repository_with_report_to_github(self):
        self.report_to("github")
        self.assertEqual(self.every_way(), "failed")
        self.assert_nothing_leaked()
        stop = self.state_file("stop.json")
        self.assertEqual((stop["code"], stop["kind"]), (10, "config"))
        self.assertIn(f"because these repositories are public: {REPO}; set report_to to notion or none", stop["message"])

    def test_an_unknown_visibility_with_report_to_github(self):
        self.report_to("github")
        self.write_fixture({**self.fx, "visibility": {}, **UNKNOWN})
        self.assertEqual(self.every_way(), "failed")
        self.assert_nothing_leaked()
        self.assertIsNone(self.state_file("stop.json"))

    def test_no_report(self):
        self.report_to("none")
        self.assertEqual(self.every_way(), "nothing")
        self.assert_nothing_leaked()
        self.assertEqual((self.reports_file(), self.notion.starts), ({}, []))

    def test_notion_has_it_all(self):
        self.assertEqual(self.every_way(), "queued")
        self.assert_nothing_leaked()
        self.assertEqual([(sha, result, blocking) for sha, result, blocking, _ in self.pages()],
                         [(SHA1, "対応ずみ", 0), (SHA2, "対応ずみ", 0)])
        for marker in (CRASH, SPLIT, REASON, ANSWER, NOTE):
            self.assertIn(marker, self.pages()[-1][3])
        self.assertEqual(self.links()[-1], self.page_link(1))

    def test_notion_when_github_does_not_answer_for_the_visibility(self):
        self.write_fixture({**self.fx, "visibility": {}, **UNKNOWN})
        self.assertEqual(self.every_way(), "queued")
        self.assert_nothing_leaked()
        self.assertEqual(len(self.pages()), 2)

    def assert_only_the_pr_is_linked(self):
        self.assert_nothing_leaked()
        self.assertEqual(set(self.links()), {PR_URL + MARK})
        self.assertIsNone(self.state_file("stop.json"))
        self.assertEqual({(bool(e["due"]), e["page"]) for e in self.reports_file().values()}, {(True, None)})

    def test_a_notion_that_refuses(self):
        self.notion.trouble(fake_codex.CREATE, "refuse")
        self.every_way()
        self.assert_only_the_pr_is_linked()
        self.assertEqual(self.pages(), [])
        self.assertIn("Notion refuses this", self.entry()["error"])

    def test_in_a_private_repository_too_a_notion_that_refuses_sends_nothing_to_github(self):
        """Here GitHub would take the report, so only report_to keeps it away."""
        self.write_fixture({**self.fx, "visibility": {}})
        self.notion.trouble(fake_codex.CREATE, "refuse")
        self.every_way()
        self.assert_only_the_pr_is_linked()

    def test_in_a_private_repository_too_report_to_none_sends_nothing(self):
        self.report_to("none")
        self.write_fixture({**self.fx, "visibility": {}})
        self.assertEqual(self.every_way(), "nothing")
        self.assert_nothing_leaked()

    def test_a_notion_whose_answers_are_lost(self):
        """The page is there, and nobody knows its id, so the link stays the PR. A later run finds it, and that update fails."""
        self.notion.trouble(fake_codex.CREATE, "die")
        self.notion.trouble(fake_codex.UPDATE, "die")
        self.every_way()
        self.assert_only_the_pr_is_linked()
        self.assertEqual([sha for sha, *_ in self.pages()], [SHA1, SHA2])

    def test_without_codex(self):
        self.codex = "/nonexistent/codex"
        self.every_way()
        self.assert_only_the_pr_is_linked()

    def test_without_the_connector(self):
        self.report_to("notion", link_name="Other")
        self.every_way()
        self.assert_only_the_pr_is_linked()
        self.assertEqual(self.notion.calls, [])


class Pages(ReportHome):
    def test_an_answer_changes_the_page_that_shows_the_question(self):
        self.two_findings()
        self.round([question(CRASH)], [record(SPLIT)])  # the fix is the new head
        self.set_prs(pr_node(1, sha=PUSHED, checks=[PASSED]))
        self.assertEqual((self.pages(), self.links()), ([], []))
        self.tick()
        [(sha, result, blocking, content)] = self.pages()
        self.assertEqual((sha, result, blocking), (PUSHED, "判断待ち", 1))
        self.assertIn("### Q1. ", content)
        self.assertNotIn("<details>", content)
        self.assertEqual(self.links()[-1], PR_URL + MARK)
        self.tick()
        self.assertEqual(self.links()[-1], self.page_link())

        # The owner splits their answer: the decisions change the same page, though the question is about SHA1.
        self.answer("Q1", "--answer", ANSWER)
        self.tick()
        [(sha, result, blocking, content)] = self.pages()
        self.assertEqual((sha, result, blocking), (PUSHED, "未対応あり", 1))
        self.assertIn(ANSWER, content)
        self.record_as_owner(CRASH, "wontfix")
        self.tick()
        self.assertEqual([page[:3] for page in self.pages()], [(PUSHED, "対応ずみ", 0)])
        self.assertEqual(self.puts(), [])

    def test_a_lost_answer_leaves_one_page_and_the_next_run_links_it(self):
        self.two_findings()
        self.tick()
        self.ask_and_decline()
        self.notion.trouble(fake_codex.CREATE, "die")
        self.tick()
        self.assertEqual((len(self.pages()), self.entry()["page"]), (1, None))
        self.notion.no_trouble()
        self.ten_minutes_pass()
        r = self.tick()
        self.assertIn(f"warning: the report of {REPO}#1@{SHA1} could not be written to Notion and is tried again: ", r.stderr)
        self.assertEqual((len(self.pages()), self.entry()["due"], self.entry()["error"]), (1, None, None))
        self.assertEqual(self.links()[-1], PR_URL + MARK)
        written = len(self.links())
        self.assertNotIn("Notion", self.tick().stderr)
        self.assertEqual(self.links()[written:], [self.page_link()])  # nothing but the link changed

        # A page stays linked while a later write fails.
        self.answer("Q1", "--answer", ANSWER)
        self.notion.trouble(fake_codex.UPDATE, "refuse")
        self.tick()
        self.tick()
        self.assertTrue(self.entry()["due"])
        self.assertEqual(self.links()[-1], self.page_link())

    def test_the_precheck_does_not_wait_for_a_notion_that_hangs(self):
        self.two_findings()
        self.ask_and_decline()
        self.notion.trouble(fake_codex.QUERY, "hang")
        self.precheck()
        self.assertEqual(self.links(), [PR_URL + MARK])
        self.assertEqual(len(self.senders()), 1)  # it ran on while the precheck ended
        self.precheck()
        stop_at = time.monotonic() + 60
        while len(self.senders()) > 1:  # the second one ends at once
            self.assertLess(time.monotonic(), stop_at)
            time.sleep(0.05)
        busy = self.run_script("send_reports.py")
        self.assertEqual(busy.returncode, 1, busy.stderr)
        self.assertIn("busy: another process holds", busy.stdout)
        subprocess.run(["pkill", "-f", f"send_reports.py --home {self.home}"], check=True)
        self.wait_for_sender()
        self.assertEqual(len(self.notion.starts), 1)
        # The lock of the dead process is free.
        self.notion.no_trouble()
        self.ten_minutes_pass()
        self.tick()
        self.assertEqual(len(self.pages()), 1)

    def test_a_busy_precheck_sends_too_and_one_with_nothing_due_starts_nothing(self):
        self.two_findings()
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual((self.senders(), self.notion.starts), ([], []))
        self.ask_and_decline()
        self.assertIn("busy", self.precheck().stdout)
        self.wait_for_sender()
        self.assertEqual(len(self.pages()), 1)

    def test_the_precheck_makes_the_page_of_a_commit_nobody_recorded_anything_on(self):
        self.report_to("none")
        self.two_findings()
        self.round(records=[record(CRASH, commit_sha="abc"), record(SPLIT, "wontfix")])
        self.report_to("notion")
        self.tick()  # what was recorded before the reports went to Notion gets a page as well
        self.tick()
        self.assertEqual([page[:3] for page in self.pages()], [(SHA1, "対応ずみ", 0)])
        self.later_run()
        for _ in range(3):
            self.tick()
        self.assertEqual([page[0] for page in self.pages()], [SHA1, SHA2])
        writes = [tool for tool, _ in self.notion.calls if tool in (fake_codex.CREATE, fake_codex.UPDATE)]
        self.assertEqual(writes, [fake_codex.CREATE] * 2)

    def test_publish_triage_writes_the_page_without_the_automation(self):
        self.two_findings()
        self.ask_and_decline()
        self.assertEqual(json.loads(self.state_py("publish-triage", "--repo", REPO, "--pr", "1").stdout), {
            "result": "queued", "target_sha": SHA1, "why": f"scripts/send_reports.py writes the page of {SHA1} to Notion"})
        self.wait_for_sender()
        self.assertEqual(len(self.pages()), 1)

    def test_publish_triage_says_when_the_page_cannot_be_written_yet(self):
        def publish(code):
            out = json.loads(self.state_py("publish-triage", "--repo", REPO, "--pr", "1", code=code).stdout)
            self.wait_for_sender()
            return out

        self.two_findings()
        self.ask_and_decline()
        self.notion.trouble(fake_codex.CREATE, "refuse")
        self.assertEqual(publish(0)["result"], "queued")
        self.notion.no_trouble()
        starts, tried_at = len(self.notion.starts), datetime.datetime.fromisoformat(self.entry()["tried_at"])
        out = publish(1)
        self.assertEqual((out["result"], len(self.notion.starts), self.pages()), ("waiting", starts, []))
        self.assertIn(f"run this again after {(tried_at + datetime.timedelta(minutes=10)).isoformat()}", out["why"])
        self.assertIn("Notion refuses this", out["why"])
        self.ten_minutes_pass()
        self.assertEqual(publish(0)["result"], "queued")
        self.assertEqual(len(self.pages()), 1)
        self.assertEqual(publish(0)["result"], "queued")  # after a write that was done, at once
        self.notion.trouble(fake_codex.UPDATE, "refuse")
        self.answer("Q1", "--answer", ANSWER, "--disposition", "wontfix")
        self.assertEqual(publish(0)["result"], "queued")
        self.notion.no_trouble()
        self.assertEqual((publish(1)["result"], self.pages()[0][1]), ("waiting", "判断待ち"))  # also with a page
        self.ten_minutes_pass()
        self.assertEqual((publish(0)["result"], self.pages()[0][1]), ("queued", "対応ずみ"))

    def test_what_a_command_records_while_the_config_is_broken_reaches_every_page_once_it_is_mended(self):
        self.two_findings()
        self.ask_and_decline()
        self.tick()
        self.later_run()
        self.tick()
        self.tick()
        self.assertEqual([page[:2] for page in self.pages()], [(SHA1, "判断待ち"), (SHA2, "判断待ち")])
        self.set_prs(pr_node(2))  # the PR is closed, so no precheck looks at its commits any more
        self.tick()
        self.report_to("notion", link_name="")
        r = self.answer("Q1", "--answer", ANSWER, "--disposition", "wontfix")
        self.assertIn("warning: the report goes nowhere until this config error is fixed: ", r.stderr)
        self.assertEqual(self.precheck().returncode, 10)
        self.assertEqual(json.loads(self.state_py("publish-triage", "--repo", REPO, "--pr", "1", code=1).stdout)["result"],
                         "failed")
        self.report_to("notion")
        self.tick()
        self.assertEqual([page[:3] for page in self.pages()], [(SHA1, "対応ずみ", 0), (SHA2, "対応ずみ", 0)])

    def test_a_question_a_worker_closed_does_not_count_as_decided_while_the_finding_is_still_there(self):
        self.two_findings()
        self.ask_and_decline()
        self.tick()
        self.answer("Q1", "--answer", ANSWER, "--actor", "worker")
        self.later_run()
        self.tick()
        self.tick()
        [(_, result, blocking, content)] = [page for page in self.pages() if page[0] == SHA2]
        self.assertEqual((result, blocking), ("未対応あり", 1))
        self.assertIn("質問を取り下げたがまだある 1 件（指摘1）", content)

    def test_an_answer_after_the_pr_is_closed_changes_the_page_that_shows_the_question(self):
        self.two_findings()
        self.round([question(CRASH)], [record(SPLIT)])  # the page is about the fix, and the question about SHA1
        self.set_prs(pr_node(2))
        self.tick()
        self.assertEqual([page[:3] for page in self.pages()], [(PUSHED, "判断待ち", 1)])
        self.tick()
        self.answer("Q1", "--answer", ANSWER, "--disposition", "wontfix")
        self.tick()
        [(sha, result, blocking, content)] = self.pages()
        self.assertEqual((sha, result, blocking), (PUSHED, "対応ずみ", 0))
        self.assertIn(ANSWER, content)

    def test_an_answer_changes_every_page_that_shows_the_question(self):
        self.two_findings()
        self.ask_and_decline()
        self.tick()
        self.later_run()
        self.tick()
        self.tick()
        self.assertEqual([page[:2] for page in self.pages()], [(SHA1, "判断待ち"), (SHA2, "判断待ち")])
        self.answer("Q1", "--answer", ANSWER, "--disposition", "wontfix")
        self.tick()
        self.assertEqual([page[:3] for page in self.pages()], [(SHA1, "対応ずみ", 0), (SHA2, "対応ずみ", 0)])

    def test_a_report_that_went_to_the_other_place_is_none_here(self):
        self.write_fixture({**self.fx, "visibility": {}})
        self.two_findings()
        self.ask_and_decline()
        self.later_run()
        self.tick()
        self.tick()
        self.assertEqual((len(self.pages()), self.puts()), (2, []))
        self.report_to("github")
        self.tick()
        self.assertEqual(len(self.puts()), 1)
        self.answer("Q1", "--answer", ANSWER, "--disposition", "wontfix")
        self.tick()
        self.report_to("notion")
        self.tick()
        self.tick()
        [(sha, result, _, content)] = [page for page in self.pages() if page[0] == SHA2]
        self.assertEqual((sha, result), (SHA2, "対応ずみ"))
        self.assertIn(ANSWER, content)

    def test_a_short_commit_and_a_pr_without_artifacts_have_pages_too(self):
        self.state_py("record-triage", "--repo", OTHER_REPO, "--pr", "7", "--target-sha", "ABC1", "--artifact", "a.json",
                      "--fingerprint", fp(CRASH), "--disposition", "wontfix", "--actor", "owner", "--reason", REASON)
        self.tick()
        [page] = self.notion.pages
        self.assertEqual({key: page["properties"][key] for key in ("タイトル", "PR の URL", "コミット", "種類")}, {
            "タイトル": "#7", "PR の URL": f"https://github.com/{OTHER_REPO}/pull/7", "コミット": "abc1", "種類": "判断"})

    def test_the_sender_does_nothing_once_the_reports_go_elsewhere(self):
        self.two_findings()
        self.ask_and_decline()
        self.report_to("none")
        self.assertEqual(self.run_script("send_reports.py").returncode, 0)
        self.tick()
        self.assertEqual((self.notion.starts, self.links()), ([], [PR_URL + MARK]))


class TheOwnerHearsOfWrongColumns(ReportHome):
    """The number of findings is a text, the column for the commit is missing, and the select for the result lacks options."""
    TOLD = ("- 列「コミット」がありません。種類が「テキスト」の列を作ってください。\n"
            "- 列「結果」に選択肢「未対応あり」がありません。足してください。\n"
            "- 列「結果」に選択肢「対応ずみ」がありません。足してください。\n"
            "- 列「マージを止める指摘」の種類が「テキスト」です。「数値」に変えてください。\n")

    def setUp(self):
        super().setUp()
        self.two_findings()
        self.ask_and_decline()
        self.break_columns()
        self.tick()

    def break_columns(self, **more):
        columns = {**fake_codex.COLUMNS, "マージを止める指摘": "text", **more}
        del columns["コミット"]
        self.notion.change(columns=columns, options={**fake_codex.OPTIONS, "結果": ["合格", "不合格", "判断待ち"]})

    def mend_columns(self):
        self.notion.change(columns=fake_codex.COLUMNS, options=fake_codex.OPTIONS)

    def wait_is_over(self):
        """The columns are looked at again only 10 minutes after the last time."""
        def earlier(columns):
            checked_at = datetime.datetime.fromisoformat(columns["checked_at"]) - datetime.timedelta(minutes=10)
            columns["checked_at"] = checked_at.isoformat()

        self.edit_state("columns.json", earlier)

    def ends(self, code):
        r = self.tick()
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r

    def wakes(self):
        """The exit code of the Automation's precheck: 0 wakes the agent."""
        r = self.run_script("automation-precheck.sh", cwd=self.home)
        self.wait_for_sender()
        return r.returncode

    def ack(self):
        self.state_py("ack-columns", self.state_file("columns.json")["since"], "7")

    def test_once_and_the_status_is_written_all_the_same(self):
        r = self.ends(14)
        self.assertIn("columns (14): crazy-diamond のレポートを Notion に書けません。", r.stdout)
        self.assertIn(self.TOLD, r.stdout)
        self.assertIn("warning: no report is written to Notion until its columns are right: ", r.stderr)
        self.assertEqual(self.wakes(), 0)
        self.assertIn(self.TOLD, self.state_file("columns.json")["message"])
        self.assertIn("config/automations/crazy-diamond.yaml", self.state_file("columns.json")["message"])
        self.ack()
        self.assertEqual([self.wakes(), self.wakes()], [1, 1])
        self.ends(14)

        self.assertEqual((set(self.links()), self.pages(), self.state_file("stop.json"), self.puts()),
                         ({PR_URL + MARK}, [], None, []))
        said = json.dumps(self.calls(), ensure_ascii=False)
        for text in ("marker-", "選択肢", "Notion", fake_codex.DATA_SOURCE_ID):
            self.assertNotIn(text, said)

    def test_once_they_are_right_the_page_is_written_and_linked(self):
        self.ack()
        self.mend_columns()
        self.wait_is_over()
        self.ends(14)
        self.assertEqual((len(self.pages()), self.state_file("columns.json")), (1, None))
        self.ends(1)
        self.assertEqual(self.links()[-1], self.page_link())

    def test_without_a_report_that_is_due_the_record_goes_away_too(self):
        self.edit_state("reports.json", lambda reports: reports.clear())
        self.mend_columns()
        self.wait_is_over()
        self.ends(14)
        self.assertIsNone(self.state_file("columns.json"))

    def test_without_commit_statuses(self):
        self.configure(report_to="notion", publish_commit_status="false", notion={
            "link_name": "Work", "data_source": f"collection://{fake_codex.DATA_SOURCE_ID}"})
        self.ends(14)
        self.assertEqual(self.wakes(), 0)
        self.ack()
        self.assertEqual(self.wakes(), 1)

    def test_a_run_with_work_goes_on_and_a_later_one_tells(self):
        self.set_prs(pr_node(1, sha=SHA1, checks=[PASSED], mergeable="CONFLICTING"))
        self.assertEqual(self.precheck().returncode, 0)
        r = self.precheck()
        self.assertEqual(r.returncode, 1)
        self.assertIn("busy", r.stdout)
        self.route_all()
        self.ends(0)  # the PR waits for its worker
        self.state_py("next")
        self.ends(14)
        self.assertEqual(self.wakes(), 0)

    def test_another_stop_in_between_does_not_make_the_owner_hear_it_twice(self):
        self.ack()
        self.write_fixture({**self.fx, "fail": {"exit": 1, "stderr": "down"}})
        self.assertEqual(self.wakes(), 0)
        self.assertEqual(self.state_file("stop.json")["code"], 12)
        self.write_fixture({k: v for k, v in self.fx.items() if k != "fail"})
        self.assertEqual(self.wakes(), 1)
        self.ends(14)
        self.assertIsNone(self.state_file("stop.json"))

    def test_a_refused_status_that_was_told_does_not_hide_them(self):
        os.remove(os.path.join(self.state, "columns.json"))
        self.set_prs(pr_node(1, sha=SHA1, checks=[PASSED]), refuse_statuses={REPO: "gh: Forbidden (HTTP 403)"})
        self.ends(13)
        self.state_py("ack-stop", self.state_file("stop.json")["since"], "7")
        self.ends(13)
        self.assertEqual(self.wakes(), 0)
        self.ack()
        self.assertEqual(self.wakes(), 1)

    def test_recheck_columns_tells_again_of_what_is_still_wrong(self):
        self.ack()
        self.state_py("recheck-columns")
        self.ends(1)
        self.assertEqual(self.wakes(), 0)
        self.mend_columns()
        self.state_py("recheck-columns")
        self.assertEqual(self.wakes(), 1)
        self.assertEqual((len(self.pages()), self.state_file("columns.json")), (1, None))

    def test_an_ack_of_older_problems_changes_nothing(self):
        self.ack()
        since = "2026-01-01T00:00:00+00:00"
        self.edit_state("columns.json", lambda columns: columns.update(since=since))
        self.break_columns(リポジトリ="number")
        self.wait_is_over()
        self.ends(14)
        found = self.state_file("columns.json")
        self.assertEqual((len(found["problems"]), found["reported"]), (5, False))
        r = self.state_py("ack-columns", since, "7", code=1)
        self.assertIn(f"columns.json is about other problems, since {found['since']}: ", r.stderr)
        self.assertEqual(self.state_file("columns.json"), found)

    def test_they_are_forgotten_once_the_reports_go_elsewhere(self):
        columns = self.state_file("columns.json")
        for to, notion in (("none", {}), ("notion", {"data_source": f"{'0' * 8}-0000-4000-8000-{'0' * 12}"})):
            with self.subTest(to=to):
                self.write_json(os.path.join(self.state, "columns.json"), columns)
                self.report_to(to, **notion)
                self.ends(1)
                self.assertIsNone(self.state_file("columns.json"))


class TheLinkOnceThePullRequestIsClosed(ReportHome):
    """The page of a report comes after the status, and the PR may be closed in between."""

    def setUp(self):
        super().setUp()
        self.two_findings()
        self.ask_and_decline()
        self.tick()
        self.assertEqual((self.links(), len(self.pages())), ([PR_URL + MARK], 1))
        self.written = len(self.statuses())

    def statuses(self):
        return [json.loads(c["stdin"]) for c in self.calls() if "POST" in c["full_argv"]]

    def test_it_opens_the_page_and_nothing_else_of_it_changes(self):
        self.write_fixture({**self.on_github(), "prs": [], "closed": self.on_github()["prs"]})
        for _ in range(2):
            self.tick()
        self.assertEqual(self.statuses()[self.written:], [{**self.statuses()[self.written - 1], "target_url": self.page_link()}])

    def test_a_pr_that_the_search_only_misses_keeps_its_status(self):
        self.write_fixture({**self.on_github(), "omit": [f"{REPO}#1"], "states": {f"{REPO}#1": "OPEN"}})
        self.tick()
        self.assertEqual(self.statuses()[self.written:], [])
        self.write_fixture({**self.on_github(), "omit": []})
        self.tick()
        self.assertEqual([s["target_url"] for s in self.statuses()[self.written:]], [self.page_link()])

    def on_github(self):
        with open(self.fixture, encoding="utf-8") as f:
            return json.load(f)


class NoReportIsLost(ReportHome):
    def test_when_the_command_dies_before_any_of_its_writes(self):
        self.two_findings()
        path = self.write_json("round.json", {"questions": [], "records": [record(CRASH), record(SPLIT)]})
        made = 0
        for n in range(1, 20):
            for name in ("reports.json", "verifier-triage.jsonl"):
                if os.path.exists(os.path.join(self.state, name)):
                    os.remove(os.path.join(self.state, name))
            r = subprocess.run([sys.executable, os.path.join(base.HERE, "die_before.py"), str(n), "state.py", "--home", self.home,
                                "record-round", "--repo", REPO, "--pr", "1", "--target-sha", SHA1, "--input-file", path],
                               capture_output=True, text=True, env=self.script_env(), timeout=60)
            with self.subTest(before_write=n):
                self.assertIn(r.returncode, (0, 99), r.stderr)
                if self.triage():
                    made += 1
                    self.assertTrue(self.entry(PUSHED)["due"])
            if r.returncode == 0:
                break
        self.assertGreater(made, 1)

    def test_when_a_sender_reads_while_the_command_writes(self):
        self.two_findings()
        path = self.write_json("round.json", {"questions": [], "records": [record(CRASH), record(SPLIT, reason=REASON)]})
        script = [os.path.join(base.SCRIPTS, "state.py"), "--home", self.home, "record-round", "--repo", REPO, "--pr", "1",
                  "--target-sha", SHA1, "--input-file", path]
        ended = races.race(self, script, "verifier-triage.jsonl",
                           [os.path.join(base.SCRIPTS, "send_reports.py"), "--home", self.home], env=self.script_env())
        self.assertEqual([r.returncode for r in ended], [0, 0], ended)
        [(sha, _, _, content)] = self.pages()
        self.assertEqual(sha, PUSHED)
        self.assertIn(REASON, content)


if __name__ == "__main__":
    unittest.main()
