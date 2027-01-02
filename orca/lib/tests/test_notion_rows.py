"""Tests for orca/lib/notion_rows.py, run as its own process against a fake codex app-server (fake_codex.py)."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import fake_codex  # noqa: E402
from fake_codex import DATA_SOURCE_ID, FETCH, QUERY  # noqa: E402

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "notion_rows.py")
VIEW = "https://app.notion.com/team/Board-" + "d" * 32 + "?v=" + "e" * 32
COLUMNS = {"Name": "title", "Status": "status", "Notes": "text", "Tags": "multi_select", "Owner": "person", "url": "url",
           "Edited": "last_edited_time"}
IDS = [str(n) * 32 for n in range(1, 6)]
# What no stop may hold: of a ticket, of the login, and of Notion's own error texts.
SECRETS = ("Secret title", "Secret body", "Secret note", "link-1", "link-2", "Notion refuses this", "rate_limited",
           "validation_error", "Could not find")


def ticket(page_id, **more):
    return {"id": page_id, "content": f"Secret body {page_id[0]}", "properties": {
        "Name": f"Secret title {page_id[0]}", "Status": "Todo", "Edited": f"2027-01-0{page_id[0]}T00:00:00.000Z"}, **more}


class NotionRowsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="notion-rows.")
        self.addCleanup(tmp.cleanup)
        self.folder = tmp.name
        self.notion = fake_codex.FakeNotion(tmp.name)
        self.notion.change(columns=COLUMNS, options={"Status": ["Todo", "Done"]}, pages=[ticket(i) for i in IDS])

    def read(self, env=None, **asked):
        """(exit code, answer) of one read, as the server asks for it."""
        asked = {"connection": "work", "database": DATA_SOURCE_ID, "view": None, "seconds": 60, "pages": [], **asked}
        r = subprocess.run([sys.executable, SCRIPT], input=json.dumps(asked), capture_output=True, text=True, timeout=60,
                           cwd=self.folder, env={**os.environ, **self.notion.env, **(env or {})})
        self.assertEqual(r.stderr, "")
        for pid in self.notion.starts:
            with self.assertRaises(ProcessLookupError, msg="codex still runs"):
                os.kill(pid, 0)
        return r.returncode, json.loads(r.stdout)

    def rows(self, **asked):
        code, out = self.read(**asked)
        self.assertEqual((code, sorted(out)), (0, ["columns", "rows"]), out)
        return out["rows"]

    def stop(self, why, fix, env=None, **asked):
        """The answer of a read that has to stop with these words, and that holds no secret beside the pages."""
        code, out = self.read(env, **asked)
        self.assertEqual((code, sorted(out)), (1, ["columns", "left", "pages", "stop", "too_slow"]))
        self.assertIn(why, out["stop"]["why"])
        self.assertIn(fix, out["stop"]["fix"])
        said = json.dumps({**out, "pages": []}, ensure_ascii=False)
        for secret in SECRETS:
            self.assertNotIn(secret, said)
        return out

    def fetched(self):
        return [args["id"] for tool, args in self.notion.calls if tool == FETCH and not args["id"].startswith("collection:")]

    def test_every_row_with_its_properties_and_its_body(self):
        full = ticket(IDS[0], content="# 見出し\n\n- a\n\n- b", unknown_block_count=2)
        cut, bare = ticket(IDS[1], truncated=True), ticket(IDS[2], content="", unknown_block_count=0)
        bare["properties"] = {"Name": "", "Edited": "yesterday"}
        self.notion.change(pages=[full, cut, bare, *map(ticket, IDS[3:]), ticket(IDS[0])])
        code, out = self.read()
        self.assertEqual(code, 0)
        self.assertEqual(out["columns"], [{"name": name, "kind": kind, "options": ["Todo", "Done"] if name == "Status" else []}
                                          for name, kind in COLUMNS.items()])
        rows = out["rows"]
        self.assertEqual([row["id"] for row in rows], IDS, "each once, from all pages of rows")
        self.assertEqual((rows[0]["body"], rows[0]["complete"]), ("# 見出し\n\n- a\n\n- b", False))
        self.assertEqual(rows[1], {
            "id": IDS[1], "url": f"https://app.notion.com/p/{IDS[1]}", "edited_at": "2027-01-02T00:00:00.000Z",
            "properties": {"Name": ["Secret title 2"], "Status": ["Todo"], "Notes": [], "Tags": [], "Owner": [], "url": [],
                           "Edited": ["2027-01-02T00:00:00.000Z"]}, "body": "Secret body 2", "complete": False})
        self.assertEqual((rows[2]["edited_at"], rows[2]["properties"]["Name"], rows[2]["body"], rows[2]["complete"]),
                         ("", [], "", True))

    def test_date_columns_are_read_from_expanded_keys(self):
        columns = {**COLUMNS, "Due": "date", "期限": "date"}
        single = ticket(IDS[0])
        single["properties"].update({"Due": "2027-01-10", "期限": "2027-01-11T09:30:00+09:00"})
        ranged = ticket(IDS[1])
        ranged["properties"].update({"Due": {"start": "2027-01-12", "end": "2027-01-15", "is_datetime": 0},
                                     "期限": {"start": "2027-01-16", "end": None, "is_datetime": 0}})
        empty = ticket(IDS[2])
        empty["properties"].update({"Due": "", "期限": None})
        self.notion.change(columns=columns, pages=[single, ranged, empty])
        rows = self.rows()
        self.assertEqual([(r["properties"]["Due"], r["properties"]["期限"]) for r in rows], [
            (["2027-01-10"], ["2027-01-11T09:30:00+09:00"]),
            (["2027-01-12", "2027-01-15"], ["2027-01-16"]),
            ([], []),
        ])

        # Also check a date column named `url` (expanded key must not collide with the page url),
        # and a plain date key without the `date:<name>:start` prefix.
        date_url = ticket(IDS[3])
        date_url["properties"].update({"url": "2027-02-01"})
        self.notion.change(columns={"Name": "title", "url": "date", "Edited": "last_edited_time"}, pages=[date_url])
        [row] = self.rows()
        self.assertEqual((row["url"], row["properties"]["url"]), (f"https://app.notion.com/p/{IDS[3]}", ["2027-02-01"]))

        sys.path.insert(0, os.path.dirname(SCRIPT))
        import notion_rows  # noqa: E402
        self.assertEqual(notion_rows.strings(notion_rows.raw_value({"Due": "2027-03-01"}, "Due", "date"), "date"),
                         ["2027-03-01"])
        self.assertEqual(notion_rows.strings(notion_rows.raw_value({"date:Due:start": "2027-03-02"}, "Due", "date"), "date"),
                         ["2027-03-02"])
        self.assertEqual(notion_rows.strings(
            notion_rows.raw_value({"date:Notes:start": "2027-03-02", "Notes": "hello"}, "Notes", "text"), "text"),
            ["hello"])

    def test_values_are_lists_of_strings_and_a_text_is_never_taken_apart(self):
        page = ticket(IDS[0])
        page["properties"].update({"Name": "[1]", "Notes": '["x"]', "Tags": '["a", "b"]', "Owner": '["user://u1"]',
                                   "url": "https://example.com/", "Edited": "2027-01-01T09:00:00+09:00"})
        self.notion.change(pages=[page])
        [row] = self.rows()
        self.assertEqual(row["properties"], {
            "Name": ["[1]"], "Status": ["Todo"], "Notes": ['["x"]'], "Tags": ["a", "b"], "Owner": ["user://u1"],
            "url": ["https://example.com/"], "Edited": ["2027-01-01T09:00:00+09:00"]})
        self.assertEqual((row["url"], row["edited_at"]), (f"https://app.notion.com/p/{IDS[0]}", "2027-01-01T00:00:00.000Z"))

    def test_only_a_changed_body_is_fetched_again(self):
        untimed = ticket(IDS[2])
        untimed["properties"]["Edited"] = ""
        self.notion.change(pages=[ticket(IDS[0]), ticket(IDS[1]), untimed])
        known = [{"id": IDS[0], "edited_at": "2027-01-01T00:00:00.000Z", "body": "from before", "complete": False},
                 {"id": IDS[1], "edited_at": "2026-12-31T00:00:00.000Z", "body": "old", "complete": True},
                 {"id": IDS[2], "edited_at": "", "body": "old", "complete": True}]
        self.assertEqual([(row["body"], row["complete"]) for row in self.rows(pages=known)],
                         [("from before", False), ("Secret body 2", True), ("Secret body 3", True)])
        self.assertEqual(self.fetched(), IDS[1:3])

    def test_a_view_gives_only_its_rows(self):
        self.notion.change(views={VIEW: IDS[1:4]})
        self.assertEqual([row["id"] for row in self.rows(view=VIEW)], IDS[1:4])
        self.stop("does not find the view", "`view`", view=VIEW + "0")

    def test_a_cursor_alone_means_more_rows(self):
        self.notion.trouble(QUERY, "cursor")
        self.assertEqual([row["id"] for row in self.rows()], IDS)

    def test_a_database_without_rows_is_no_stop(self):
        self.notion.change(pages=[])
        self.assertEqual(self.rows(), [])

    def test_what_is_wrong_before_the_rows(self):
        self.stop("command codex on its PATH", "install Codex", env={"CODEX_BIN": "/nonexistent/codex"})
        self.stop("does not find the database", "`database`", database="0" * 32)
        other = {**fake_codex.LINK, "link_id": "link-2", "link_name": "Home"}
        self.notion.change(links=[fake_codex.LINK, other])
        self.stop("of this name. It has Work, Home", "one of these names", connection="Team")
        self.notion.change(links=[])
        self.stop("no connection to Notion", "python3 -m codex_connector links notion")
        self.notion.change(links=[fake_codex.LINK], columns={"Name": "title"})
        out = self.stop('"Last edited time"', "may stay hidden")
        self.assertEqual(out["columns"], [{"name": "Name", "kind": "title", "options": []}])
        self.notion.change(columns={})
        self.stop("for the database that cannot be read", "codex_connector")

    def test_an_answer_that_is_none_is_never_an_empty_list(self):
        for how in ("async", "vague", "empty"):
            for on, text, why in ((FETCH, "collection://", "for the database that cannot be read"),
                                  (QUERY, "", "for the rows that cannot be read"),
                                  (FETCH, IDS[1], f"https://app.notion.com/p/{IDS[1]} cannot be read")):
                with self.subTest(how=how, on=on, text=text):
                    self.notion.no_trouble()
                    self.notion.trouble(on, how, text)
                    self.stop(why, "")

    def test_a_stop_in_the_middle_keeps_what_was_read(self):
        gone = {"id": "9" * 32, "edited_at": "2026-01-01T00:00:00.000Z", "body": "gone", "complete": True}
        for how, why, fix in (("refuse", f"{IDS[2]} cannot be read", "`view`"), ("busy", "too many questions", "longer `every`"),
                              ("die", "Codex ended", "codex_connector")):
            with self.subTest(how=how):
                self.notion.no_trouble()
                self.notion.trouble(FETCH, how, IDS[2])
                out = self.stop(why, fix, pages=[gone])
                self.assertEqual((out["left"], out["too_slow"], [c["name"] for c in out["columns"]]), (3, False, list(COLUMNS)))
                self.assertEqual(out["pages"], [gone, *({
                    "id": i, "edited_at": f"2027-01-0{i[0]}T00:00:00.000Z", "body": f"Secret body {i[0]}", "complete": True}
                    for i in IDS[:2])])
        self.notion.no_trouble()
        self.assertEqual(len(self.rows(pages=out["pages"])), 5)
        self.assertEqual(self.fetched()[-3:], IDS[2:], "the next read goes on from there")

    def test_a_refused_query_says_nothing_of_notions_text(self):
        self.notion.trouble(QUERY, "refuse")
        self.stop("Notion refuses to answer", "codex_connector")

    def test_a_page_of_another_database_is_a_stop(self):
        self.notion.change(pages=[ticket(IDS[0]), ticket(IDS[1], parent="f" * 32)])
        self.assertEqual(self.stop(f"{IDS[1]} cannot be read", "`database` and `view`")["left"], 1)

    def test_a_hang_ends_in_time_with_what_was_read(self):
        self.notion.trouble(FETCH, "hang", IDS[2])
        started = time.monotonic()
        out = self.stop("in time", "", seconds=4)
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual((out["too_slow"], out["left"], [page["id"] for page in out["pages"]]), (True, 3, IDS[:2]))

    def test_a_codex_that_never_starts_ends_in_time(self):
        self.notion.trouble("initialize", "hang")
        out = self.stop("in time", "", seconds=1)
        self.assertEqual((out["too_slow"], out["left"], out["columns"], out["pages"]), (True, 0, [], []))

    def test_an_error_nobody_thought_of_tells_only_its_type_and_line(self):
        out = self.stop("KeyError at line ", "open an issue", pages=[{"Secret body": 1}])
        self.assertRegex(out["stop"]["why"], r"KeyError at line \d+ of notion_rows\.py$")


if __name__ == "__main__":
    unittest.main()
