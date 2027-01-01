"""Where the reports of moody-blues go with each report_to, and that nothing of one reaches GitHub in a public repository.

The scripts run against tests/fake_gh.py and orca/lib/tests/fake_codex.py. A precheck starts the real send_reports.py as a
process of its own, and settle waits for it. Notion answers that process only after the precheck has ended, so that what the
precheck reads last does not depend on which of the two is faster.
"""
import contextlib
import datetime
import json
import os
import re
import subprocess
import sys
import time
import unittest

from test_moody_blues import (HERE, REPO, SCRIPTS, SHA1, SHA2, SHA3, artifact_store, make_artifact, make_finding, make_past,
                              make_spec, pr_node)
from test_refusals import CONFIG, KEY, ScriptCase
import commit_status
import report_queue
import state_files

sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "lib", "tests"))
import fake_codex
import fake_pr_reads
import races

SECRET = "ZQXSECRET"
CREATE = fake_codex.CREATE
PR_URL = f"https://github.com/{REPO}/pull/1"
FAILED = ("failure", "マージを止める指摘が 1 件あります")
STATUS = "publish_commit_status: true\n"
TO_NOTION = f"report_to: notion\nnotion:\n  link_name: Work\n  data_source: collection://{fake_codex.DATA_SOURCE_ID}\n"


def secret_finding(**more):
    return make_finding(**{key: f"{SECRET} {key}" for key in ("summary", "situation", "impact", "cause", "proposed_fix",
                                                             "failure_path")}, **more)


class ReportCase(ScriptCase):
    def setUp(self):
        super().setUp()
        self.notion = fake_codex.FakeNotion(self.home)
        self.sender = f"send_reports.py --home {self.home}"
        self.addCleanup(self.stop_sender)
        self.report_to(TO_NOTION)
        self.seed_seen()

    def report_to(self, text):
        self.write_config(CONFIG + STATUS + text)

    def run_script(self, name, *args, extra_env=None, **kwargs):
        with self.notion.held() if "precheck" in name else contextlib.nullcontext():
            return super().run_script(name, *args, extra_env={**self.notion.env, **(extra_env or {})}, **kwargs)

    def sender_runs(self):
        return subprocess.run(["pgrep", "-f", self.sender], stdout=subprocess.DEVNULL).returncode == 0

    def stop_sender(self):
        subprocess.run(["pkill", "-f", self.sender])
        self.settle()

    def settle(self):
        """Waits until the sender that a precheck started has ended."""
        stop_at = time.monotonic() + 100
        while self.sender_runs():
            self.assertLess(time.monotonic(), stop_at, "the sender did not end")
            time.sleep(0.05)

    def precheck(self, *args, code=1, **kwargs):
        r = self.run_script("precheck.py", *args, **kwargs)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r

    def write(self, *args, **artifact):
        r = self.run_script("state.py", "write-artifact", *args,
                            stdin_text=json.dumps(make_artifact(**{"pr_number": 1, **artifact})))
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def reports(self):
        return state_files.read_json(os.path.join(self.home, "state", "moody-blues", "reports.json")) or {}

    def ten_minutes_pass(self):
        """Until then a report whose last write failed is not tried again (report_queue.ready)."""
        reports = self.reports()
        for entry in reports.values():
            if entry["tried_at"]:
                tried_at = datetime.datetime.fromisoformat(entry["tried_at"]) - datetime.timedelta(minutes=10)
                entry["tried_at"] = tried_at.isoformat()
        self.write_state("reports.json", json.dumps(reports))

    def calls(self):
        """Every call of gh, with what it was given on stdin."""
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    def puts(self):
        return [call for call in self.calls() if "PUT" in call["argv"]]

    def status(self, number=1):
        """((state, description), link) of the commit status of the PR on GitHub."""
        node = next(n for n in fake_pr_reads.nodes(self.on_github()) if n["number"] == number)
        [status] = [c for c in node["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"]
                    if c.get("context") == "moody-blues"]
        link, _, _ = status["targetUrl"].partition(commit_status.MARKER)
        return (status["state"].lower(), status["description"]), link

    def on_github(self):
        with open(self.fixture, encoding="utf-8") as f:
            return json.load(f)

    def page_link(self, index=0):
        return f"https://app.notion.com/p/{self.notion.pages[index]['id']}"


class NothingOfAReportLeaks(ReportCase):
    """Every way a report is made: a worker's result, a result carried over, and each run that sends them again."""

    def live(self, *, codes=(1, 1, 1), env=None, **github):
        """Verifies PR 1 with a finding and PR 2 with none, takes the result of PR 2 over to a new head, and sends again
        after Notion works again."""
        base = {"viewer": "alice", "repos": [REPO], **github}
        self.write_fixture({**base, "prs": []})
        running = {"state": "running", "run": "r", "head_sha": SHA2, "base_sha": "base1111111", "url": "u", "item": None,
                   "dispatch": None, "failures": 0, "started_at": state_files.now_iso()}
        self.write_state("workers.json", json.dumps({f"{REPO}#2": running}))
        said = [self.write(findings=[secret_finding()]),
                self.write("--run", "r", pr_number=2, target_sha=SHA2, production_impact=f"{SECRET} impact",
                           spec=make_spec(purpose=f"{SECRET} purpose"))]
        moved = pr_node(2, sha=SHA3, files=["a.py"])
        moved["baseRef"]["target"]["oid"] = "base2222222"
        diff = "diff --git a/a.py b/a.py\n+one\n"
        self.write_fixture({**base, "prs": [pr_node(1), moved], "ancestors": {SHA3: [SHA2]}, "diffs": {
            f"base1111111...{SHA2}": diff, f"base2222222...{SHA3}": diff}})
        for run, code in enumerate(codes):
            if run == 2:
                self.notion.no_trouble()
                self.ten_minutes_pass()
                env = None
            self.precheck(code=code, extra_env=env)
            self.settle()
        return said

    def carried_over(self):
        return os.path.exists(os.path.join(self.home, "state", "verifications", artifact_store.artifact_filename(REPO, 2, SHA3)))

    def assert_no_leak(self):
        self.assertEqual(self.puts(), [])
        log = json.dumps(self.calls())
        self.assertIn("/statuses/", log)
        self.assertNotIn(SECRET, log)

    def test_the_report_is_on_a_private_pull_request_with_github(self):
        """Without this one, the others would pass on a log that never has a report."""
        self.report_to("report_to: github\n")
        said = self.live()
        self.assertEqual([artifact["pr_artifact_published"] for artifact in said], [True, True])
        self.assertTrue(self.carried_over())
        self.assertEqual([re.search(r"pulls/\d+", call["argv"][3])[0] for call in self.puts()],
                         ["pulls/1", "pulls/2", "pulls/2"])
        for call in self.puts():
            self.assertIn(SECRET, call["stdin"])
        self.assertEqual((self.notion.starts, self.reports()), ([], {}))

    def test_github_with_a_public_repository_stops(self):
        self.report_to("report_to: github\n")
        said = self.live(codes=(10, 10, 10), visibility={REPO: "PUBLIC"})
        self.assertEqual([artifact["pr_artifact_published"] for artifact in said], [False, False])
        self.assertFalse(self.carried_over())
        stop = state_files.read_json(os.path.join(self.home, "state", "moody-blues", "stop.json"))
        self.assertEqual((stop["kind"], stop["message"]), (
            "config", f"report_to: github would show the reports to everybody, because these repositories are public: {REPO}; "
                      "set report_to to notion or none"))
        self.assertEqual((self.status(1), self.status(2)[0]), (
            (FAILED, PR_URL), ("error", "検証を始められません。Bot の設定を確認してください")))
        self.assert_no_leak()

    def test_github_when_the_visibility_cannot_be_read(self):
        self.report_to("report_to: github\n")
        self.live(fail_visibility={"exit": 1, "stderr": "HTTP 502"})
        self.assertTrue(self.carried_over())
        self.assert_no_leak()

    def test_none(self):
        self.report_to("report_to: none\n")
        self.live(visibility={REPO: "PUBLIC"})
        self.assertTrue(self.carried_over())
        self.assert_no_leak()
        self.assertEqual((self.notion.starts, self.reports()), ([], {}))
        self.assertFalse(any("visibility" in arg for call in self.calls() for arg in call["argv"]))

    def in_notion(self, how=None, **live):
        if how:
            self.notion.trouble(CREATE, how)
        self.live(visibility={REPO: "PUBLIC"}, fail_visibility={"exit": 1, "stderr": "HTTP 502"}, **live)
        self.assertTrue(self.carried_over())
        self.assert_no_leak()
        self.assertEqual(sorted((p["properties"]["PR の URL"][-1], p["properties"]["コミット"], p["properties"]["結果"])
                                for p in self.notion.pages), [("1", SHA1, "不合格"), ("2", SHA2, "合格"), ("2", SHA3, "合格")])
        for page in self.notion.pages:
            self.assertIn(SECRET, page["content"])

    def test_notion(self):
        self.in_notion()

    def test_notion_when_it_refuses(self):
        self.in_notion("refuse")

    def test_notion_when_it_dies_after_the_write(self):
        self.in_notion("die")

    def test_notion_without_codex(self):
        self.in_notion(env={"CODEX_BIN": "/nonexistent/codex"})


class TheOriginalOfAReviewStaysHere(ReportCase):
    """What a read-only review ended with goes nowhere, while the finding saved from it goes where report_to says."""
    ORIGINAL = "ZQXORIGINAL"

    def verify(self, **github):
        self.write_fixture({"viewer": "alice", "repos": [REPO], "prs": [pr_node(1)], **github})
        r = self.run_script("state.py", "write-original", REPO, "1", SHA1, "codex-review",
                            stdin_text=json.dumps({"findings": [{"title": self.ORIGINAL, "priority": 1}]}))
        self.assertEqual(r.returncode, 0, r.stderr)
        finding = secret_finding(skill="codex-review", original_severity="P1")
        del finding["severity"]
        self.write(skills_run=["codex-review"], findings=[finding])
        for _ in range(2):
            self.precheck()
            self.settle()
        self.assertEqual(self.status()[0], FAILED)
        self.assertNotIn(self.ORIGINAL, json.dumps(self.calls()))

    def test_notion_has_the_finding_only(self):
        self.verify(visibility={REPO: "PUBLIC"})
        self.assertNotIn(SECRET, json.dumps(self.calls()))
        told = json.dumps(self.notion.calls)
        self.assertIn(SECRET, told)
        self.assertNotIn(self.ORIGINAL, told)

    def test_a_private_pull_request_has_the_finding_only(self):
        self.report_to("report_to: github\n")
        self.verify()
        self.assertEqual(len(self.puts()), 1)
        self.assertIn(SECRET, self.puts()[0]["stdin"])


class TheLinkOfTheStatus(ReportCase):
    def setUp(self):
        super().setUp()
        self.github(pr_node(1))
        self.write(findings=[secret_finding()])

    def test_it_is_the_pull_request_until_the_page_is_there(self):
        self.precheck()
        self.assertEqual(self.status(), (FAILED, PR_URL))
        self.settle()
        self.precheck()
        self.assertEqual(self.status(), (FAILED, self.page_link()))
        self.precheck()
        self.assertEqual(len([c for c in self.calls() if "POST" in c["argv"]]), 2)
        self.assertEqual(len(self.notion.starts), 1)

    def test_a_pull_request_that_was_closed_opens_its_page_again(self):
        for prs in ([pr_node(1)], [], [pr_node(1)]):
            self.github(*prs)
            self.precheck()
            self.settle()
        self.assertEqual(self.status(), (FAILED, self.page_link()))

    def test_a_failure_keeps_the_pull_request_and_is_named_and_tried_again(self):
        self.notion.trouble(CREATE, "refuse")
        for _ in range(2):
            self.ten_minutes_pass()
            r = self.precheck()
            self.settle()
            self.assertEqual(self.status(), (FAILED, PR_URL))
        self.assertIn(f"warning: the report of {KEY}@{SHA1} is not in Notion and is tried again: ", r.stderr)
        self.assertIn("Notion refuses this", r.stderr)
        self.assertEqual(len([tool for tool, _ in self.notion.calls if tool == CREATE]), 2)
        self.notion.no_trouble()
        self.ten_minutes_pass()
        self.precheck()
        self.settle()
        self.assertNotIn("warning", self.precheck().stderr)
        self.assertEqual(self.status(), (FAILED, self.page_link()))

    def test_a_lost_answer_leaves_one_page(self):
        self.notion.trouble(CREATE, "die")
        self.precheck()
        self.settle()
        self.assertEqual((len(self.notion.pages), self.status()), (1, (FAILED, PR_URL)))
        self.notion.no_trouble()
        self.ten_minutes_pass()
        for _ in range(2):
            self.precheck()
            self.settle()
        self.assertEqual((len(self.notion.pages), self.status()), (1, (FAILED, self.page_link())))

    def test_the_precheck_does_not_wait_for_notion(self):
        self.notion.trouble("initialize", "hang")
        self.precheck()
        self.assertTrue(self.sender_runs())
        self.assertEqual(self.status(), (FAILED, PR_URL))
        while not self.notion.starts:  # the sender has the lock from before that
            self.assertTrue(self.sender_runs())
            time.sleep(0.05)
        second = self.run_script("send_reports.py")
        self.assertEqual(second.returncode, 1)
        self.assertIn("reports.lock", second.stderr)
        self.assertEqual(len(self.notion.starts), 1)
        self.precheck()

    def test_a_dry_run_sends_nothing(self):
        self.precheck("--dry-run")
        self.assertFalse(self.sender_runs())
        self.assertEqual((self.notion.starts, len(self.reports())), ([], 1))

    def test_a_page_counts_only_while_reports_go_to_notion(self):
        self.run_script("send_reports.py")
        self.report_to("report_to: none\n")
        self.precheck()
        self.assertEqual(self.status(), (FAILED, PR_URL))


class TheLinkOnceThePullRequestIsClosed(ReportCase):
    """PR 1 passes, and is merged on its status before the page of its report is there."""
    PASSED = ("success", "マージを止める指摘はありません")

    def setUp(self):
        super().setUp()
        self.github(pr_node(1))
        self.write()
        self.precheck()
        self.settle()
        self.assertEqual((self.status(), len(self.notion.pages)), ((self.PASSED, PR_URL), 1))

    def merge(self, **more):
        fx = self.on_github()
        self.write_fixture({**fx, "prs": [], "closed": fake_pr_reads.nodes(fx), **more})
        self.before = len(self.calls())

    def asked(self):
        """The endpoints of the calls about one commit or PR since the merge, a write as POST."""
        found = [call["argv"] for call in self.calls()[self.before:]]
        return [("POST " if "POST" in argv else "") + next(a for a in argv if a.startswith("/repos/"))
                for argv in found if any(a.startswith("/repos/") for a in argv)]

    def test_it_opens_the_page_and_nothing_else_of_it_changes(self):
        self.merge()
        self.precheck()
        self.assertEqual(self.status(), (self.PASSED, self.page_link()))
        self.assertEqual(self.asked(), [f"/repos/{REPO}/commits/{SHA1}/status?per_page=100", f"/repos/{REPO}/pulls/1",
                                        f"POST /repos/{REPO}/statuses/{SHA1}"])
        self.before = len(self.calls())
        self.precheck()
        self.assertEqual(self.asked(), [])

    def test_a_failure_is_made_good_by_the_next_run_and_a_refusal_is_not_asked_again(self):
        for answer, tries in (("gh: Server Error (HTTP 502)", 2), ("gh: Not Found (HTTP 404)", 1)):
            with self.subTest(answer=answer):
                self.merge(refuse_statuses={REPO: answer})
                r = self.precheck()
                self.assertIn(answer, r.stderr)
                self.precheck()
                self.assertEqual((sum("POST" in call for call in self.asked()), self.status()[1]), (tries, PR_URL))

    def test_nothing_is_asked_without_the_status_or_the_pages(self):
        for text in (TO_NOTION, STATUS + "report_to: none\n"):
            with self.subTest(text=text):
                self.merge()
                self.write_config(CONFIG + text)
                self.precheck()
                self.assertEqual((self.asked(), self.status()[1]), ([], PR_URL))
                self.write_fixture({**self.on_github(), "prs": self.on_github()["closed"], "closed": []})

    def test_a_dry_run_writes_nothing(self):
        self.merge()
        self.precheck("--dry-run")
        self.assertEqual((self.asked(), self.status()[1]), ([], PR_URL))


class TheOwnerHearsOfWrongColumns(ReportCase):
    """The column for the result is a text, and the select for the kind lacks an option."""
    TOLD = ("- 列「種類」に選択肢「検証」がありません。足してください。\n"
            "- 列「結果」の種類が「テキスト」です。「セレクト」に変え、選択肢に「合格」「不合格」を入れてください。\n")

    def setUp(self):
        super().setUp()
        self.github(pr_node(1))
        self.write(findings=[secret_finding()])
        self.break_columns()
        self.precheck()
        self.settle()

    def break_columns(self, **more):
        self.notion.change(columns={**fake_codex.COLUMNS, "結果": "text", **more},
                           options={**fake_codex.OPTIONS, "種類": ["判断"]})

    def mend_columns(self):
        self.notion.change(columns=fake_codex.COLUMNS, options=fake_codex.OPTIONS)

    def state(self, name):
        return state_files.read_json(os.path.join(self.home, "state", "moody-blues", name))

    def wait_is_over(self):
        """The columns are looked at again only 10 minutes after the last time."""
        columns = self.state("columns.json")
        checked_at = datetime.datetime.fromisoformat(columns["checked_at"]) - datetime.timedelta(minutes=10)
        self.write_state("columns.json", json.dumps({**columns, "checked_at": checked_at.isoformat()}))

    def wakes(self):
        """The exit code of the Automation's precheck: 0 wakes the agent."""
        r = self.run_script("automation-precheck.sh")
        self.settle()
        return r.returncode

    def ack(self):
        r = self.run_script("state.py", "ack-columns", self.state("columns.json")["since"], "7")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_once_and_the_status_is_written_all_the_same(self):
        r = self.precheck(code=14)
        self.assertIn("columns (14): moody-blues のレポートを Notion に書けません。", r.stdout)
        self.assertIn(self.TOLD, r.stdout)
        self.assertIn("warning: no report is written to Notion until its columns are right: ", r.stderr)
        self.assertEqual(self.wakes(), 0)
        self.assertIn(self.TOLD, self.state("columns.json")["message"])
        self.assertIn("config/automations/moody-blues.yaml", self.state("columns.json")["message"])
        self.ack()
        self.assertEqual([self.wakes(), self.wakes()], [1, 1])
        self.precheck(code=14)
        self.settle()

        self.assertEqual((self.status(), self.notion.pages, self.state("stop.json")), ((FAILED, PR_URL), [], None))
        log = json.dumps(self.calls(), ensure_ascii=False)
        for text in (SECRET, "選択肢", "Notion", fake_codex.DATA_SOURCE_ID):
            self.assertNotIn(text, log)

    def test_once_they_are_right_the_page_is_written_and_linked(self):
        self.ack()
        self.mend_columns()
        self.wait_is_over()
        self.precheck(code=14)
        self.settle()
        self.assertIsNone(self.state("columns.json"))
        self.precheck(code=1)
        self.assertEqual(self.status(), (FAILED, self.page_link()))

    def test_without_a_report_that_is_due_the_record_goes_away_too(self):
        self.write_state("reports.json", "{}")
        self.mend_columns()
        self.wait_is_over()
        self.precheck(code=14)
        self.settle()
        self.assertEqual((self.state("columns.json"), self.notion.pages), (None, []))

    def test_without_commit_statuses(self):
        self.write_config(CONFIG + TO_NOTION)
        self.precheck(code=14)
        self.assertEqual(self.wakes(), 0)
        self.ack()
        self.assertEqual(self.wakes(), 1)

    def test_a_run_with_work_goes_on_and_a_later_one_tells(self):
        self.github(pr_node(1), pr_node(2, sha=SHA2))
        self.assertEqual([pr["number"] for pr in json.loads(self.precheck(code=0).stdout)["prs"]], [2])
        self.assertIn("busy", self.precheck(code=1).stdout)
        os.remove(os.path.join(self.home, "state", "moody-blues", "pending.json"))
        self.github(pr_node(1))
        self.precheck(code=14)
        self.assertEqual(self.wakes(), 0)

    def test_another_stop_in_between_does_not_make_the_owner_hear_it_twice(self):
        self.ack()
        self.github(pr_node(1), fail={"exit": 1, "stderr": "down"})
        self.assertEqual(self.wakes(), 0)
        self.assertEqual(self.state("stop.json")["code"], 12)
        self.github(pr_node(1))
        self.assertEqual(self.wakes(), 1)
        self.precheck(code=14)
        self.assertIsNone(self.state("stop.json"))

    def test_a_refused_status_that_was_told_does_not_hide_them(self):
        os.remove(os.path.join(self.home, "state", "moody-blues", "columns.json"))
        self.github(pr_node(1), refuse_statuses={REPO: "gh: Forbidden (HTTP 403)"})
        self.precheck(code=13)
        self.settle()
        self.assertEqual(self.run_script("state.py", "ack-stop", self.state("stop.json")["since"], "7").returncode, 0)
        self.precheck(code=13)
        self.assertEqual(self.wakes(), 0)
        self.ack()
        self.assertEqual(self.wakes(), 1)

    def test_recheck_columns_tells_again_of_what_is_still_wrong(self):
        self.ack()
        self.assertEqual(self.run_script("state.py", "recheck-columns").returncode, 0)
        self.precheck(code=1)
        self.settle()
        self.assertEqual(self.wakes(), 0)
        self.mend_columns()
        self.assertEqual(self.run_script("state.py", "recheck-columns").returncode, 0)
        self.assertEqual(self.wakes(), 1)
        self.assertEqual((len(self.notion.pages), self.state("columns.json")), (1, None))

    def test_an_ack_of_older_problems_changes_nothing(self):
        self.ack()
        since = "2026-01-01T00:00:00+00:00"
        self.write_state("columns.json", json.dumps({**self.state("columns.json"), "since": since}))
        self.break_columns(コミット="number")
        self.wait_is_over()
        self.precheck(code=14)
        self.settle()
        found = self.state("columns.json")
        self.assertEqual((len(found["problems"]), found["reported"]), (3, False))
        r = self.run_script("state.py", "ack-columns", since, "7")
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"columns.json is about other problems, since {found['since']}: ", r.stderr)
        self.assertEqual(self.state("columns.json"), found)

    def test_they_are_forgotten_once_the_reports_go_elsewhere(self):
        columns = self.state("columns.json")
        for text in ("report_to: none\n", TO_NOTION.replace(fake_codex.DATA_SOURCE_ID, f"{'0' * 8}-0000-4000-8000-{'0' * 12}")):
            with self.subTest(text=text):
                self.write_state("columns.json", json.dumps(columns))
                self.report_to(text)
                self.precheck("--dry-run", code=1)
                self.assertEqual(self.state("columns.json"), columns)
                self.precheck(code=1)
                self.assertIsNone(self.state("columns.json"))
                self.settle()

    def test_a_dry_run_changes_nothing(self):
        self.wait_is_over()
        before, calls = self.state("columns.json"), len(self.notion.calls)
        self.precheck("--dry-run", code=14)
        self.assertFalse(self.sender_runs())
        self.assertEqual((self.state("columns.json"), len(self.notion.calls)), (before, calls))


class ThePages(ReportCase):
    def test_a_page_sent_late_tells_only_of_the_runs_up_to_its_commit(self):
        self.write(findings=[make_finding(summary="First")])
        self.write(target_sha=SHA2, findings=[make_finding(summary="Second", severity="suggestion")], past_findings=[
            make_past("F1", status="remains", checked_by="verifier", status_note="It still stops")])
        self.write(target_sha=SHA3, past_findings=[
            make_past(i, status="resolved", checked_by="verifier", status_note="It is gone") for i in ("F1", "F2")])
        self.assertEqual(self.run_script("send_reports.py").returncode, 0)
        first, second, third = self.notion.pages
        self.assertEqual([(p["properties"]["タイトル"], p["properties"]["種類"], p["properties"]["結果"],
                           p["properties"]["マージを止める指摘"]) for p in (first, second, third)],
                         [("#1 Accept empty lines", "検証", "不合格", 1), ("#1 Accept empty lines", "検証", "不合格", 1),
                          ("#1 Accept empty lines", "検証", "合格", 0)])
        self.assertIn("First", first["content"])
        for later in (SHA2[:12], SHA3[:12], "Second"):
            self.assertNotIn(later, first["content"])
        self.assertIn("Second", second["content"])
        self.assertNotIn(SHA3[:12], second["content"])
        for sha in (SHA1, SHA2, SHA3):
            self.assertIn(sha[:12], third["content"])

    def test_the_page_says_the_same_result_in_its_column_and_its_first_line(self):
        merge = {"skills_run": [], "review_mode": "incremental"}
        unchecked = make_past("F1", status="not_checked", checked_by=None, status_note=None)
        self.write(findings=[make_finding()])
        self.write(target_sha=SHA2, previous_sha=SHA1, past_findings=[unchecked], **merge)
        self.write(target_sha=SHA3, past_findings=[
            make_past("F1", status="resolved", checked_by="verifier", status_note="It is gone")])
        self.write(target_sha="4" * 14, previous_sha=SHA3, past_findings=[unchecked], **merge)
        self.assertEqual(self.run_script("send_reports.py").returncode, 0)
        self.assertEqual([(p["properties"]["結果"], p["properties"]["マージを止める指摘"],
                           re.search(r"結果: (.*?)。", p["content"])[1]) for p in self.notion.pages],
                         [("不合格", 1, "不合格"), ("不合格", 1, "不合格"), ("合格", 0, "合格"), ("合格", 0, "合格")])
        # The table keeps the verdict of each run alone.
        self.assertRegex(self.notion.pages[1]["content"], rf"{SHA2[:12]}.*なし（base の取り込みだけ）.*合格")
        self.assertNotRegex(self.notion.pages[1]["content"], rf"{SHA2[:12]}.*不合格")

    def test_the_first_line_counts_a_finding_that_was_solved_apart_from_the_column(self):
        self.write(findings=[make_finding(summary="First"), make_finding(summary="Second")])
        self.write(target_sha=SHA2, past_findings=[
            make_past("F1", status="resolved", checked_by="verifier", status_note="It is gone"),
            make_past("F2", status="remains", checked_by="verifier", status_note="It still stops")])
        self.write(target_sha=SHA3, previous_sha=SHA2, skills_run=[], review_mode="incremental", past_findings=[
            make_past(i, status="not_checked", checked_by=None, status_note=None) for i in ("F1", "F2")])
        self.assertEqual(self.run_script("send_reports.py").returncode, 0)
        page = self.notion.pages[2]
        self.assertEqual((page["properties"]["結果"], page["properties"]["マージを止める指摘"]), ("不合格", 1))
        self.assertIn("結果: 不合格。マージを止める過去の指摘 1 件（指摘2）を、今回は確かめていない。"
                      "マージを止める過去の指摘 1 件（指摘1）を、今回は確かめていない（前に確かめたときは直っていた）。",
                      page["content"])

    def test_a_report_without_an_artifact_is_dropped(self):
        self.write_state("reports.json", json.dumps(report_queue.add({}, report_queue.key_of(REPO, 1, SHA1))))
        self.assertEqual(self.run_script("send_reports.py").returncode, 0)
        self.assertEqual((self.reports(), self.notion.starts), ({}, []))

    def test_a_report_saved_while_the_config_is_broken_gets_its_page_once_it_is_mended(self):
        for number, broken in enumerate((TO_NOTION + "unknown: true\n", "publish_pr_artifact: true\n", "report_to: [\n"), 1):
            with self.subTest(broken):
                self.github(pr_node(number))
                self.report_to(broken)
                self.write(pr_number=number, findings=[secret_finding()])
                self.precheck(code=10)
                self.assertFalse(self.sender_runs())
                self.report_to(TO_NOTION)
                self.precheck()
                self.settle()
                self.precheck()
                self.assertEqual([p["properties"]["PR の URL"][-1] for p in self.notion.pages[number - 1:]], [str(number)])
                self.assertEqual(self.status(number), (FAILED, self.page_link(number - 1)))

    def test_a_report_saved_while_the_config_is_broken_goes_nowhere_when_reports_go_nowhere(self):
        self.github(pr_node(1))
        self.report_to("report_to: none\nunknown: true\n")
        self.write(findings=[secret_finding()])
        self.report_to("report_to: none\n")
        self.precheck()
        self.assertFalse(self.sender_runs())
        self.assertEqual((self.notion.starts, self.puts(), self.status()), ([], [], (FAILED, PR_URL)))

    def test_a_sender_that_runs_while_the_artifact_is_saved_does_not_lose_the_report(self):
        env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ["PATH"], **self.notion.env)
        write, send = races.race(
            self, [os.path.join(SCRIPTS, "state.py"), "--home", self.home, "write-artifact",
                   {"stdin": json.dumps(make_artifact(pr_number=1))}],
            artifact_store.artifact_filename(REPO, 1, SHA1), [os.path.join(SCRIPTS, "send_reports.py"), "--home", self.home],
            env=env)
        self.assertEqual((write.returncode, send.returncode), (0, 0), write.stderr + send.stderr)
        self.assertEqual(len(self.notion.pages), 1)


if __name__ == "__main__":
    unittest.main()
