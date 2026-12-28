"""Tests for orca/lib/report_to.py against a fake gh on PATH."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from report_to import GITHUB, NONE, NOTION, ReportTo, parse, public_problem  # noqa: E402

ID = "1234abcd-0000-4000-8000-00000000000f"
WORK = {"link_name": "Work", "data_source": f"collection://{ID}"}


class ParseTest(unittest.TestCase):
    def parse(self, data):
        problems = []
        return parse(data, problems), problems

    def test_what_is_set(self):
        for data, wanted in (
                ({}, ReportTo()),
                ({"report_to": "none"}, ReportTo(NONE)),
                ({"report_to": "github", "notion": None}, ReportTo(GITHUB)),
                ({"report_to": "notion", "notion": WORK}, ReportTo(NOTION, "Work", ID)),
                # Kept for the day report_to changes back.
                ({"report_to": "none", "notion": WORK}, ReportTo(NONE, "Work", ID))):
            with self.subTest(data=data):
                self.assertEqual(self.parse(data), (wanted, []))

    def test_a_data_source_is_saved_as_its_bare_id(self):
        for text in (ID, ID.upper(), ID.replace("-", ""), f"collection://{ID}", f" collection://{ID.replace('-', '')} "):
            with self.subTest(text=text):
                self.assertEqual(self.parse({"report_to": "notion", "notion": {**WORK, "data_source": text}}),
                                 (ReportTo(NOTION, "Work", ID), []))

    def test_what_is_wrong_is_named(self):
        for data, names in (
                ({"report_to": "Notion"}, ["report_to"]),
                ({"report_to": None}, ["report_to"]),
                ({"report_to": ["github"]}, ["report_to"]),
                ({"report_to": "notion"}, ["notion.link_name", "notion.data_source"]),
                ({"report_to": "notion", "notion": {"link_name": "Work"}}, ["notion.data_source"]),
                ({"notion": "Work"}, ["notion"]),
                ({"notion": {**WORK, "data_source_id": ID}}, ["notion.data_source_id"]),
                ({"notion": {"link_name": " "}}, ["notion.link_name"]),
                ({"notion": {"link_name": "a\nb"}}, ["notion.link_name"]),
                ({"notion": {"data_source": f"https://app.notion.com/p/{ID.replace('-', '')}"}}, ["notion.data_source"]),
                ({"notion": {"data_source": ID[:-1]}}, ["notion.data_source"]),
                ({"notion": {"data_source": 7}}, ["notion.data_source"])):
            with self.subTest(data=data):
                self.assertEqual([p.split(":")[0] for p in self.parse(data)[1]], names)


class PublicProblemTest(unittest.TestCase):
    def problem(self, to, visibilities):
        """public_problem for repositories with these visibilities."""
        repos = [f"example-org/r{i}" for i in range(len(visibilities))]
        data = {f"r{i}": v and {"visibility": v} for i, v in enumerate(visibilities)}
        with tempfile.TemporaryDirectory(prefix="report-to.") as tmp:
            with open(os.path.join(tmp, "gh"), "w", encoding="utf-8") as f:
                f.write(f"#!/bin/sh\ntouch {tmp}/called\necho '{json.dumps({'data': data})}'\n")
            os.chmod(f.name, 0o755)
            with mock.patch.dict(os.environ, PATH=tmp + os.pathsep + os.environ["PATH"]), \
                    contextlib.redirect_stderr(io.StringIO()):
                return public_problem(ReportTo(to), repos), os.path.exists(os.path.join(tmp, "called"))

    def test_the_public_repositories_are_named(self):
        problem, _ = self.problem(GITHUB, ["PRIVATE", "PUBLIC", "INTERNAL", "PUBLIC", None])
        self.assertIn("are public: example-org/r1, example-org/r3; set report_to to notion or none", problem)

    def test_what_is_private_or_unknown_is_no_problem(self):
        self.assertEqual(self.problem(GITHUB, ["PRIVATE", "INTERNAL", None]), (None, True))

    def test_github_is_not_asked_when_nothing_goes_there(self):
        for to in (NONE, NOTION):
            self.assertEqual(self.problem(to, ["PUBLIC"]), (None, False))


if __name__ == "__main__":
    unittest.main()
