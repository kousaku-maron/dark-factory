"""Tests for orca/lib/setup_report_database.py, run as a process against a fake codex app-server (fake_codex.py) and copies
of the real config.example.yaml of the two automations that write reports."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

LIB = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
SCRIPT = os.path.join(LIB, "setup_report_database.py")
AUTOMATIONS = os.path.join(LIB, "..", "automations")
sys.path.insert(0, LIB)
import fake_codex  # noqa: E402
import races  # noqa: E402

LOAD = """import json, sys
sys.path[:0] = sys.argv[1:3]
# test-reads: orca/automations/moody-blues/scripts/ orca/automations/crazy-diamond/scripts/
report_to = __import__(sys.argv[3]).load_config(sys.argv[4]).report_to
print(json.dumps([report_to.to, report_to.link_name, report_to.data_source_id]))"""
OTHER_ID = "99990000-0000-4000-8000-00000000000a"
CREATE = fake_codex.CREATE_DATABASE


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class SetupCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="setup-report-database.")
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)
        self.notion = fake_codex.FakeNotion(self.root)
        self.page = self.notion.add_page("Team")
        self.home = os.path.join(self.root, "bots", "one")
        self.record = os.path.join(self.home, "state", "report-database.json")
        self.verifier = self.copy("one", "moody-blues")
        self.fixer = self.copy("two", "crazy-diamond")
        self.configs = [self.verifier, self.fixer]
        self.before = self.texts()
        self.env = {**os.environ, **self.notion.env, "HOME": os.path.join(self.root, "home")}
        os.mkdir(self.env["HOME"])

    def copy(self, bot, automation):
        path = os.path.join(self.root, "bots", bot, "config", "automations", f"{automation}.yaml")
        # test-reads: orca/automations/<bot>/config.example.yaml
        write(path, read(os.path.join(AUTOMATIONS, automation, "config.example.yaml")))
        return path

    def texts(self):
        return [read(path) for path in self.configs]

    def edit(self, path, *changes):
        text = read(path)
        for old, new in changes:
            self.assertIn(old, text)
            text = text.replace(old, new)
        write(path, text)

    def take_out_the_connector(self, path, source=fake_codex.DATA_SOURCE_ID):
        """Leaves the config with the place of a database and without the name of a connector."""
        text, gone = re.subn(r"(?m)^  link_name:.*\n", "", read(path))
        self.assertEqual(gone, 1)
        write(path, text)
        self.edit(path, ("00000000-0000-0000-0000-000000000000", source))

    def command(self, name, *args, link="Work", configs=None):
        return [SCRIPT, name, "--home", self.home, *(("--link", link) if name != "show" else ()), *args,
                *(configs or self.configs)]

    def answer(self, process, kind=None):
        """What it printed, or the message of its error of that kind."""
        self.assertEqual((process.returncode, process.stderr), (1 if kind else 0, ""), process.stdout)
        answer = json.loads(process.stdout)
        if kind is None:
            return answer
        self.assertEqual(answer["error"]["kind"], kind, answer)
        return answer["error"]["message"]

    def run_it(self, command, kind=None):
        return self.answer(subprocess.run([sys.executable, *command], capture_output=True, text=True, env=self.env,
                                          timeout=60), kind)

    def make(self, *args, kind=None, **more):
        return self.run_it(self.command("make", "--page", self.page, *args, **more), kind)

    def use(self, database, kind=None, **more):
        return self.run_it(self.command("use", "--database", database, **more), kind)

    def loaded(self):
        """What the loader of each automation itself gives for report_to."""
        found = []
        for path in self.configs:
            name = os.path.basename(path)[:-len(".yaml")]
            bot = os.path.dirname(os.path.dirname(os.path.dirname(path)))
            out = subprocess.run([sys.executable, "-c", LOAD, LIB, os.path.join(AUTOMATIONS, name, "scripts"),
                                  name.replace("-", "_"), bot], capture_output=True, text=True, env=self.env, timeout=60)
            self.assertEqual(out.returncode, 0, out.stderr)
            found.append(json.loads(out.stdout))
        return found

    def asked_to_make(self):
        return sum(tool == CREATE for tool, _ in self.notion.calls)

    def assert_all_name(self, data_source):
        self.assertEqual(self.loaded(), [["notion", "Work", data_source]] * 2)
        self.assertFalse(os.path.exists(self.record))

    def assert_nothing_written(self):
        self.assertEqual(self.texts(), self.before)

    def made(self):
        """The data source of the one database there is."""
        [database] = self.notion.databases
        return database["sources"][0]

    def pause(self, command, file, meanwhile):
        """Runs meanwhile right before the command replaces the file."""
        marks = tempfile.mkdtemp(dir=self.root)
        process = races.start(self, command, {**self.env, "PAUSE_DIR": marks, "PAUSE_AT": os.path.basename(file)})
        self.assertTrue(races.until(self, process, os.path.join(marks, "paused")))
        meanwhile()
        write(os.path.join(marks, "go"), "")
        out, err = process.communicate(timeout=60)
        return subprocess.CompletedProcess(command, process.returncode, out, err)


class Make(SetupCase):
    def test_one_database_on_the_page_that_both_configs_name(self):
        answer = self.make()
        [database] = self.notion.databases
        self.assertEqual(answer, {"link_name": "Work", "data_source": self.made(), "made": True, "written": self.configs,
                                  "unchanged": []})
        self.assertEqual(database["title"], "PR のレポート")
        self.assertIn(database["page"].replace("-", ""), self.page)
        self.assert_all_name(self.made())

    def test_only_the_three_settings_change_and_the_comments_stay(self):
        self.make()
        for before, after in zip(self.before, self.texts()):
            changed = [(old, new) for old, new in zip(before.splitlines(), after.splitlines()) if old != new]
            self.assertEqual(len(before.splitlines()), len(after.splitlines()))
            self.assertEqual([new.split(":")[0].strip() for _, new in changed], ["report_to", "link_name", "data_source"])
            for old, new in changed:
                self.assertEqual(re.findall(r"\s#.*", old), re.findall(r"\s#.*", new))

    def test_a_second_run_makes_nothing_and_writes_nothing(self):
        self.make()
        texts = self.texts()
        for args in ((), ("--not-in-notion",)):
            answer = self.make(*args)
            self.assertEqual((answer["made"], answer["written"], answer["unchanged"]), (False, [], self.configs))
        self.assertEqual((self.texts(), self.asked_to_make()), (texts, 1))

    def test_the_other_config_gets_the_database_that_one_names(self):
        """Also when that one does not send its reports there yet, and with the name of the connector that it has."""
        self.edit(self.fixer, ("00000000-0000-0000-0000-000000000000", fake_codex.DATA_SOURCE_ID), ('"Example"', '"Work"'))
        answer = self.make(link="Other")
        self.assertEqual((answer["made"], self.asked_to_make()), (False, 0))
        self.assert_all_name(fake_codex.DATA_SOURCE_ID)

    def test_a_database_without_a_connector_stays_and_gets_the_connector(self):
        """Whether the reports go there already or not, and only the lines that have to change do."""
        for report_to, added in (("notion", ["link_name"]), ("none", ["report_to", "link_name"])):
            with self.subTest(report_to):
                self.setUp()
                for path in self.configs:
                    self.take_out_the_connector(path)
                    self.edit(path, ("report_to: none", f"report_to: {report_to}"))
                before = self.texts()
                answer = self.make()
                self.assertEqual((answer["made"], answer["written"], self.asked_to_make()), (False, self.configs, 0))
                self.assert_all_name(fake_codex.DATA_SOURCE_ID)
                for old, new in zip(before, self.texts()):
                    lines = [line for line in new.splitlines() if line not in old.splitlines()]
                    self.assertEqual([line.split(":")[0].strip() for line in lines], added)

    def test_a_database_without_a_connector_in_one_config(self):
        """The other config gets it too. A connector that a config names for that database goes before the one of --link."""
        for named, link in ((False, "Work"), (True, "Other")):
            with self.subTest(named=named):
                self.setUp()
                self.take_out_the_connector(self.verifier)
                if named:
                    self.edit(self.fixer, ("00000000-0000-0000-0000-000000000000", fake_codex.DATA_SOURCE_ID),
                              ('"Example"', '"Work"'))
                answer = self.make(link=link)
                self.assertEqual((answer["made"], answer["link_name"], self.asked_to_make()), (False, "Work", 0))
                self.assert_all_name(fake_codex.DATA_SOURCE_ID)

    def test_the_example_without_a_connector_names_no_database(self):
        self.take_out_the_connector(self.verifier, "00000000-0000-0000-0000-000000000000")
        self.assertTrue(self.make()["made"])
        self.assert_all_name(self.made())

    def test_configs_that_name_different_databases(self):
        for path, source in ((self.verifier, OTHER_ID), (self.fixer, fake_codex.DATA_SOURCE_ID)):
            self.edit(path, ("00000000-0000-0000-0000-000000000000", source))
        self.before = self.texts()
        message = self.make(kind="config")
        self.assertIn(OTHER_ID, message)
        self.assertIn(fake_codex.DATA_SOURCE_ID, message)
        self.assert_nothing_written()

    def test_a_config_without_the_settings_gets_them(self):
        write(self.verifier, "repositories:\n  - example-org/example-app\nchecks:\n  codex_review: true\nreport_to: notion\n")
        self.make()
        self.assert_all_name(self.made())

    def test_github_stays(self):
        self.edit(self.fixer, ("report_to: none", "report_to: github"))
        self.before = self.texts()
        self.assertIn(self.fixer, self.make(kind="config"))
        self.use(self.notion.add_database("Mine", fake_codex.DATA_SOURCE_ID), kind="config")
        self.assert_nothing_written()
        self.assertEqual(self.asked_to_make(), 0)


class NothingIsMade(SetupCase):
    def check(self, kind, **more):
        self.make(kind=kind, **more)
        self.assert_nothing_written()
        self.assertEqual(self.asked_to_make(), 0)
        self.assertFalse(os.path.exists(self.record))

    def test_a_page_that_is_not_there(self):
        self.page = "https://app.notion.com/p/" + "0" * 32
        self.check("connector")

    def test_a_database_as_the_page(self):
        self.page = self.notion.add_database("Mine", fake_codex.DATA_SOURCE_ID)
        self.check("page")

    def test_no_page(self):
        self.run_it(self.command("make"), kind="usage")
        self.assertEqual(self.notion.calls, [])

    def test_a_connector_that_is_not_there(self):
        self.check("account", link="Nobody")

    def test_a_config_that_its_automation_refuses(self):
        self.edit(self.fixer, ("only_suggestions: fix", "only_suggestions: never"))
        self.before = self.texts()
        self.check("config")

    def test_a_data_source_that_is_none(self):
        self.edit(self.fixer, ("collection://00000000-0000-0000-0000-000000000000", "https://app.notion.com/p/abc"))
        self.before = self.texts()
        self.check("config")

    def test_a_config_that_is_not_there(self):
        self.check("config", configs=[self.verifier, self.fixer.replace("two", "three")])

    def test_a_config_that_gets_a_database_while_it_starts(self):
        """As when another process makes one and is done before this one has saved its record."""
        ended = self.pause(self.command("make", "--page", self.page), self.record, lambda: self.edit(
            self.verifier, ("00000000-0000-0000-0000-000000000000", fake_codex.DATA_SOURCE_ID)))
        self.answer(ended, "conflict")
        self.assertEqual(self.asked_to_make(), 0)
        self.assertFalse(os.path.exists(self.record))


class Unfinished(SetupCase):
    def test_nobody_knows_whether_it_was_made(self):
        """It is not asked for again, and the message says where to look for it."""
        for how, there in (("refuse", 0), ("die", 1), ("empty", 1), ("twice", 1)):
            with self.subTest(how):
                self.setUp()
                self.notion.trouble(CREATE, how)
                self.make(kind="unknown")
                self.notion.no_trouble()
                message = self.make(kind="unknown")
                for text in (self.page, "PR のレポート", json.loads(read(self.record))["asked_at"], "use", "--not-in-notion"):
                    self.assertIn(text, message)
                self.assertEqual((self.asked_to_make(), len(self.notion.databases)), (1, there))
                self.assert_nothing_written()

    def test_use_takes_the_one_that_was_made_after_all(self):
        self.notion.trouble(CREATE, "die")
        self.make(kind="unknown")
        answer = self.use(self.notion.add_database("PR のレポート", self.made()))
        self.assertEqual((answer["made"], answer["written"], self.asked_to_make()), (False, self.configs, 1))
        self.assert_all_name(answer["data_source"])

    def test_not_in_notion_makes_it_again(self):
        self.lose_the_answer()
        self.assertTrue(self.make("--not-in-notion")["made"])
        self.assert_all_name(self.made())

    def test_the_next_run_uses_it_when_its_columns_could_not_be_read(self):
        self.notion.trouble("notion.fetch", "refuse", text="collection://")
        self.make(kind="connector")
        self.assert_nothing_written()
        self.notion.no_trouble()
        self.assertFalse(self.run_it(self.command("make"))["made"])  # without the page, which it does not need any more
        self.assert_all_name(self.made())

    def lose_the_answer(self):
        """Ends a make that Notion did nothing for, so that only a person can say that no database is there."""
        self.notion.trouble(CREATE, "refuse")
        self.make(kind="unknown")
        self.notion.no_trouble()

    def make_as_the_message_says(self, message):
        """The same make --not-in-notion again, but for what the message says to leave out."""
        return self.make(*(() if "without --not-in-notion" in message else ("--not-in-notion",)))

    def test_one_that_stops_before_it_is_made_again_asks_nobody_to_look_again(self):
        self.lose_the_answer()
        self.notion.trouble("notion.fetch", "refuse")
        message = self.make("--not-in-notion", kind="connector")
        self.notion.no_trouble()
        self.assertEqual(self.notion.databases, [])
        self.assertTrue(self.make_as_the_message_says(message)["made"])
        self.assert_all_name(self.made())

    def test_the_next_run_uses_the_one_that_another_setup_made_meanwhile(self):
        """The error does not say that it is there, so its kind has to: a run with --not-in-notion would make a second one."""
        self.lose_the_answer()
        self.notion.trouble("notion.fetch", "refuse", text="collection://")
        command = self.command("make", "--page", self.page, "--not-in-notion")
        other = self.pause(command, self.record, lambda: self.make("--not-in-notion", kind="busy"))
        self.answer(other, "connector")
        self.notion.no_trouble()
        self.assertFalse(self.make()["made"])
        self.assert_all_name(self.made())

    def stop_right_after_it_was_made_again(self):
        """Ends a make --not-in-notion between the database and the configs, and gives its message."""
        self.lose_the_answer()
        self.notion.trouble("notion.fetch", "refuse", text="collection://")
        message = self.make("--not-in-notion", kind="connector")
        self.notion.no_trouble()
        self.assert_nothing_written()
        return message

    def test_the_next_run_uses_the_one_that_was_made_again(self):
        message = self.stop_right_after_it_was_made_again()
        made = self.made()
        answer = self.make_as_the_message_says(message)
        self.assertEqual(([database["sources"] for database in self.notion.databases], answer["made"]), ([[made]], False))
        self.assertIn(f"collection://{made}", message)
        self.assert_all_name(made)

    def test_one_that_a_person_deleted_is_made_again(self):
        self.stop_right_after_it_was_made_again()
        deleted = self.made()
        self.notion.change(databases=[], sources={})
        self.make(kind="connector")
        self.assertEqual(self.notion.databases, [])
        self.assertTrue(self.make("--not-in-notion")["made"])
        self.assertNotEqual(self.made(), deleted)
        self.assert_all_name(self.made())

    def test_one_that_the_owner_refused_is_in_no_config(self):
        """Another page was chosen and the refused one deleted. A run that fails before it makes one keeps the old attempt, so
        the option stays for the next run."""
        self.stop_right_after_it_was_made_again()
        refused, asked_at = self.made(), json.loads(read(self.record))["asked_at"]
        self.notion.change(databases=[])  # its data source can still be read, as in a trash
        self.page = "https://app.notion.com/p/" + "0" * 32
        self.make("--not-in-notion", kind="connector")
        self.assertEqual(self.run_it(self.command("show"))["attempt"]["asked_at"], asked_at)
        self.assert_nothing_written()
        self.page = self.notion.add_page("Chosen")
        self.assertTrue(self.make("--not-in-notion")["made"])
        [database] = self.notion.databases
        self.assertIn(database["page"].replace("-", ""), self.page)
        self.assertNotEqual(self.made(), refused)
        self.assert_all_name(self.made())

    def test_use_takes_another_one_than_the_one_that_the_owner_refused(self):
        self.stop_right_after_it_was_made_again()
        self.use(self.notion.add_database("Mine", fake_codex.DATA_SOURCE_ID))
        self.assert_all_name(fake_codex.DATA_SOURCE_ID)

    def test_the_next_run_uses_it_when_a_config_changed_meanwhile(self):
        ended = self.pause(self.command("make", "--page", self.page), self.verifier,
                           lambda: self.edit(self.fixer, ("max_parallel_workers: 4", "max_parallel_workers: 3")))
        self.assertIn(self.fixer, self.answer(ended, "conflict"))
        answer = self.make()
        self.assertEqual((answer["made"], answer["written"], answer["unchanged"]), (False, [self.fixer], [self.verifier]))
        self.assert_all_name(self.made())
        self.assertIn("max_parallel_workers: 3", read(self.fixer))

    def test_two_at_once_make_one(self):
        command = self.command("make", "--page", self.page)
        first, second = races.race(self, command, os.path.basename(self.record), command, env=self.env)
        self.assertTrue(self.answer(first)["made"])
        self.answer(second, "conflict")
        self.assertEqual(self.asked_to_make(), 1)
        self.assert_all_name(self.made())


class Use(SetupCase):
    def assert_only_read(self):
        self.assertEqual({tool for tool, _ in self.notion.calls}, {"notion.fetch"})

    def test_right_columns(self):
        for database in (self.notion.add_database("Mine", fake_codex.DATA_SOURCE_ID),
                         "collection://" + fake_codex.DATA_SOURCE_ID.upper()):
            with self.subTest(database):
                for path, text in zip(self.configs, self.before):
                    write(path, text)
                self.assertEqual(self.use(database)["written"], self.configs)
                self.assert_all_name(fake_codex.DATA_SOURCE_ID)
                self.assert_only_read()

    def test_wrong_columns_are_listed_and_left(self):
        """The options of both kinds of reports count."""
        columns = {**fake_codex.COLUMNS, "コミット": "number"}
        del columns["PR の URL"]
        self.notion.change(columns=columns, options={"種類": ["検証"], "結果": ["合格", "不合格", "判断待ち", "未対応あり"]})
        message = self.use(self.notion.add_database("Mine", fake_codex.DATA_SOURCE_ID), kind="columns")
        self.assertEqual(message.splitlines()[1:], [
            "- 列「PR の URL」がありません。種類が「URL」の列を作ってください。",
            "- 列「コミット」の種類が「数値」です。「テキスト」に変えてください。",
            "- 列「種類」に選択肢「判断」がありません。足してください。",
            "- 列「結果」に選択肢「対応ずみ」がありません。足してください。"])
        self.assert_nothing_written()
        self.assert_only_read()

    def test_what_is_not_one_database(self):
        two = self.notion.add_database("Two", fake_codex.DATA_SOURCE_ID, OTHER_ID)
        self.assertIn(f"collection://{OTHER_ID}", self.use(two, kind="database"))
        self.assertIn("is a page", self.use(self.page, kind="database"))
        self.assert_nothing_written()

    def test_a_config_that_names_another_one(self):
        self.edit(self.fixer, ("00000000-0000-0000-0000-000000000000", OTHER_ID))
        self.before = self.texts()
        self.assertIn(OTHER_ID, self.use(f"collection://{fake_codex.DATA_SOURCE_ID}", kind="config"))
        self.assert_nothing_written()

    def test_a_config_that_names_another_one_without_a_connector(self):
        self.take_out_the_connector(self.fixer, OTHER_ID)
        self.before = self.texts()
        self.assertIn(OTHER_ID, self.use(f"collection://{fake_codex.DATA_SOURCE_ID}", kind="config"))
        self.assert_nothing_written()

    def test_a_config_that_names_this_one_without_a_connector_gets_the_connector(self):
        self.take_out_the_connector(self.fixer)
        self.assertEqual(self.use(f"collection://{fake_codex.DATA_SOURCE_ID}")["written"], self.configs)
        self.assert_all_name(fake_codex.DATA_SOURCE_ID)


class Look(SetupCase):
    def test_show(self):
        self.edit(self.fixer, ("00000000-0000-0000-0000-000000000000", OTHER_ID), ("report_to: none", "report_to: github"))
        self.before = self.texts()
        shown = self.run_it(self.command("show"))
        self.assertEqual(shown, {
            "configs": [{"path": self.verifier, "report_to": "none", "link_name": "Example", "data_source": None},
                        {"path": self.fixer, "report_to": "github", "link_name": "Example", "data_source": OTHER_ID}],
            "attempt": None, "connectors": [{"name": "Work", "workspace": "Example"}], "connectors_error": None})
        self.assert_nothing_written()

    def test_show_a_database_without_a_connector(self):
        self.take_out_the_connector(self.fixer)
        shown = self.run_it(self.command("show", configs=[self.fixer]))
        self.assertEqual(shown["configs"], [{"path": self.fixer, "report_to": "none", "link_name": None,
                                             "data_source": fake_codex.DATA_SOURCE_ID}])

    def test_show_without_codex_and_with_an_unfinished_attempt(self):
        self.notion.trouble(CREATE, "refuse")
        self.make(kind="unknown")
        self.env["CODEX_BIN"] = os.path.join(self.root, "no-codex")
        shown = self.run_it(self.command("show"))
        self.assertEqual((shown["attempt"]["page_url"], shown["attempt"]["data_source"]), (self.page, None))
        self.assertEqual(shown["connectors"], [])
        self.assertIn("no-codex", shown["connectors_error"])

    def test_page(self):
        private = self.notion.add_page("Mine", visibility={"audience": "private", "sidebar_section": "private"})
        for url, title, audience in ((self.page, "Team", None), (private, "Mine", "private")):
            found = self.run_it([SCRIPT, "page", "--link", "Work", "--page", url])
            self.assertEqual(found, {"title": title, "url": url, "audience": audience})


if __name__ == "__main__":
    unittest.main()
