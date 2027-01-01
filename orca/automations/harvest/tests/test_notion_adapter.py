"""scripts/notion_adapter.py against an in-memory stand-in for Codex's app-server, never the real Notion."""
import contextlib
import dataclasses
import io
import json
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import harvest  # noqa: E402
import notion_adapter  # noqa: E402
from notion_codex import Refused  # noqa: E402

REPO = "example-org/example-app"
SOURCE = "1234abcd-0000-0000-0000-000000000000"
P1, P2, P3 = "a" * 32, "b" * 32, "c" * 32
VIEW_ID = "eeeeeeee-0000-0000-0000-000000000000"
VIEW = "https://www.notion.so/" + "d" * 32 + "?v=" + VIEW_ID.replace("-", "")  # a linked view of SOURCE


def view_text(source, view_id=VIEW_ID):
    """What notion.fetch returns for a linked database: its views, each naming the data source it reads."""
    return json.dumps({"text": f'<database>\n<views>\n<view url="view://{view_id}">\n'
                               f'{{"type": "board", "dataSourceUrl": "collection://{source}"}}\n</view>\n</views>'})
CFG = harvest.parse_config({
    "repositories": {REPO: {}},
    "tracker": {"codex": {"link_name": "Example"}, "title_property": "Name",
                "status_property": "Status", "url_properties": ["PR URL"],
                "scope": {"view_url": VIEW}},
}, "/bot")
PR_URL = f"https://github.com/{REPO}/pull/7"
OWNER_USER, OTHER_USER = "user://0123abcd-0000-0000-0000-000000000000", "user://4567cdef-0000-0000-0000-000000000000"


def history_answer(**extra):
    """notion-get-version-changes on the data source, shaped as Notion answered it for a test database: one record
    per changed row with its contributors and only the changed properties before and after, plus records of other
    kinds."""
    by = lambda user, source=None: dict({"author": user}, **({"source": source, "source_name": "ChatGPT"}
                                                            if source else {}))
    row = lambda page_id, contributors, before, after: {
        "contributors": contributors, "first_edit_time": "2026-12-15T08:49:40.275Z",
        "last_edit_time": "2026-12-15T08:49:43.335Z", "type": "properties", "url": f"https://app.notion.com/p/{page_id}",
        "action": "edited", "title": "t", "data_source_url": f"collection://{SOURCE}", "before": before, "after": after}
    changes = [
        row(P1, [by(OWNER_USER, "mcp"), by(OTHER_USER)], {"Status": "Not started", "Name": "a"},
            {"Status": "Done", "Name": "b"}),
        row(P2, [by(OWNER_USER)], {"Edited": "2026-12-15T08:49:36Z"}, {"Edited": "2026-12-15T08:50:17Z"}),
        {"contributors": [by(OTHER_USER)], "type": "block", "action": "added", "after": "a line"},
        {"contributors": [by(OWNER_USER)], "type": "data_source", "url": f"collection://{SOURCE}", "action": "edited",
         "before": {"schema": {}}, "after": {"schema": {}}},
    ]
    return dict({"type": "changes", "url": "https://app.notion.com/p/" + "d" * 32,
                 "start_time": "2026-12-15T08:48:22.000Z", "end_time": "2026-12-15T08:50:31.081Z",
                 "authors": [{"url": OWNER_USER, "name": "Owner"}], "changes": changes}, **extra)


SINCE = "2026-12-15T08:00:00.000+00:00"


def edits_of(page_id, edits):
    """The version history of one row's edits, [(HH:MM, property, before, after)], as Notion tells it: a function of the
    call's start_time that gives the edits after it as one record, with only the properties that ended changed."""
    def answer(start_time):
        start = start_time[11:16]
        after_start = [e for e in edits if e[0] > start]
        out = history_answer(start_time=start_time, changes=[])
        if after_start:
            before, after = {"Edited": start}, {"Edited": after_start[-1][0]}
            for name in {e[1] for e in after_start}:
                values = [e[2:] for e in after_start if e[1] == name]
                if values[0][0] != values[-1][1]:
                    before[name], after[name] = values[0][0], values[-1][1]
            stamps = [f"2026-12-15T{e[0]}:00.000Z" for e in (after_start[0], after_start[-1])]
            out["changes"] = [{"contributors": [{"author": OTHER_USER}], "first_edit_time": stamps[0],
                               "last_edit_time": stamps[1], "type": "properties", "action": "edited",
                               "url": f"https://app.notion.com/p/{page_id}", "before": before, "after": after}]
        return out
    return answer


def page(title, status, body, inside=True, pr_url=""):
    parent = SOURCE if inside else "99999999-9999-9999-9999-999999999999"
    props = {"Name": title, "Status": status, "PR URL": pr_url, "Edited": "2026-12-01T00:00:00Z"}
    text = (f"<ancestor-path>collection://{parent}</ancestor-path>\n<properties>\n{json.dumps(props)}\n</properties>\n"
            f"<content>\n{body}\n</content>")
    return json.dumps({"text": text})


class FakeServer:
    def __init__(self):
        schema = {"Name": {"name": "Name", "type": "title"},
                  "Status": {"name": "Status", "type": "status", "options": [{"name": "Not started"}, {"name": "Done"}]},
                  "PR URL": {"name": "PR URL", "type": "url"},
                  "Edited": {"name": "Edited", "type": "last_edited_time"}}
        self.pages = {
            P1: page("Login fix", "Not started", f"See {PR_URL}"),
            P2: page("Elsewhere", "Done", f"Also {PR_URL}", inside=False),
            P3: page("Unrelated", "Done", "nothing here"),
            VIEW: view_text(SOURCE),
        }
        self.rows = [{"url": f"https://app.notion.com/p/{P1}", "Name": "Login fix", "Status": "Not started",
                      "PR URL": PR_URL, "Edited": "2026-12-01T00:00:00Z"}]
        self.calls = []
        self.next_cursor = True
        self.fail_update = False
        self.history = history_answer()
        self.set_schema(schema)

    def set_schema(self, schema):
        self.schema = schema
        self.pages[f"collection://{SOURCE}"] = json.dumps(
            {"text": f"<data-source-state>{json.dumps({'schema': schema})}</data-source-state>"})

    def links(self, app):
        return [{"link_name": "Example", "link_id": "L1", "profile_workspace_name": "Example Inc."}]

    def call_tool(self, tool, args):
        self.calls.append((tool, args))
        if tool == notion_adapter.FETCH:
            if args["id"] == "e" * 32:
                raise notion_adapter.ToolError("rate limited")
            if args["id"] not in self.pages:
                raise notion_adapter.ToolError("Could not find page")
            return self.pages[args["id"]]
        if tool == notion_adapter.QUERY:
            start = int(args["data"].get("start_cursor") or 0)
            end = start + args["data"]["page_size"]
            out = {"results": self.rows[start:end], "has_more": end < len(self.rows)}
            if out["has_more"] and self.next_cursor:
                out["next_cursor"] = str(end)
            return json.dumps(out)
        if tool == notion_adapter.SEARCH:
            return json.dumps({"results": [{"id": f"{P2[:8]}-{P2[8:12]}-{P2[12:16]}-{P2[16:20]}-{P2[20:]}"},
                                           {"url": f"https://app.notion.com/p/{P3}"},
                                           {"url": f"https://app.notion.com/p/{P1}"}]})
        if tool == notion_adapter.SELF:
            return json.dumps({"workspace": {"id": "w", "name": "Example Inc."},
                               "user": {"type": "person", "id": "0123abcd-0000-0000-0000-000000000000"}})
        if tool == notion_adapter.HISTORY:
            if isinstance(self.history, Exception):
                raise self.history
            return json.dumps(self.history(args["start_time"]) if callable(self.history) else self.history)
        if tool == notion_adapter.UPDATE_PAGE:
            if self.fail_update:
                raise notion_adapter.ToolError("validation error")
            return json.dumps({"page_id": args["page_id"]})
        raise AssertionError(f"{tool} is not allowed")


GH_PR, GH_ISSUE = f"https://github.com/{REPO}/pull/2", f"https://github.com/{REPO}/issues/3"


class AdapterTest(unittest.TestCase):
    def setUp(self):
        self.server = FakeServer()
        self.n = notion_adapter.Notion(CFG, self.server)
        self.n.resolve_data_source()

    def test_schema_lists_types_status_options_and_a_url_pattern(self):
        schema = self.n.schema()
        self.assertEqual(schema["properties"]["PR URL"], "url")
        self.assertEqual(schema["status_options"], ["Not started", "Done"])
        pattern = re.compile(schema["url_pattern"])
        for url in (f"https://www.notion.so/example/Login-fix-{P1}", f"https://app.notion.com/p/{P1}?pvs=4",
                    "https://www.notion.so/" + "-".join([P1[:8], P1[8:12], P1[12:16], P1[16:20], P1[20:]])):
            self.assertEqual(harvest.normalize_ticket_id(pattern.search(url).group("id")), P1, url)

    def test_status_options_come_from_groups_too(self):
        groups = {"to_do": [{"name": "Not started"}],
                  "in_progress": [{"color": "blue", "name": "In progress"}, {"color": "purple", "name": "In review"}],
                  "complete": [{"color": "green", "name": "Done"}]}
        self.server.set_schema(dict(self.server.schema, Status={"name": "Status", "type": "status",
                                                                "defaultOption": "Not started", "groups": groups}))
        self.assertEqual(self.n.schema()["status_options"], ["Not started", "In progress", "In review", "Done"])

    def test_list_reads_the_view_with_url_properties_and_updated_at(self):
        tickets = self.n.list(VIEW)["tickets"]
        self.assertEqual(tickets, [{"id": P1, "url": f"https://app.notion.com/p/{P1}", "title": "Login fix",
                                    "status": "Not started", "urls": [PR_URL], "updated_at": "2026-12-01T00:00:00Z",
                                    "in_data_source": True}])
        query = next(a for t, a in self.server.calls if t == notion_adapter.QUERY)["data"]
        self.assertEqual(query, {"mode": "view", "view_url": VIEW, "page_size": 100,
                                 "filter_properties": ["Name", "Status", "PR URL", "Edited"]})

    def test_list_reads_every_page_of_the_view_with_the_cursor(self):
        self.server.rows = [{"url": f"https://app.notion.com/p/{i:032x}", "Name": f"T{i}", "Status": "Not started"}
                            for i in range(1, 151)]
        tickets = self.n.list(VIEW)["tickets"]
        self.assertEqual([t["id"] for t in tickets], [f"{i:032x}" for i in range(1, 151)])
        first, second = [a["data"] for t, a in self.server.calls if t == notion_adapter.QUERY]
        self.assertEqual(second, dict(first, start_cursor="100"))

    def test_list_stops_before_a_page_that_would_end_past_its_time_budget(self):
        self.server.rows = [{"url": f"https://app.notion.com/p/{i:032x}"} for i in range(1, 351)]
        clock = [0.0]
        real = self.server.call_tool

        def slow(tool, args):  # each page takes 10 s
            if tool == notion_adapter.QUERY:
                clock[0] += 10
            return real(tool, args)
        self.server.call_tool = slow
        with mock.patch.object(notion_adapter.time, "monotonic", lambda: clock[0]):
            listed = self.n.list(VIEW, seconds=25)  # page 2 ends at 20 s; page 3 would end at 30 s
        self.assertEqual((len(listed["tickets"]), listed["complete"]), (200, False))
        self.assertEqual(self.n.list(VIEW, seconds=0)["tickets"][:1], listed["tickets"][:1])  # page 1 always
        self.assertEqual((len(self.n.list(VIEW)["tickets"]), self.n.list(VIEW)["complete"]), (350, True))

    def test_a_view_codex_cannot_page_fails(self):
        self.server.rows = [{"url": f"https://app.notion.com/p/{i:032x}"} for i in range(1, 102)]
        self.server.next_cursor = False
        with self.assertRaises(notion_adapter.Failure) as e:
            self.n.list(VIEW)
        self.assertEqual(e.exception.kind, "adapter")
        self.assertIn("has more rows after the 100 read, but gives no next_cursor", str(e.exception))

    def test_the_data_source_is_the_one_the_view_reads(self):
        self.assertEqual(self.n.data_source_id, SOURCE)
        self.server.pages[VIEW] = view_text("77777777-0000-0000-0000-000000000000")
        n = notion_adapter.Notion(CFG, self.server)
        n.resolve_data_source()
        self.assertEqual(n.data_source_id, "77777777-0000-0000-0000-000000000000")

    def test_every_view_url_form_resolves_to_the_view(self):
        dashed = VIEW_ID
        for url in (f"view://{dashed}", f"https://app.notion.com/p/{'d' * 32}?v={dashed.replace('-', '')}&pvs=4"):
            self.server.pages[url] = view_text(SOURCE)
            cfg = dataclasses.replace(CFG, view_url=url)
            n = notion_adapter.Notion(cfg, self.server)
            n.resolve_data_source()
            self.assertEqual(n.data_source_id, SOURCE, url)

    def test_a_view_notion_does_not_name_fails_before_any_query(self):
        self.server.pages[VIEW] = view_text(SOURCE, view_id="99999999-0000-0000-0000-000000000000")
        with self.assertRaises(notion_adapter.Failure) as e:
            notion_adapter.dispatch(notion_adapter.Notion(CFG, self.server), "list", {"view_url": VIEW})
        self.assertEqual(e.exception.kind, "schema")
        del self.server.pages[VIEW]
        with self.assertRaises(notion_adapter.Failure) as e:
            notion_adapter.dispatch(notion_adapter.Notion(CFG, self.server), "list", {"view_url": VIEW})
        self.assertEqual(e.exception.kind, "schema")
        self.assertFalse(any(t == notion_adapter.QUERY for t, _ in self.server.calls))

    def test_get_marks_missing_pages_and_pages_outside_the_data_source(self):
        got = {t["id"]: t for t in self.n.get([P1, P2, "d" * 32])["tickets"]}
        self.assertTrue(got[P1]["in_data_source"])
        self.assertFalse(got[P2]["in_data_source"])
        self.assertTrue(got["d" * 32]["missing"])

    def test_a_fetch_error_other_than_not_found_fails_instead_of_reporting_a_deleted_ticket(self):
        with self.assertRaises(notion_adapter.Failure) as e:
            self.n.get(["e" * 32])
        self.assertEqual(e.exception.kind, "adapter")

    def test_find_by_url_confirms_the_url_on_a_row_of_the_data_source(self):
        self.assertEqual(self.n.find_by_url([PR_URL]), {"ids": {PR_URL: [P1]}})

    def test_body_returns_github_urls(self):
        self.assertEqual(self.n.body([P1, P2])["bodies"], {P1: {"text": f"See {PR_URL}", "urls": [PR_URL]}})

    def test_history_reads_the_data_source_once_and_gives_each_rows_status_and_editors(self):
        got = notion_adapter.dispatch(self.n, "history", {"since": "2026-12-15T08:48:22.000+00:00"})
        self.assertEqual(got, {"since": "2026-12-15T08:48:22.000Z", "tickets": {
            P1: {"status": "Done", "editors": sorted([OWNER_USER, OTHER_USER]), "by_hand": [OTHER_USER]},
            P2: {"status": None, "editors": [OWNER_USER], "by_hand": [OWNER_USER]}}})  # edited, with the status as it began
        calls = [a for t, a in self.server.calls if t == notion_adapter.HISTORY]
        self.assertEqual(calls, [{"page": f"collection://{SOURCE}", "start_time": "2026-12-15T08:48:22.000+00:00",
                                  "link_id": "L1"}])

    def test_history_without_edit_access_or_past_the_plan_gives_the_reason_and_no_changes(self):
        self.server.history = notion_adapter.ToolError(
            'notion.notion-get-version-changes: {"code":"validation_error","message":"You need edit access to read '
            'this page\'s history."}')
        got = self.n.history("2026-12-15T08:48:22Z")
        self.assertEqual(got["since"], "")
        self.assertIn("You need edit access", got["reason"])
        self.server.history = {"type": "unavailable", "reason": "plan_retention",
                               "message": "start_time is older than the version history this workspace's plan keeps."}
        self.assertEqual(self.n.history("2026-11-01T00:00:00Z"), {
            "since": "", "reason": "notion.notion-get-version-changes: start_time is older than the version history "
                                   "this workspace's plan keeps."})

    def test_history_counts_an_edit_with_no_author_as_someone_who_is_not_the_owner(self):
        self.server.history["changes"][1]["contributors"] = [{"source": "database_automation"}]
        self.assertEqual(self.n.history("2026-12-15T08:48:22Z")["tickets"][P2]["editors"],
                         ["no author (database_automation)"])

    def test_history_longer_than_one_call_starts_where_notion_stopped(self):
        self.server.history = history_answer(older_changes_end_time="2026-12-08T08:50:31.081Z",
                                             message="Changes before this are in an older range.")
        self.assertEqual(self.n.history("2026-12-01T00:00:00Z")["since"], "2026-12-08T08:50:31.081Z")

    def test_self_is_the_user_of_the_codex_link(self):
        self.assertEqual(notion_adapter.dispatch(self.n, "self", {}), {"user_id": "0123abcd-0000-0000-0000-000000000000"})

    def set_status(self, page_id=P1, status="Done", expected="Not started", since=SINCE, edits=()):
        self.server.history = edits_of(P1, edits)
        return self.n.set_status(page_id, status, expected, since)

    def updates(self):
        return [a for t, a in self.server.calls if t == notion_adapter.UPDATE_PAGE]

    def history_reads(self):
        return [a["start_time"] for t, a in self.server.calls if t == notion_adapter.HISTORY]

    def test_set_status_reads_the_history_then_the_page_then_writes(self):
        self.assertEqual(self.set_status(), {"ok": True})
        self.assertEqual([t for t, _ in self.server.calls][-3:],
                         [notion_adapter.HISTORY, notion_adapter.FETCH, notion_adapter.UPDATE_PAGE])
        self.assertEqual(self.history_reads(), ["2026-12-15T08:00:00.000+00:00"])

    def test_set_status_writes_nothing_when_the_status_was_changed_and_set_back(self):
        back_and_forth = [("08:10", "Status", "Not started", "Done"), ("08:20", "Status", "Done", "Not started")]
        title = [("08:05", "Name", "a", "b")]
        for edits, reads in ((back_and_forth, 2), (title + back_and_forth, 3),
                             (back_and_forth + [("08:30", "Name", "a", "b")], 2)):
            with self.subTest(edits=edits):
                self.server.calls = []
                got = self.set_status(edits=edits)
                self.assertEqual((got["ok"], got["status"]), (False, "Not started"))
                self.assertIn("the status changed after 2026-12-15T08:00:00", got["changed"])
                self.assertEqual(self.updates(), [])
                self.assertEqual(len(self.history_reads()), reads)

    def test_set_status_writes_though_other_properties_and_other_rows_were_edited(self):
        titles = [("08:10", "Name", "a", "b"), ("08:20", "Name", "b", "a"), ("08:30", "PR URL", "", PR_URL)]
        self.assertEqual(self.set_status(edits=titles), {"ok": True})
        self.server.calls = []
        self.server.history = edits_of(P3, [("08:10", "Status", "Not started", "Done")])
        self.assertEqual(self.n.set_status(P1, "Done", "Not started", SINCE), {"ok": True})
        self.assertEqual(len(self.updates()), 1)

    def test_set_status_writes_nothing_when_the_history_cannot_tell(self):
        many = [(f"08:{m:02}", "Name", str(m), str(m + 1)) for m in range(1, 20)]
        no_time = edits_of(P1, many)(SINCE)
        del no_time["changes"][0]["first_edit_time"]
        for since, history, why in (
                (None, edits_of(P1, []), "no time to read the version history from"),
                (SINCE, notion_adapter.ToolError("You need edit access"), "cannot be read"),
                (SINCE, notion_adapter.ConnectorError("app-server exited"), "cannot be read"),
                (SINCE, {"type": "unavailable", "reason": "plan_retention"}, "cannot be read"),
                (SINCE, history_answer(older_changes_end_time="2026-12-15T08:00:01Z", changes=[]), "does not reach back"),
                (SINCE, no_time, "does not say when"),
                (SINCE, edits_of(P1, many), "too many to tell")):
            with self.subTest(why=why, history=history):
                self.server.history = history
                got = self.n.set_status(P1, "Done", "Not started", since)
                self.assertFalse(got["ok"])
                self.assertIn(why, got["changed"])
        self.assertEqual(self.updates(), [])

    def test_the_set_status_op_without_since_writes_nothing(self):
        self.server.history = edits_of(P1, [])
        payload = {"id": P1, "status": "Done", "from": "Not started"}
        self.assertFalse(notion_adapter.dispatch(self.n, "set_status", payload)["ok"])
        self.assertEqual(notion_adapter.dispatch(self.n, "set_status", dict(payload, since=SINCE)), {"ok": True})

    def test_set_status_writes_only_the_status_property_of_a_row(self):
        self.assertEqual(self.set_status(), {"ok": True})
        writes = [a for t, a in self.server.calls if t == notion_adapter.UPDATE_PAGE]
        self.assertEqual(writes, [{"page_id": P1, "command": "update_properties", "properties": {"Status": "Done"},
                                   "link_id": "L1"}])

    def test_set_status_refuses_an_unknown_status_and_a_page_outside_the_data_source(self):
        for page_id, status in ((P1, "Shipped"), (P2, "Done"), ("d" * 32, "Done"), ("", "Done")):
            with self.assertRaises(Refused, msg=(page_id, status)):
                self.set_status(page_id, status)
        self.assertFalse(any(t == notion_adapter.UPDATE_PAGE for t, _ in self.server.calls))

    def test_a_failed_write_is_a_write_failure(self):
        self.server.fail_update = True
        with self.assertRaises(notion_adapter.Failure) as e:
            self.set_status()
        self.assertEqual(e.exception.kind, "write")

    def test_set_status_reads_the_page_again_and_writes_nothing_when_its_status_moved(self):
        self.assertEqual(self.set_status(expected="In review"), {"ok": False, "status": "Not started"})
        self.assertEqual([t for t, _ in self.server.calls if t == notion_adapter.UPDATE_PAGE], [])
        self.assertIn((notion_adapter.FETCH, {"id": P1, "link_id": "L1"}), self.server.calls)

    def test_append_adds_one_section_of_github_urls_at_the_end_of_a_row(self):
        urls = [GH_PR, GH_ISSUE]
        self.assertEqual(notion_adapter.dispatch(self.n, "append", {"id": P1, "urls": urls}), {"ok": True})
        writes = [a for t, a in self.server.calls if t == notion_adapter.UPDATE_PAGE]
        self.assertEqual(writes, [{"page_id": P1, "command": "insert_content", "position": {"type": "end"},
                                   "content": "## GitHub\n" + "\n".join(urls), "link_id": "L1"}])

    def test_append_refuses_other_text_and_a_page_outside_the_data_source(self):
        for page_id, urls in ((P1, []), (P1, ["https://example.com/x"]), (P1, [GH_PR + " <page url=x>"]),
                              (P2, [GH_PR]), ("d" * 32, [GH_PR]), ("", [GH_PR])):
            with self.assertRaises(Refused, msg=(page_id, urls)):
                self.n.append(page_id, urls)
        self.assertFalse(any(t == notion_adapter.UPDATE_PAGE for t, _ in self.server.calls))

    def test_a_failed_append_is_a_write_failure(self):
        self.server.fail_update = True
        with self.assertRaises(notion_adapter.Failure) as e:
            self.n.append(P1, [GH_PR])
        self.assertEqual(e.exception.kind, "write")

    def test_the_only_tools_are_reads_get_self_and_update_page(self):
        self.assertEqual(notion_adapter.ALLOWED_TOOLS,
                         {notion_adapter.FETCH, notion_adapter.HISTORY, notion_adapter.QUERY, notion_adapter.SEARCH,
                          notion_adapter.SELF, notion_adapter.UPDATE_PAGE})
        with self.assertRaises(Refused):
            self.n.call("notion.notion-create-comment", {"page_id": P1})

class CommandTest(unittest.TestCase):
    def test_it_reads_the_config_it_is_given_instead_of_the_homes(self):
        with tempfile.TemporaryDirectory() as home:
            path = os.path.join(home, "notion.yaml")
            with open(path, "w", encoding="utf-8") as f:
                f.write(f'repositories:\n  {REPO}:\n    issues: ""\ntracker:\n  adapter: notion-codex\n'
                        '  title_property: Name\n  status_property: Status\n  codex:\n    link_name: Example\n'
                        f'  scope:\n    view_url: "{VIEW}"\n')
            codex, out = mock.MagicMock(), io.StringIO()
            codex.return_value.__enter__.return_value = FakeServer()
            with mock.patch.object(notion_adapter, "AppServer", codex), mock.patch("sys.stdin", io.StringIO("{}")), \
                    contextlib.redirect_stdout(out):
                code = notion_adapter.main(["--home", home, "--config", path, "schema"])
        self.assertEqual((code, json.loads(out.getvalue())["status_options"]), (0, ["Not started", "Done"]))


if __name__ == "__main__":
    unittest.main()
