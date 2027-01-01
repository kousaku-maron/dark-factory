"""Tests for orca/lib/report_columns.py: what the owner is told to change, for each way the columns can be wrong."""
import datetime
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import report_columns  # noqa: E402
import station_jobs  # noqa: E402
from report_page_text import TRIAGE, VERIFICATION  # noqa: E402

RIGHT = {
    "タイトル": {"type": "title"}, "リポジトリ": {"type": "text"}, "PR の URL": {"type": "url"}, "コミット": {"type": "text"},
    "種類": {"type": "select", "options": [{"name": "検証", "color": "blue"}, {"name": "判断", "color": "red"}]},
    "結果": {"type": "select", "options": [{"name": name, "color": "gray"} for name in (
        "合格", "不合格", "判断待ち", "未対応あり", "対応ずみ")]},
    "マージを止める指摘": {"type": "number"}}


def schema(*without, **changed):
    return {**{name: entry for name, entry in RIGHT.items() if name not in without}, **changed}


class Problems(unittest.TestCase):
    def check(self, found, *sentences, kind=VERIFICATION):
        self.assertEqual(report_columns.problems(found, kind), list(sentences))

    def test_the_columns_of_the_readme_are_right_for_both_kinds(self):
        for kind in (VERIFICATION, TRIAGE):
            self.check(schema(), kind=kind)

    def test_a_missing_column(self):
        self.check(schema("コミット"), "列「コミット」がありません。種類が「テキスト」の列を作ってください。")
        self.check(schema("マージを止める指摘", "PR の URL"), "列「PR の URL」がありません。種類が「URL」の列を作ってください。",
                   "列「マージを止める指摘」がありません。種類が「数値」の列を作ってください。")
        self.check(schema("結果"), "列「結果」がありません。種類が「セレクト」の列を作り、選択肢に「合格」「不合格」を入れてください。")
        self.check(schema("種類"), "列「種類」がありません。種類が「セレクト」の列を作り、選択肢に「判断」を入れてください。", kind=TRIAGE)

    def test_a_wrong_type(self):
        self.check(schema(コミット={"type": "number"}), "列「コミット」の種類が「数値」です。「テキスト」に変えてください。")
        for found, shown in (("text", "テキスト"), ("rich_text", "テキスト"), ("multi_select", "マルチセレクト"),
                             ("status", "ステータス"), ("checkbox", "checkbox")):
            self.check(schema(結果={"type": found}),
                       f"列「結果」の種類が「{shown}」です。「セレクト」に変え、選択肢に「合格」「不合格」を入れてください。")

    def test_a_missing_option_of_this_kind_of_report(self):
        found = schema(結果={"type": "select", "options": [{"name": "合格", "color": "green"}, {"name": "判断待ち", "color": "red"}]})
        self.check(found, "列「結果」に選択肢「不合格」がありません。足してください。")
        self.check(found, "列「結果」に選択肢「未対応あり」がありません。足してください。",
                   "列「結果」に選択肢「対応ずみ」がありません。足してください。", kind=TRIAGE)
        self.check(schema(種類={"type": "select", "options": []}), "列「種類」に選択肢「検証」がありません。足してください。")

    def test_a_select_without_a_list_of_options_says_nothing_about_them(self):
        self.check(schema(結果={"type": "select"}))

    def test_the_title_column_under_another_name(self):
        name = {"Name": {"type": "title"}}
        self.check(schema("タイトル", **name), "種類が「タイトル」の列「Name」の名前を、「タイトル」に変えてください。")
        self.check(schema(タイトル={"type": "text"}, **name),
                   "列「タイトル」の種類が「テキスト」です。この列を別の名前に変えてください。",
                   "種類が「タイトル」の列「Name」の名前を、「タイトル」に変えてください。")
        self.check(schema("タイトル"), "列「タイトル」がありません。種類が「タイトル」の列を作ってください。")

    def test_the_title_column_under_the_name_of_another_column(self):
        """Notion lets nobody change the type of the title column, so the owner has to make the other one."""
        self.check(schema("タイトル", コミット={"type": "title"}),
                   "種類が「タイトル」の列「コミット」の名前を、「タイトル」に変えてください。",
                   "列「コミット」がありません。種類が「テキスト」の列を作ってください。")

    def test_other_columns_and_the_other_name_of_text_are_fine(self):
        self.check(schema(メモ={"type": "checkbox"}, コミット={"type": "rich_text"}))

    def test_both_kinds_at_once_need_the_options_of_both(self):
        self.assertEqual(report_columns.problems(schema(), VERIFICATION, TRIAGE), [])
        found = schema(種類={"type": "select", "options": []},
                       結果={"type": "select", "options": [{"name": name} for name in ("不合格", "判断待ち", "対応ずみ")]})
        self.assertEqual(report_columns.problems(found, VERIFICATION, TRIAGE), [
            "列「種類」に選択肢「検証」がありません。足してください。", "列「種類」に選択肢「判断」がありません。足してください。",
            "列「結果」に選択肢「合格」がありません。足してください。", "列「結果」に選択肢「未対応あり」がありません。足してください。"])

    def test_an_empty_schema_says_nothing(self):
        self.assertIsNone(report_columns.problems({}, VERIFICATION))


class Message(unittest.TestCase):
    def test_it_says_alone_what_to_fix_and_where(self):
        wrong = report_columns.problems(schema("結果", コミット={"type": "number"}), VERIFICATION)
        record = report_columns.found(None, "id", wrong, "example-bot", "2026-01-01T00:00:00+00:00")
        self.assertEqual(record["message"], """\
example-bot のレポートを Notion に書けません。データベースの列が、必要な構成と違います。次のとおりに直してください。
- 列「コミット」の種類が「数値」です。「テキスト」に変えてください。
- 列「結果」がありません。種類が「セレクト」の列を作り、選択肢に「合格」「不合格」を入れてください。
直すデータベースは、config/automations/example-bot.yaml の notion.data_source に書いてあるものです。必要な列の一覧は、\
dark-factory の orca/README.ja.md の「Notion のレポート」にあります。
検証、修正、コミットステータス、マージは止まっていません。直すと、待っているページは 10 分ほどで自動で書かれます。\
直したら、この item に答えてください。""")


def minutes_ago(minutes):
    return (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutes)).isoformat()


class Handed(unittest.TestCase):
    """jobs.py take handed the record to an agent that has not told the owner yet, and then the columns are looked at."""

    def state_after_a_look(self, wrong, *, taken, before=("a", "b"), data_source="id"):
        record = report_columns.found(None, "id", list(before), "example-bot", minutes_ago(taken + 5))
        looked = report_columns.found({**record, "taken_at": minutes_ago(taken)}, data_source, wrong, "example-bot",
                                      minutes_ago(0))
        return station_jobs.file_job("example-bot", "columns", looked, None, False).state

    def test_the_same_problems_stay_with_the_agent(self):
        self.assertEqual(self.state_after_a_look(["a", "b"], taken=10), station_jobs.RUNNING)

    def test_fewer_problems_stay_with_the_agent(self):
        self.assertEqual(self.state_after_a_look(["b"], taken=10), station_jobs.RUNNING)

    def test_a_new_problem_is_told_by_another_agent(self):
        self.assertEqual(self.state_after_a_look(["a", "b", "c"], taken=10), station_jobs.READY)

    def test_the_same_problems_in_another_database_are_told_by_another_agent(self):
        self.assertEqual(self.state_after_a_look(["a", "b"], taken=10, data_source="other"), station_jobs.READY)

    def test_an_agent_that_told_nobody_in_15_minutes_loses_them(self):
        self.assertEqual(self.state_after_a_look(["a", "b"], taken=16), station_jobs.READY)


if __name__ == "__main__":
    unittest.main()
