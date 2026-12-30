"""Tests for orca/lib/report_pages.py against a fake codex app-server (fake_codex.py)."""
import dataclasses
import os
import re
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import fake_codex  # noqa: E402
import report_pages  # noqa: E402
import test_verification_text as reports  # noqa: E402
from codex_connector import AppServer, ConnectorError, ToolError  # noqa: E402
from notion_codex import CREATE_PAGES, QUERY, UPDATE_PAGE, Failure, Refused, page_url  # noqa: E402
from report_pages import Report, ReportPages, notion_markdown  # noqa: E402
from verification_text import render_verification_report, render_verification_triage  # noqa: E402

SHA = "a" * 40
REPO = "example-org/example-app"
REPORT = Report(REPO, 7, SHA, "検証", "#7 空の行を飛ばす", "不合格", 2, "# 検証レポート\n\n本文\n")
# What starts a tag, in GitHub's Markdown or in Notion's. <https://...> is a link.
TAG = re.compile(r"<(?!https?://)[A-Za-z/!?]|<\s*(?:page|database|data-source)\b")


class ReportPagesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="report-pages.")
        self.addCleanup(tmp.cleanup)
        self.notion = fake_codex.FakeNotion(tmp.name)

    def put(self, report, link_name="work", timeout=60):
        """Puts the report as a new process would."""
        env = {**os.environ, **self.notion.env}
        with mock.patch.dict(os.environ, env), AppServer(timeout=timeout) as server:
            return ReportPages(server, link_name, fake_codex.DATA_SOURCE_ID).put(report)

    def tools(self):
        return [tool for tool, _ in self.notion.calls]

    def test_what_arrives_on_a_new_page(self):
        page_id = self.put(dataclasses.replace(REPORT, sha=SHA.upper()))
        self.assertEqual(self.notion.pages, [{"id": page_id, "content": "# 検証レポート\n\n本文\n", "properties": {
            "タイトル": "#7 空の行を飛ばす", "リポジトリ": REPO,
            "PR の URL": f"https://github.com/{REPO}/pull/7", "コミット": SHA, "種類": "検証", "結果": "不合格",
            "マージを止める指摘": 2}}])
        self.assertRegex(page_id, r"^[0-9a-f]{32}$")
        self.assertEqual(page_url(page_id), f"https://app.notion.com/p/{page_id}")
        self.assertEqual(self.tools(), [QUERY, CREATE_PAGES])
        self.assertIs(self.notion.calls[1][1]["allow_async"], False)

    def test_the_same_report_again_updates_its_page(self):
        page_id = self.put(REPORT)
        again = dataclasses.replace(REPORT, title="#7 別の題", result="合格", blocking=0, markdown="# 新しい本文\n")
        self.assertEqual(self.put(again), page_id)
        [page] = self.notion.pages
        self.assertEqual((page["properties"], page["content"]), (again.properties(), "# 新しい本文\n"))
        self.assertEqual(set(self.tools()), {QUERY, CREATE_PAGES, UPDATE_PAGE})

    def test_another_pr_commit_or_kind_gets_its_own_page(self):
        others = [dataclasses.replace(REPORT, **change) for change in (
            {}, {"number": 70}, {"repo": "example-org/example-lib"}, {"sha": "b" * 40}, {"kind": "判断"})]
        ids = [self.put(report) for report in others]
        self.assertEqual(len(set(ids)), 5)
        self.assertEqual([self.put(report) for report in others], ids)
        self.assertEqual([p["properties"] for p in self.notion.pages], [report.properties() for report in others])

    def test_a_kind_column_of_text_works_too(self):
        self.notion.change(columns={**fake_codex.COLUMNS, "種類": "text"})
        self.assertEqual(self.put(REPORT), self.put(REPORT))

    def test_of_several_pages_always_the_same_one_is_written(self):
        ids = [f"{i:032x}" for i in (3, 1, 2)]  # on more than one page of the answer
        self.notion.change(pages=[{"id": i, "properties": REPORT.properties(), "content": ""} for i in ids])
        self.assertEqual(self.put(REPORT), ids[1])
        self.assertEqual([p["content"] for p in self.notion.pages], ["", REPORT.markdown, ""])

    def test_a_write_whose_answer_is_lost_leaves_exactly_one_page_after_the_next_run(self):
        for how, error in (("die", ConnectorError), ("silent", ConnectorError), ("async", Failure), ("vague", Failure)):
            with self.subTest(how=how):
                self.notion.change(pages=[])
                self.notion.trouble(CREATE_PAGES, how)
                with self.assertRaises(error) as e:
                    self.put(REPORT, timeout=8 if how == "silent" else 60)
                self.assertNotIsInstance(e.exception, ToolError)
                if error is Failure:
                    self.assertEqual(e.exception.kind, "unknown")
                [page] = self.notion.pages
                self.notion.no_trouble()
                self.assertEqual(self.put(REPORT), page["id"])
                self.assertEqual(len(self.notion.pages), 1)

    def test_an_answer_that_does_not_say_which_pages_there_are_makes_no_second_page(self):
        self.put(REPORT)
        for how in ("empty", "async"):
            with self.subTest(how=how):
                self.notion.trouble(QUERY, how)
                with self.assertRaises(Failure) as e:
                    self.put(REPORT)
                self.assertEqual(e.exception.kind, "unknown")
                self.notion.no_trouble()
        [page] = self.notion.pages
        self.notion.change(pages=[{**page, "id": "no-id"}])
        with self.assertRaisesRegex(Failure, "without an id"):
            self.put(REPORT)
        self.notion.change(pages=[page])
        # A person emptied the column. Another kind of report cannot tell whose page it is either.
        self.notion.change(pages=[{**page, "properties": {**page["properties"], "種類": None}}])
        for report in (REPORT, dataclasses.replace(REPORT, kind="判断")):
            with self.subTest(kind=report.kind), self.assertRaisesRegex(Failure, f"{page['id']}.*種類"):
                self.put(report)
        self.assertEqual(len(self.notion.pages), 1)
        self.assertEqual(self.tools().count(CREATE_PAGES), 1)

    def test_a_page_without_a_kind_does_not_hide_the_page_of_the_report(self):
        page_id = self.put(REPORT)
        [page] = self.notion.pages
        self.notion.change(pages=[{"id": "0" * 32, "properties": {**page["properties"], "種類": None}, "content": ""}, page])
        self.assertEqual(self.put(REPORT), page_id)

    def test_an_update_that_still_runs_is_not_taken_for_done(self):
        self.put(REPORT)
        self.notion.trouble(UPDATE_PAGE, "async")
        with self.assertRaises(Failure) as e:
            self.put(REPORT)
        self.assertEqual(e.exception.kind, "unknown")

    def test_what_notion_refuses_leaves_no_page(self):
        self.notion.trouble(CREATE_PAGES, "refuse")
        with self.assertRaisesRegex(ToolError, "Notion refuses this"):
            self.put(REPORT)
        self.assertEqual(self.notion.pages, [])

    def test_a_text_that_would_move_a_page_is_refused_before_anything_is_sent(self):
        with mock.patch.object(report_pages, "notion_markdown", lambda text: text), self.assertRaises(Refused):
            self.put(dataclasses.replace(REPORT, markdown='<page url="https://app.notion.com/p/1">x</page>'))
        self.assertEqual(self.notion.calls, [])

    def test_a_title_starts_no_tag(self):
        self.put(dataclasses.replace(REPORT, title="#7 <page> と a < b"))
        self.assertEqual(self.notion.pages[0]["properties"]["タイトル"], "#7 <\u200bpage> と a < b")

    def test_a_file_name_in_a_title_is_code(self):
        self.put(dataclasses.replace(REPORT, title="#7 api.py と `b.py` を直す（e.g. 3.5）"))
        self.assertEqual(self.notion.pages[0]["properties"]["タイトル"], "#7 `api.py` と `b.py` を直す（e.g. 3.5）")

    def test_a_page_whose_title_has_a_plain_file_name_is_written_again_and_stays_the_only_one(self):
        report = dataclasses.replace(REPORT, title="#7 api.py を直す")
        page_id = "1" * 32
        self.notion.change(pages=[
            {"id": page_id, "properties": {**report.properties(), "タイトル": report.title}, "content": "前の本文"}])
        self.assertEqual(self.put(report), page_id)
        self.assertEqual([(p["id"], p["properties"]["タイトル"], p["content"]) for p in self.notion.pages],
                         [(page_id, "#7 `api.py` を直す", report.markdown)])

    def test_a_missing_link_is_an_account_failure(self):
        for change, name in (({}, "Other"), ({"links": []}, "Work")):
            with self.subTest(name=name):
                self.notion.change(**change)
                with self.assertRaises(Failure) as e:
                    self.put(REPORT, link_name=name)
                self.assertEqual(e.exception.kind, "account")
        self.assertEqual(self.notion.calls, [])


class DigestTest(unittest.TestCase):
    def test_it_changes_with_everything_on_the_page_and_with_nothing_else(self):
        self.assertEqual(dataclasses.replace(REPORT).digest(), REPORT.digest())
        for change in ({"title": "x"}, {"result": "合格"}, {"blocking": 1}, {"markdown": "x"}):
            with self.subTest(**change):
                self.assertNotEqual(dataclasses.replace(REPORT, **change).digest(), REPORT.digest())


class NotionMarkdownTest(unittest.TestCase):
    def test_a_fold_becomes_its_bold_title_and_its_body(self):
        self.assertEqual(
            notion_markdown("a ![x](https://z)\n\n<details>\n<summary>細部</summary>\n\n> b\n\n</details>\n\n| c<br>d |\n\n[`<page>`](https://x)\n<https://y>\n"),
            "a !\u200b[x](https://z)\n\n**細部**\n\n> b\n\n| c d |\n\n[`<\u200bpage>`](https://x)\n<https://y>\n")

    def test_a_file_name_becomes_code(self):
        """Notion takes a word like text.py for a web address, because .py is also a country's domain."""
        for text, want in {
            "text.py を直す": "`text.py` を直す",
            "precheck.py:110 で落ちる": "`precheck.py:110` で落ちる",
            "verification_text.py": "`verification_text.py`",
            "__init__.py と ../lib/a-b.sh:3-5.": "`__init__.py` と `../lib/a-b.sh:3-5`.",
            "これはtext.pyの、README.ja.md。main.rs（lib.rs）": "これは`text.py`の、`README.ja.md`。`main.rs`（`lib.rs`）",
            "場所:run.sh, a.py/b.py: x": "場所:`run.sh`, `a.py/b.py`: x",
            "設計書.md": "設計書`.md`",
            r"verification\_text.py と src\main.rs": r"`verification_text.py` と `src\main.rs`",
            "### 指摘1. text.py が落ちる": "### 指摘1. `text.py` が落ちる",
            "> - text.py を動かす": "> - `text.py` を動かす",
            r"| a.py\|b.py | **A. run.sh** |": r"| `a.py`\|`b.py` | **A. `run.sh`** |",
        }.items():
            with self.subTest(text):
                self.assertEqual(notion_markdown(text), want)

    def test_bold_around_a_file_name_stays_bold(self):
        """Bold text that starts or ends with code needs a space between its "**" and a letter outside."""
        for text, want in {
            "また**text.py**です": "また **`text.py`** です",
            "**text.py**、**直すのは run.sh**です": "**`text.py`**、**直すのは `run.sh`** です",
            "**注意**text.py**重要**": "**注意**`text.py`**重要**",
        }.items():
            with self.subTest(text):
                self.assertEqual(notion_markdown(text), want)

    def test_what_is_no_file_name_stays_as_it_is(self):
        for text in (
            "e.g. 3.5 倍、i.e. v1.2.3 です。次に a.m. と U.S. と No.5、etc.",
            "終わり。Then 次.また wait...then、main...topic、*.rs",
            "https://example.com/a/text.py?x=1#L3 を見る",
            "URL:https://example.com/日本.html、（http://text.py）と www.example.com/a.md",
            "1.https://example.com/a.html、`x`/https://example.com",
            "<https://example.com/text.py>",
            "対象: [#7 text.py と \\[a.py\\] と `b]c.py`](https://example.com/pull/7)",
            "[設計](docs/design_(v2).md)",
            "`text.py` と ``a ` b.py`` と `python3 text.py --x run.sh`",
            "閉じない ` のある行の text.py",
            "`lib`/text.py と text.py`x`",
            "- **動かしたもの**:\n\n  ````\n  text.py\n  ```\n  run.sh\n  ````",
            "> ~~~sh\n> run.sh\n> ~~~",
            "> 手順:\n>\n>     python3 text.py\n>\n>     run.sh",
            "| --- | --- |",
        ):
            with self.subTest(text):
                self.assertEqual(notion_markdown(text), text)

    def test_a_long_text_without_a_space_takes_no_minutes(self):
        started = time.monotonic()
        notion_markdown("x" * 40_000)
        self.assertLess(time.monotonic() - started, 10)

    def test_a_block_that_ends_does_not_hide_the_file_names_after_it(self):
        for block in ("```\na.py\n```", "> ```\n> a.py", ">     a.py"):
            with self.subTest(block):
                self.assertEqual(notion_markdown(f"{block}\n\ntext.py"), f"{block}\n\n`text.py`")

    def test_no_report_brings_a_tag(self):
        """Real reports, with tags in every text a verifier or a worker writes."""
        hostile = "</details> <b>x</b> <page url> 1 < page && a < b<br>\n```\n<data-source>\n```"
        decision = reports.decision("D1", "ai", summary=hostile, value=hostile, reason=hostile)
        found = reports.finding(hostile, "blocking", title="t", situation=hostile, impact=hostile, cause=hostile,
                                proposed_fix=hostile, failure_path=hostile, decision_ids=["D1"], file="<a>.py")
        old = reports.artifact(target_sha=reports.SHA1, created_at="2026-12-20T10:00:00Z",
                               findings=[{**found, "summary": f"old {hostile}"}])
        spec = reports.spec(purpose=hostile, note=hostile, decisions=[decision],
                            example={"situation": hostile, "steps": [hostile]},
                            exceptions=[{"when": hostile, "what": hostile, "money_loss": hostile}])
        report = render_verification_report(reports.artifact(
            pr_title=hostile, spec=spec, production_impact=hostile, before_release=hostile, findings=[found],
            past_findings=[reports.past(f"old {hostile}", "remains", file="<a>.py", status_note=hostile)]), [old])

        run = {"command": hostile, "wrong": hostile, "right": hostile}
        records = [{"recorded_at": "2026-12-21T10:00:00Z", "target_sha": reports.SHA1, "disposition": disposition,
                    "actor": "worker", "reason": reason, "commit_sha": None, "detail": hostile, "fingerprint": "a",
                    "grounds": {"step": "leaves_no_trace", "seen": hostile, "returns": "by_itself", "run": run}}
                   for disposition, reason in (("wontfix", hostile), ("fixed", "earlier"))]
        example = {"title": hostile, "steps": [{"when": hostile, "what": hostile}], "findings": ["b"]}
        question = {
            "id": "Q1", "ask": hostile, "target_sha": reports.SHA1, "state": "open", "undecided": ["b"], "answer": None,
            "owner_answered_at": None, "premise": [hostile], "examples": [example, example], "common_spec": hostile,
            "options": [{"label": hostile, "spec_after": hostile, "loses": hostile, "recommended": True}],
            "recommend_reason": hostile, "decision_ids": ["D1"], "background": [hostile], "changeable": hostile,
            "details": [hostile]}
        context = {"purpose": hostile, "production_impact": hostile, "decisions": {"D1": decision}, "findings": {}}
        label = {"number": 1, "file": "<a>.py", "line": 1, "summary": hostile, "title": "t"}
        triage = render_verification_triage(
            reports.REPO, 12, hostile, records, [(question, context)], lambda *_: label)

        for name, markdown in (("report", report), ("triage", triage)):
            with self.subTest(name):
                self.assertGreaterEqual(markdown.count("<details>"), 2)
                text = notion_markdown(markdown)
                self.assertEqual([text[max(0, m.start() - 20):m.end() + 20] for m in TAG.finditer(text)], [])
                self.assertIn("a < b", text)
        self.assertIn("<br>", triage)


if __name__ == "__main__":
    unittest.main()
