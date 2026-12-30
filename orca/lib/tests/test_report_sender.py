"""Tests for orca/lib/report_sender.py against a fake codex app-server (fake_codex.py)."""
import contextlib
import datetime
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

LIB = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, LIB)
import fake_codex  # noqa: E402
import report_queue  # noqa: E402
import report_sender  # noqa: E402
from notion_codex import CREATE_PAGES, FETCH, QUERY, UPDATE_PAGE  # noqa: E402
from report_page_text import VERIFICATION  # noqa: E402
from report_pages import Report  # noqa: E402
from report_to import NOTION, ReportTo  # noqa: E402

REPO = "example-org/example-app"
KEYS = [report_queue.key_of(REPO, number, "a" * 40) for number in (1, 2, 3)]


class SenderCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="report-sender.")
        self.addCleanup(tmp.cleanup)
        self.notion = fake_codex.FakeNotion(tmp.name)
        self.reports, self.columns = {}, None
        self.texts = {key: f"# レポート {i}\n" for i, key in enumerate(KEYS, 1)}

    def add(self, *keys):
        for key in keys:
            self.reports = report_queue.add(self.reports, key)

    def render(self, key):
        if key not in self.texts:
            return None
        repo, number, sha = report_queue.split_key(key)
        return Report(repo, number, sha, "検証", f"#{number}", "合格", 0, self.texts[key])

    def change(self, fn):
        self.reports = json.loads(json.dumps(fn(self.reports)))

    def change_columns(self, fn):
        self.columns = json.loads(json.dumps(fn(self.columns)))

    def bot(self, render=None):
        return report_sender.Bot("example-bot", VERIFICATION, lambda: self.reports, render or self.render, self.change,
                                 lambda: self.columns, self.change_columns)

    def send(self, seconds=60, link_name="Work", render=None, codex=None):
        """One run, as a process of its own would do it. Every codex it started has ended when it is over."""
        env = {**self.notion.env, **({"CODEX_BIN": codex} if codex else {})}
        started = time.monotonic()
        with mock.patch.dict(os.environ, env):
            report_sender.send_waiting(ReportTo(NOTION, link_name, fake_codex.DATA_SOURCE_ID), self.bot(render),
                                       seconds=seconds)
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0, 0))
        for pid in self.notion.starts:
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)
        return time.monotonic() - started

    def ten_minutes_pass(self):
        for entry in self.reports.values():
            if entry["tried_at"]:
                tried_at = datetime.datetime.fromisoformat(entry["tried_at"]) - datetime.timedelta(minutes=10)
                entry["tried_at"] = tried_at.isoformat()

    def state(self, *keys):
        """[(still due, has a page, error)] of the reports."""
        return [(bool(e["due"]), bool(e["page"]), e["error"]) for e in (self.reports[key] for key in keys or KEYS)]

    def contents(self):
        return [page["content"] for page in self.notion.pages]


class SendWaitingTest(SenderCase):
    def test_every_report_that_is_due_gets_its_page_from_one_codex(self):
        self.add(*KEYS)
        self.send()
        self.assertEqual(self.contents(), list(self.texts.values()))
        self.assertEqual(self.state(), [(False, True, None)] * 3)
        self.assertEqual([self.reports[key]["page"] for key in KEYS], [page["id"] for page in self.notion.pages])
        self.assertEqual(len(self.notion.starts), 1)

    def test_codex_starts_only_when_a_page_needs_another_text(self):
        self.send()
        self.add(KEYS[0])
        self.send()
        self.assertEqual(len(self.notion.starts), 1)
        self.add(KEYS[0])
        self.send(codex="/nonexistent/codex")
        self.assertEqual(self.state(KEYS[0]), [(False, True, None)])
        self.texts[KEYS[0]] = "# 別の本文\n"
        self.add(KEYS[0])
        self.send()
        self.assertEqual((len(self.notion.starts), self.contents()), (2, ["# 別の本文\n"]))

    def test_one_bad_report_does_not_stop_the_next(self):
        def render(key):
            if key == KEYS[1]:
                raise KeyError("findings")
            return self.render(key)

        self.add(*KEYS)
        self.notion.trouble(CREATE_PAGES, "refuse", text="レポート 1")
        self.send(render=render)
        self.assertEqual(self.contents(), ["# レポート 3\n"])
        first, second, third = self.state()
        self.assertEqual((first[:2], second, third),
                         ((True, False), (True, False, "KeyError: 'findings'"), (False, True, None)))
        self.assertIn("Notion refuses this", first[2])
        self.notion.no_trouble()
        self.ten_minutes_pass()
        self.send()
        self.assertEqual(self.state(), [(False, True, None)] * 3)

    def test_a_report_nothing_is_saved_for_is_dropped(self):
        self.add(*KEYS[:2])
        del self.texts[KEYS[0]]
        self.send()
        self.assertEqual(list(self.reports), [KEYS[1]])

    def test_what_becomes_due_during_a_run_is_sent_by_the_next_one(self):
        def render(key):
            report = self.render(key)
            if len(self.notion.starts) == 0:  # a worker writes the next record while this one is on its way
                self.texts[key] = "# 新しい本文\n"
                self.add(key)
            return report

        self.add(KEYS[0])
        self.send(render=render)
        self.assertEqual((self.contents(), self.state(KEYS[0])), (["# レポート 1\n"], [(True, True, None)]))
        self.send()
        self.assertEqual((self.contents(), self.state(KEYS[0])), (["# 新しい本文\n"], [(False, True, None)]))

    def test_a_lost_answer_leaves_one_page_after_the_next_run(self):
        self.add(*KEYS[:2])
        self.notion.trouble(CREATE_PAGES, "die")
        self.send()
        self.assertEqual(len(self.notion.pages), 1)
        self.assertEqual([entry[:2] for entry in self.state(*KEYS[:2])], [(True, False)] * 2)
        self.assertEqual([self.reports[key]["error"] is None for key in KEYS[:2]], [False, True])
        self.assertEqual(report_queue.waiting(self.reports), [KEYS[1], KEYS[0]])
        self.notion.no_trouble()
        self.ten_minutes_pass()
        self.send()
        self.assertEqual(sorted(self.contents()), ["# レポート 1\n", "# レポート 2\n"])
        self.assertEqual(self.state(*KEYS[:2]), [(False, True, None)] * 2)

    def test_a_page_that_notion_makes_after_the_run_stays_the_only_one(self):
        self.add(KEYS[0])
        self.notion.trouble(CREATE_PAGES, "hang")
        self.send(seconds=3)
        self.assertEqual((self.notion.pages, self.state(KEYS[0])[0][:2]), ([], (True, False)))
        self.notion.no_trouble()
        self.send()
        self.assertEqual((self.notion.pages, len(self.notion.starts)), ([], 1))

        asked = self.notion.calls[-1][1]["pages"][0]
        self.notion.change(pages=[{"id": "d" * 32, **asked}])
        self.ten_minutes_pass()
        self.send()
        self.assertEqual((self.contents(), self.state(KEYS[0])), (["# レポート 1\n"], [(False, True, None)]))

    def test_a_run_that_is_killed_leaves_the_same_wait(self):
        def killed(*_):
            raise KeyboardInterrupt  # nothing after the write runs

        self.add(KEYS[0])
        with mock.patch.object(report_sender.ReportPages, "put", killed), self.assertRaises(KeyboardInterrupt):
            self.send()
        self.send()
        self.assertEqual((self.notion.pages, self.state(KEYS[0])), ([], [(True, False, None)]))
        self.ten_minutes_pass()
        self.send()
        self.assertEqual(self.state(KEYS[0]), [(False, True, None)])

    def test_a_page_a_failed_update_may_have_changed_is_written_again_for_the_old_text(self):
        self.add(KEYS[0])
        self.send()
        old, self.texts[KEYS[0]] = self.texts[KEYS[0]], "# 新しい本文\n"
        self.add(KEYS[0])
        self.notion.trouble(UPDATE_PAGE, "die", text="replace_content")
        self.send()
        self.assertEqual(self.contents(), ["# 新しい本文\n"])
        self.notion.no_trouble()
        self.texts[KEYS[0]] = old
        self.ten_minutes_pass()
        self.send()
        self.assertEqual((self.contents(), self.state(KEYS[0])), ([old], [(False, True, None)]))

    def test_an_update_that_notion_carries_out_after_the_run_does_not_bring_an_old_text_back(self):
        self.add(KEYS[0])
        self.send()
        self.texts[KEYS[0]] = "# 2番目の本文\n"
        self.add(KEYS[0])
        self.notion.trouble(UPDATE_PAGE, "hang", text="replace_content")
        self.send(seconds=3)
        late = self.notion.calls[-1][1]["new_str"]
        self.assertEqual((self.contents(), late), (["# レポート 1\n"], "# 2番目の本文\n"))
        self.notion.no_trouble()
        self.texts[KEYS[0]] = "# 3番目の本文\n"
        self.add(KEYS[0])
        self.send()

        self.notion.change(pages=[{**self.notion.pages[0], "content": late}])
        self.ten_minutes_pass()
        self.send()
        self.assertEqual((self.contents(), self.state(KEYS[0])), (["# 3番目の本文\n"], [(False, True, None)]))

    def test_a_new_page_that_notion_does_not_list_yet_gets_no_second_one(self):
        self.add(KEYS[0])
        self.send()
        self.notion.change(unlisted=[self.reports[KEYS[0]]["page"]])
        for text in ("# 2番目の本文\n", "# 3番目の本文\n"):
            self.texts[KEYS[0]] = text
            self.add(KEYS[0])
            self.send()
            self.assertEqual((self.contents(), self.state(KEYS[0])), ([text], [(False, True, None)]))

    def test_a_page_that_is_not_listed_ten_minutes_after_it_was_written_is_made_again(self):
        """A person put it in the trash. The run in between, which had nothing to write, says nothing about the page."""
        self.add(KEYS[0])
        self.send()
        trashed = self.reports[KEYS[0]]["page"]
        self.notion.change(unlisted=[trashed])
        self.ten_minutes_pass()
        self.add(KEYS[0])
        self.send()
        self.assertEqual(self.contents(), ["# レポート 1\n"])
        self.texts[KEYS[0]] = "# 新しい本文\n"
        self.add(KEYS[0])
        self.send()
        self.assertEqual(self.contents(), ["# レポート 1\n", "# 新しい本文\n"])
        self.assertNotEqual(self.reports[KEYS[0]]["page"], trashed)

    def test_without_codex_or_its_connector_the_run_ends(self):
        for how, error in (({"codex": "/nonexistent/codex"}, "cannot start /nonexistent/codex"),
                           ({"link_name": "Other"}, "no Notion link named 'Other'")):
            with self.subTest(**how):
                self.reports = {}
                self.add(*KEYS)
                self.send(**how)
                first, *others = self.state()
                self.assertIn(error, first[2])
                self.assertEqual(others, [(True, False, None)] * 2)
        self.assertEqual(self.notion.calls, [])

    def test_the_alarm_ends_a_codex_that_hangs(self):
        # The last one has the time to make the page on a busy machine.
        for on, how, seconds, pages in (("initialize", "hang", 1, 0), (FETCH, "hang", 2, 0), (QUERY, "hang", 2, 0),
                                        (CREATE_PAGES, "silent", 8, 1)):
            with self.subTest(on=on):
                self.reports = {}
                self.notion.change(pages=[], troubles=[])
                self.add(*KEYS)
                self.notion.trouble(on, how)
                self.assertLess(self.send(seconds=seconds), seconds + 20)
                self.assertEqual(len(self.notion.pages), pages)
                first, *others = self.state()
                self.assertEqual(first[:2], (True, False))
                self.assertIn(f"no end after {seconds} seconds, so it is unknown whether Notion has the page", first[2])
                self.assertEqual(others, [(True, False, None)] * 2)
        self.notion.no_trouble()
        self.ten_minutes_pass()
        self.send()
        self.assertEqual(sorted(self.contents()), list(self.texts.values()))

    def test_a_codex_behind_another_process_that_reads_no_more_does_not_hold_the_run(self):
        """The pipe holds a part of the page, and the frozen codex outlives the process that was started."""
        wrapper = os.path.join(os.path.dirname(self.notion.path), "codex")
        with open(wrapper, "w", encoding="utf-8") as f:
            f.write(f"#!{sys.executable}\nimport subprocess, sys\n"
                    f"sys.exit(subprocess.run([sys.executable, {fake_codex.__file__!r}, *sys.argv[1:]]).returncode)\n")
        os.chmod(wrapper, 0o755)

        def end_codex():
            for pid in self.notion.starts:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)

        self.addCleanup(end_codex)
        self.notion.trouble(QUERY, "freeze")
        self.texts[KEYS[0]] = "x" * 70_000
        self.add(KEYS[0])
        started = time.monotonic()
        with mock.patch.dict(os.environ, {**self.notion.env, "CODEX_BIN": wrapper}):
            report_sender.send_waiting(ReportTo(NOTION, "Work", fake_codex.DATA_SOURCE_ID), self.bot(), seconds=4)
        self.assertLess(time.monotonic() - started, 30)
        self.assertEqual([tool for tool, _ in self.notion.calls], [FETCH, QUERY])
        self.assertIn("no end after 4 seconds", self.state(KEYS[0])[0][2])


class WrongColumnsTest(SenderCase):
    COMMIT = "列「コミット」がありません。種類が「テキスト」の列を作ってください。"
    BLOCKING = "列「マージを止める指摘」の種類が「テキスト」です。「数値」に変えてください。"

    def setUp(self):
        super().setUp()
        self.add(*KEYS)

    def break_columns(self, **more):
        """Without the column for the commit, and with the others that are given."""
        self.notion.change(columns={**{k: v for k, v in fake_codex.COLUMNS.items() if k != "コミット"}, **more})

    def mend_columns(self):
        self.notion.change(columns=fake_codex.COLUMNS)

    def told(self):
        """The owner has been told, and the last look was longer ago than the wait."""
        self.columns = {**self.columns, "reported": True, "since": "2026-01-01T00:00:00+00:00"}
        self.wait_is_over()

    def wait_is_over(self):
        checked_at = datetime.datetime.fromisoformat(self.columns["checked_at"]) - datetime.timedelta(minutes=10)
        self.columns = {**self.columns, "checked_at": checked_at.isoformat()}

    def tools(self):
        return [tool for tool, _ in self.notion.calls]

    def test_no_page_is_written_until_the_columns_are_right_and_then_all_of_them_in_one_run(self):
        self.break_columns()
        before = self.reports
        self.send()
        self.assertEqual((self.notion.pages, self.reports, self.tools()), ([], before, [FETCH]))
        self.assertEqual({k: self.columns[k] for k in ("data_source", "problems", "error", "reported")}, {
            "data_source": fake_codex.DATA_SOURCE_ID, "problems": [self.COMMIT], "error": None, "reported": False})
        self.assertIn(self.COMMIT, self.columns["message"])
        self.assertEqual(self.columns["since"], self.columns["checked_at"])

        self.mend_columns()
        self.wait_is_over()
        self.send()
        self.assertEqual((self.contents(), self.columns), (list(self.texts.values()), None))
        self.assertEqual(self.state(), [(False, True, None)] * 3)
        self.assertEqual((self.tools().count(FETCH), len(self.notion.starts)), (2, 2))

    def test_columns_that_are_right_are_looked_at_once_in_a_run_that_writes_and_never_in_another(self):
        self.send()
        self.assertEqual((self.tools().count(FETCH), self.columns), (1, None))
        self.add(KEYS[0])
        self.send(codex="/nonexistent/codex")  # the page has that text
        self.assertEqual(self.state(), [(False, True, None)] * 3)

    def test_a_new_problem_is_told_again_and_what_is_left_of_the_old_ones_is_not(self):
        self.break_columns(**{"マージを止める指摘": "text"})
        self.send()
        self.told()
        self.break_columns()
        self.send()
        self.assertEqual((self.columns["problems"], self.columns["reported"], self.columns["since"][:4]),
                         ([self.COMMIT], True, "2026"))
        self.assertNotIn(self.BLOCKING, self.columns["message"])

        since = self.columns["since"]
        self.wait_is_over()
        self.break_columns(**{"マージを止める指摘": "text"})
        self.send()
        self.assertEqual((self.columns["problems"], self.columns["reported"]), ([self.COMMIT, self.BLOCKING], False))
        self.assertNotEqual(self.columns["since"], since)

    def test_a_look_that_fails_tells_nothing_new(self):
        for on, how, seconds, error in ((FETCH, "refuse", 60, "Notion refuses this"), (FETCH, "die", 60, "ConnectorError"),
                                        (FETCH, "hang", 3, "no end after 3 seconds"),
                                        ("initialize", "hang", 3, "no end after 3 seconds")):
            with self.subTest(on=on, how=how):
                self.notion.change(columns=fake_codex.COLUMNS, troubles=[], pages=[])
                self.reports, self.columns = {}, None
                self.add(*KEYS)
                self.notion.trouble(on, how)
                self.send(seconds=seconds)
                self.assertEqual((self.columns, self.notion.pages), (None, []))
                self.assertIn(error, self.state()[0][2])

                self.notion.no_trouble()
                self.ten_minutes_pass()
                self.break_columns()
                self.send()
                self.told()
                self.mend_columns()
                self.notion.trouble(on, how)
                before, reports = self.columns, self.reports
                self.send(seconds=seconds)
                self.assertEqual({**self.columns, "checked_at": None, "error": None}, {**before, "checked_at": None})
                self.assertGreater(self.columns["checked_at"], before["checked_at"])
                self.assertIn(error, self.columns["error"])
                self.assertEqual((self.reports, self.notion.pages), (reports, []))

    def test_an_answer_without_columns_changes_nothing(self):
        self.notion.trouble(FETCH, "empty")
        self.send()
        self.assertEqual((self.contents(), self.columns), (list(self.texts.values()), None))
        self.notion.no_trouble()
        self.break_columns()
        self.texts[KEYS[0]] = "# 別の本文\n"
        self.add(KEYS[0])
        self.send()
        self.told()
        self.notion.trouble(FETCH, "empty")
        self.send()
        self.assertEqual((self.columns["problems"], self.columns["reported"]), ([self.COMMIT], True))
        self.assertIn("has no columns", self.columns["error"])

    def test_a_missing_option_holds_up_the_reports_that_do_not_need_it_too(self):
        self.notion.change(options={**fake_codex.OPTIONS, "結果": ["合格"]})
        self.send()
        self.assertEqual((self.columns["problems"], self.tools()),
                         (["列「結果」に選択肢「不合格」がありません。足してください。"], [FETCH]))

    def test_nothing_goes_to_notion_for_ten_minutes_after_a_look(self):
        self.break_columns()
        self.send()
        self.mend_columns()
        self.notion.trouble(FETCH, "refuse")
        for _ in range(2):
            calls, starts = len(self.notion.calls), len(self.notion.starts)
            self.send()
            self.assertEqual((len(self.notion.calls), len(self.notion.starts)), (calls, starts))
            self.wait_is_over()
            self.send()  # a look that fails begins the wait again
            self.assertEqual(self.tools()[calls:], [FETCH])
        self.columns = {**self.columns, "checked_at": "2999-01-01T00:00:00+00:00"}  # the clock was wrong
        self.notion.no_trouble()
        self.send()
        self.assertEqual((self.columns, len(self.notion.pages)), (None, 3))

    def test_a_run_that_is_killed_during_a_look_waits_too(self):
        def killed(*_):
            raise KeyboardInterrupt  # nothing after the look runs

        self.break_columns()
        self.send()
        self.wait_is_over()
        with mock.patch.object(report_sender.ReportPages, "raw_schema", killed), self.assertRaises(KeyboardInterrupt):
            self.send()
        calls = len(self.notion.calls)
        self.send()
        self.assertEqual(len(self.notion.calls), calls)

    def test_the_record_goes_away_without_a_report_that_is_due(self):
        self.break_columns()
        self.send()
        self.mend_columns()
        self.wait_is_over()
        self.reports = {}
        self.send()
        self.assertEqual((self.columns, self.notion.pages), (None, []))

    def test_another_data_source_is_looked_at_at_once(self):
        other = {"data_source": "0" * 8, "problems": [self.COMMIT], "message": "m", "since": "2026-01-01T00:00:00+00:00",
                 "checked_at": report_sender._now(), "error": None, "reported": True}
        self.columns = other
        self.break_columns()
        self.send()
        self.assertEqual((self.columns["data_source"], self.columns["reported"]), (fake_codex.DATA_SOURCE_ID, False))
        self.columns = other
        self.mend_columns()
        self.send()
        self.assertEqual((self.columns, len(self.notion.pages)), (None, 3))

    def test_what_a_command_saves_during_a_look_is_not_lost(self):
        self.break_columns()
        for how, seconds in ((None, 60), ("refuse", 60)):
            for command, reported in ((lambda: {**self.columns, "reported": True}, True), (lambda: None, False)):
                with self.subTest(how=how, reported=reported):
                    self.columns = None
                    self.notion.no_trouble()
                    self.send()
                    self.wait_is_over()
                    if how:
                        self.notion.trouble(FETCH, how)
                    raw_schema = report_sender.ReportPages.raw_schema

                    def during(pages):
                        self.columns = command()
                        return raw_schema(pages)

                    with mock.patch.object(report_sender.ReportPages, "raw_schema", during):
                        self.send(seconds=seconds)
                    if how and not reported:  # recheck-columns: the next run looks at once
                        self.assertIsNone(self.columns)
                    else:
                        self.assertEqual((self.columns["problems"], self.columns["reported"]), ([self.COMMIT], reported))


class StartTest(unittest.TestCase):
    """start in a process of its own, as the precheck is one. The script it starts waits for the file go."""

    SCRIPT = """
import json, os, sys, time
home = sys.argv[sys.argv.index("--home") + 1]
stop_at = time.monotonic() + 60
while not os.path.exists(os.path.join(home, "go")) and time.monotonic() < stop_at:
    time.sleep(0.02)
with open(os.path.join(home, "saw.tmp"), "w") as f:
    json.dump({"argv": sys.argv[1:], "session": os.getsid(0), "parent": os.getppid()}, f)
os.rename(f.name, os.path.join(home, "saw"))
"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="start.")
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        self.script = self.path("send reports.py")
        with open(self.script, "w", encoding="utf-8") as f:
            f.write(self.SCRIPT)
        self.addCleanup(self.go)

    def path(self, name):
        return os.path.join(self.home, name)

    def go(self):
        with open(self.path("go"), "w", encoding="utf-8"):
            pass

    def saw(self):
        stop_at = time.monotonic() + 60
        while not os.path.exists(self.path("saw")):
            self.assertLess(time.monotonic(), stop_at, "the script did not run")
            time.sleep(0.02)
        with open(self.path("saw"), encoding="utf-8") as f:
            return json.load(f)

    def precheck(self, code):
        """Runs code after start, with every warning on, and gives its output once it and whoever has its pipes are done."""
        r = subprocess.run([sys.executable, "-X", "dev", "-c", (
            f"import os, sys, time\nsys.path.insert(0, {LIB!r})\nimport report_sender\n"
            f"report_sender.start({self.script!r}, '.')\n{code}")], cwd=self.home, capture_output=True, text=True, timeout=120)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return r.stdout

    def test_it_returns_at_once_and_the_script_runs_on_alone(self):
        session = self.precheck("print(os.getsid(0))")
        self.assertFalse(os.path.exists(self.path("saw")), "the precheck waited for the script")
        self.go()
        saw = self.saw()
        self.assertEqual(saw["argv"], ["--home", os.path.realpath(self.home)])
        self.assertNotEqual(saw["session"], int(session))

    def test_a_script_that_ends_first_leaves_no_zombie(self):
        self.go()
        self.assertEqual(self.precheck(
            "while not os.path.exists('saw'): time.sleep(0.02)\n"
            "try: print(os.waitpid(-1, os.WNOHANG))\nexcept ChildProcessError: print('no child')"), "no child\n")

    def test_a_start_that_fails_is_a_warning(self):
        with mock.patch.object(report_sender.subprocess, "run", side_effect=OSError("no more processes")), \
                contextlib.redirect_stderr(io.StringIO()) as stderr:
            report_sender.start(self.script, self.home)
        self.assertIn("warning: send reports.py did not start", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
