"""What `serve` writes to outside/tickets.json, against the stand-ins fake_github.py and orca/lib/tests/fake_codex.py."""
import json
import os
import shutil

import fake_codex
from fake_codex import DATA_SOURCE_ID, FETCH, QUERY
from github_read_cases import Box

COLUMNS = {"Name": "title", "Status": "status", "Owner": "person", "PR URL": "url", "Docs": "url", "Edited": "last_edited_time"}
MAPPING = {"title": "Name", "status": "Status", "assignee": "Owner", "urls": ["PR URL"]}
IDS = [str(n) * 32 for n in range(1, 6)]
SECRETS = ("Secret title", "Secret body", "link-1", "Notion refuses this")


def ticket(page_id, day=1, **more):
    return {"id": page_id, "content": f"Secret body {page_id[0]} of day {day}", "properties": {
        "Name": f"Secret title {page_id[0]}", "Status": "Todo", "Owner": '["user://AB-2", "user://AB-1"]', "PR URL": "https://pr",
        "Docs": "https://docs", "Edited": f"2027-01-0{day}T00:00:00.000Z"}, **more}


class Tickets(Box):
    def setUp(self):
        super().setUp()
        self.notion = fake_codex.FakeNotion(str(self.folder))
        self.notion.change(columns=COLUMNS, options={"Status": ["Todo", "Done"]}, pages=[ticket(i) for i in IDS])
        self.env.update(self.notion.env)
        self.lib = self.folder / "home/.dark-factory/current/lib"
        shutil.copytree(os.environ["RELEASE_LIB"], self.lib)
        self.write_sources(github={"every": "1s"}, team={"kind": "notion", "connection": "Work"})

    def write_tickets(self, name, source="team", **items):
        """Gives the file with the tickets of this box."""
        outside = self.write_box(name, "github").parent
        tickets = {"source": source, "database": DATA_SOURCE_ID, "mapping": MAPPING, **items}
        with open(outside.parent / "config.yaml", "a", encoding="utf-8") as config:
            config.write(f"tickets: {json.dumps(tickets)}\n")
        return outside / "tickets.json"

    def failure_of(self, file):
        return file.with_name("tickets_failed.json")

    def wait_for_reads_of_github(self, count, seconds=60):
        """Until the file of my-app was written that often from now on."""
        seen = set()

        def look():
            seen.add(self.file.stat().st_mtime_ns if self.file.exists() else 0)
            return len(seen) > count

        self.wait_for(look, seconds)

    def asked(self, tool, text=""):
        return len([1 for name, arguments in self.notion.calls if name == tool and text in json.dumps(arguments)])

    def assert_says_no_secret(self):
        shown = [(self.folder / "log").read_text(), self.run_it("status")]
        shown += [f.read_text() for f in self.folder.glob("home/.dark-factory/factories/*/outside/*_failed.json")]
        for text in shown:
            for secret in SECRETS:
                self.assertNotIn(secret, text)

    def test_boxes_with_the_same_database_share_one_read_and_each_has_its_own_mapping(self):
        mine = self.write_tickets("my-app")
        two = self.write_tickets("two", mapping={"title": "Name", "status": "Status", "urls": ["Docs", "PR URL"]})
        wrong = self.write_tickets("wrong", mapping={**MAPPING, "status": "Stage"})
        plain = self.write_box("plain", "github")
        with self.serving():
            self.wait_for(lambda: mine.exists() and two.exists() and self.failure_of(wrong).exists() and plain.exists())
            self.assertRegex(self.run_it("status"), r"- wrong: the tickets in Notion could not be read .*the connection Work: .*Stage.*\n  Fix: .*mapping")
            self.assertEqual((len(self.notion.starts), self.asked(FETCH, "collection://")), (1, 1))
            # The one who writes the mapping right does not wait for the next read.
            self.write_tickets("wrong")
            self.wait_for(wrong.exists, 90)
            self.assertFalse(self.failure_of(wrong).exists())
        self.assertEqual(self.asked(FETCH, IDS[0]), 1, "a body that did not change is read once")
        file = json.loads(mine.read_text())
        self.assertEqual({k: v for k, v in file.items() if k not in ("read_at", "rows", "columns")}, {"database": DATA_SOURCE_ID, "view": None})
        self.assertRegex(file["read_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertIn({"name": "Status", "kind": "status", "options": ["Todo", "Done"]}, file["columns"])
        self.assertEqual([row["id"] for row in file["rows"]], IDS)
        self.assertEqual(file["rows"][0], {
            "id": IDS[0], "url": f"https://app.notion.com/p/{IDS[0]}", "title": "Secret title 1", "status": "Todo",
            "assignees": ["ab-1", "ab-2"], "urls": ["https://pr"], "edited_at": "2027-01-01T00:00:00.000Z",
            "properties": {"Name": ["Secret title 1"], "Status": ["Todo"], "Owner": ["user://AB-2", "user://AB-1"], "PR URL": ["https://pr"],
                           "Docs": ["https://docs"], "Edited": ["2027-01-01T00:00:00.000Z"]},
            "body": "Secret body 1 of day 1", "complete": True})
        other = json.loads(two.read_text())["rows"][0]
        self.assertEqual((other["assignees"], other["urls"]), ([], ["https://docs", "https://pr"]))
        self.assertFalse(plain.with_name("tickets.json").exists())
        self.assert_says_no_secret()

    def test_the_next_read_comes_after_every_and_reads_only_the_bodies_that_changed(self):
        self.write_sources(github={}, team={"kind": "notion", "connection": "Work", "every": "3s"})
        file = self.write_tickets("my-app")
        with self.serving():
            self.wait_for(file.exists)
            self.notion.change(pages=[ticket(IDS[0], day=2), *map(ticket, IDS[1:4])])
            self.wait_for(lambda: len(json.loads(file.read_text())["rows"]) == 4)
        self.assertEqual([row["body"][-5:] for row in json.loads(file.read_text())["rows"]], ["day 2"] + ["day 1"] * 3)
        # A server that starts again goes on from the file.
        with self.serving():
            before = file.stat().st_mtime_ns
            self.wait_for(lambda: file.stat().st_mtime_ns > before)
        self.assertEqual([self.asked(FETCH, i) for i in IDS], [2, 1, 1, 1, 1])

    def test_a_hung_notion_holds_up_no_read_of_github_and_keeps_the_file(self):
        file = self.write_tickets("my-app")
        with self.serving():
            self.wait_for(file.exists)
        before = file.read_bytes()
        self.notion.change(pages=[ticket(i, day=2) for i in IDS])
        self.notion.trouble(FETCH, "hang", IDS[3])
        self.write_sources(github={"every": "1s"}, team={"kind": "notion", "connection": "Work", "timeout": "30s"})
        with self.serving():
            self.wait_for(lambda: self.asked(FETCH, IDS[3]) == 2)
            # While Notion says nothing, GitHub is read again and again: every 8 seconds, because of its points.
            self.wait_for_reads_of_github(2, 25)
            self.assertFalse(self.failure_of(file).exists())
            self.wait_for(self.failure_of(file).exists, 40)
            self.assertEqual(file.read_bytes(), before)
            self.assertRegex(self.run_it("status"), r"- my-app: the tickets in Notion could not be read \d+ s ago, and what was read \d+ s ago stays: the connection Work: "
                             r"it took longer than the `timeout` of team, which is 30s\.\n  Fix: write a longer timeout below team in "
                             r"~/\.dark-factory/config\.yaml, as in `timeout: 1m`\. The next read goes on from there with the 2 tickets that are left")
            self.assert_says_no_secret()
            # Who writes a longer one keeps what was read until then.
            self.notion.no_trouble()
            self.write_sources(github={"every": "1s"}, team={"kind": "notion", "connection": "Work", "timeout": "1m"})
            self.wait_for(lambda: file.read_bytes() != before, 90)
        self.assertEqual([self.asked(FETCH, i) for i in IDS], [2, 2, 2, 3, 2])
        self.assertFalse(self.failure_of(file).exists())

    def test_without_codex_or_the_part_for_notion_the_server_and_the_other_boxes_go_on(self):
        self.write_box("two", "github")
        file = self.write_tickets("my-app")
        for missing, why, fix in (("codex", "does not find the command codex", "install Codex"), ("lib", "no part for Notion", "dark-factory update")):
            if missing == "codex":
                self.env["CODEX_BIN"] = "/nonexistent/codex"
            else:
                shutil.rmtree(self.lib)
                self.failure_of(file).unlink()
            with self.serving():
                self.wait_for(self.failure_of(file).exists)
                self.wait_for_reads_of_github(2)
                said = self.run_it("status")
            self.assertRegex(said, rf"- my-app: the tickets in Notion could not be read .*, and nothing was read before: the connection Work: .*{why}.*\n  Fix: .*{fix}")
            self.assertNotIn("- two: the tickets", said)
        self.assertFalse(file.exists())

    def test_a_view_gives_only_its_rows_and_a_box_without_tickets_keeps_none(self):
        view = "https://app.notion.com/p/board?v=" + "e" * 32
        self.notion.change(views={view: IDS[1:3]})
        part, whole = self.write_tickets("my-app", view=view), self.write_tickets("two")
        gone = self.write_tickets("three", database="0" * 32)
        with self.serving():
            self.wait_for(lambda: part.exists() and whole.exists() and self.failure_of(gone).exists())
            self.assertIn("does not find the database", self.run_it("status"))
            self.write_box("two", "github")
            self.write_box("three", "github")
            self.wait_for(lambda: not whole.exists() and not self.failure_of(gone).exists(), 90)
            self.assertNotIn("the tickets in Notion", self.run_it("status"))
        file = json.loads(part.read_text())
        self.assertEqual((file["view"], [row["id"] for row in file["rows"]]), (view, IDS[1:3]))
        self.assertEqual(self.asked(QUERY, view), 1)
