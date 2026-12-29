"""Tests for orca/lib/repo_visibility.py against a fake gh executable."""
import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from repo_visibility import is_private, read_visibility  # noqa: E402

APP, LIB = "example-org/example-app", "example-org/example-lib"


class ReadVisibilityTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="visibility.")
        self.addCleanup(tmp.cleanup)
        self.dir, self.gh = tmp.name, os.path.join(tmp.name, "gh")

    def read(self, script, *repos, **how):
        """(What it read, what it warned)."""
        with open(self.gh, "w", encoding="utf-8") as f:
            f.write(f'#!/bin/sh\necho "$*" >> "{self.dir}/calls"\n' + script)
        os.chmod(self.gh, 0o755)
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            return read_visibility(repos, gh_bin=self.gh, **how), stderr.getvalue()

    def answer(self, *visibilities, code=0):
        data = {f"r{i}": v and {"visibility": v} for i, v in enumerate(visibilities)}
        return f"cat <<'END'\n{json.dumps({'data': data})}\nEND\necho 'gh: Could not resolve' >&2\nexit {code}\n"

    def calls(self):
        with open(os.path.join(self.dir, "calls"), encoding="utf-8") as f:
            return f.read()

    def test_one_call_asks_for_every_repository_once(self):
        found, warned = self.read(self.answer("PUBLIC", "INTERNAL"), APP, LIB, APP)
        self.assertEqual((found, warned), ({APP: "PUBLIC", LIB: "INTERNAL"}, ""))
        self.assertEqual(self.calls(), (
            "api graphql -f query=query {\n"
            '  r0: repository(owner: "example-org", name: "example-app") { visibility }\n'
            '  r1: repository(owner: "example-org", name: "example-lib") { visibility }\n}\n'))

    def test_a_repository_that_is_not_found_does_not_hide_the_others(self):
        found, warned = self.read(self.answer(None, "PRIVATE", code=1), LIB, APP)
        self.assertEqual(found, {APP: "PRIVATE"})
        self.assertIn(f"whether {LIB} is private: gh: Could not resolve", warned)

    def test_nothing_is_known_and_nothing_raised_when_gh_gives_no_answer(self):
        for script in ("exit 1\n", "echo not json\n", "echo '[]'\n", "echo '{\"data\": null}'\n", "echo '{\"data\": [1]}'\n",
                       "echo '{\"data\": {\"r0\": [1]}}'\n", "echo '{\"data\": {\"r0\": {\"visibility\": 1}}}'\n",
                       "printf '\\377'\n"):
            with self.subTest(script=script):
                found, warned = self.read(script, APP)
                self.assertEqual(found, {})
                self.assertIn(f"warning: GitHub does not say whether {APP} is private", warned)

    def test_a_gh_that_hangs_or_is_missing(self):
        started = time.monotonic()
        found, warned = self.read("exec sleep 9\n", APP, timeout=0.2)
        self.assertEqual(found, {})
        self.assertIn("did not answer in 0.2s", warned)
        self.assertLess(time.monotonic() - started, 5)
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(read_visibility([APP], gh_bin=os.path.join(self.dir, "missing")), {})
        self.assertIn("cannot run gh", stderr.getvalue())

    def test_no_repository_costs_no_call(self):
        self.assertEqual(self.read("exit 1\n"), ({}, ""))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "calls")))

    def test_only_what_is_known_to_be_private_is(self):
        for visibility, private in (("PRIVATE", True), ("INTERNAL", True), ("PUBLIC", False), (None, False), ("private", False),
                                    ("LIMITED", False)):
            with self.subTest(visibility=visibility):
                self.assertIs(is_private(visibility), private)


if __name__ == "__main__":
    unittest.main()
