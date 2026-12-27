"""Tests for orca/lib/commit_status.py against a fake gh executable."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from commit_status import (  # noqa: E402
    CommitStatus,
    CommitStatusError,
    automation_of,
    find_status,
    marked_url,
    without_marks,
    write_commit_status,
)

REPO = "example-org/example-app"
SHA = "ABCDEF0123456789ABCDEF0123456789ABCDEF01"
PR_URL = f"https://github.com/{REPO}/pull/7"
STATUS = CommitStatus("pending", "検証しています", marked_url(PR_URL, "example-bot"))


def status_context(name, url):
    return {"__typename": "StatusContext", "context": name, "state": "PENDING", "targetUrl": url}


class ReadTest(unittest.TestCase):
    def setUp(self):
        self.mark = status_context("example-bot", marked_url(PR_URL, "example-bot"))
        self.nameless = status_context("odd", marked_url(PR_URL, ""))
        self.ci = [
            status_context("build", "https://example.com/build#status"),
            status_context("no-url", None),
            {"__typename": "CheckRun", "name": "example-bot", "detailsUrl": marked_url(PR_URL, "example-bot")},
        ]

    def test_a_marked_url_still_opens_the_pr_and_names_the_automation(self):
        self.assertEqual(self.mark["targetUrl"], f"{PR_URL}#automation-status=example-bot")
        self.assertEqual(automation_of(self.mark), "example-bot")
        self.assertEqual([automation_of(c) for c in self.ci], [None, None, None])

    def test_without_marks_leaves_what_no_automation_wrote(self):
        self.assertEqual(without_marks([self.mark, *self.ci, self.nameless]), self.ci)
        self.assertEqual(without_marks([self.mark]), [])

    def test_find_status_takes_a_commit_status_and_no_check_run(self):
        contexts = [*reversed(self.ci), self.mark]
        self.assertIs(find_status(contexts, "example-bot"), self.mark)
        self.assertIsNone(find_status(self.ci, "example-bot"))


class WriteTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="commit-status.")
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def gh(self, script):
        path = os.path.join(self.dir, "gh")
        with open(path, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\n" + script)
        os.chmod(path, 0o755)
        return path

    def error(self, gh_bin, **more):
        with self.assertRaises(CommitStatusError) as ctx:
            write_commit_status(REPO, SHA, "example-bot", STATUS, gh_bin=gh_bin, **more)
        return ctx.exception

    def test_what_github_gets(self):
        gh = self.gh(f'printf "%s\\n" "$@" > "{self.dir}/argv"\ncat > "{self.dir}/stdin"\necho "{{}}"\n')
        write_commit_status(REPO, SHA, "example-bot", STATUS, gh_bin=gh)
        with open(os.path.join(self.dir, "argv"), encoding="utf-8") as f:
            self.assertEqual(f.read().split("\n")[:-1], [
                "api", "--method", "POST", f"/repos/{REPO}/statuses/{SHA.lower()}", "--input", "-"])
        with open(os.path.join(self.dir, "stdin"), encoding="utf-8") as f:
            self.assertEqual(json.load(f), {
                "state": "pending", "description": "検証しています", "context": "example-bot",
                "target_url": f"{PR_URL}#automation-status=example-bot"})

    def test_an_answer_that_stays_the_same_is_refused_and_any_other_failure_is_not(self):
        for stderr, refused in (
                ("gh: Resource not accessible by personal access token (HTTP 403)", True),
                ("gh: Not Found (HTTP 404)", True),
                ("gh: No commit found for SHA (HTTP 422)", True),
                ("gh: API rate limit exceeded for user ID 1. (HTTP 403)", False),
                ("gh: You have exceeded a secondary Rate Limit. (HTTP 403)", False),
                ("gh: Bad credentials (HTTP 401)", False),
                ("gh: Server Error (HTTP 502)", False),
                ("error connecting to api.github.com", False),
                ("", False)):
            with self.subTest(stderr=stderr):
                error = self.error(self.gh(f"echo '{stderr}' >&2\nexit 1\n"))
                self.assertIs(error.refused, refused)
                self.assertIn(stderr, str(error))

    def test_a_gh_that_hangs_or_is_missing_is_not_refused(self):
        self.assertIs(self.error(self.gh("exec sleep 5\n"), timeout=0.1).refused, False)
        self.assertIs(self.error(os.path.join(self.dir, "missing")).refused, False)

    def test_an_argument_github_would_not_take_never_reaches_gh(self):
        gh = self.gh(f'touch "{self.dir}/called"\n')
        good = {"repo": REPO, "sha": SHA, "name": "example-bot", "state": "success", "description": "x" * 140}

        def write(repo, sha, name, state, description):
            write_commit_status(repo, sha, name, CommitStatus(state, description, PR_URL), gh_bin=gh)

        for field, values in {
                "repo": ("example-app", "../example-app", "example-org/..", "a/b/c", None),
                "sha": ("abc123", "zzzzzzz", "", None),
                "name": ("", "  ", None),
                "state": ("SUCCESS", "expected", "", None),
                "description": ("", "  ", "two\nlines", "ends with a break\n", "x" * 141, None)}.items():
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(CommitStatusError):
                    write(**{**good, field: value})
        self.assertFalse(os.path.exists(os.path.join(self.dir, "called")))
        write(**good)
        self.assertTrue(os.path.exists(os.path.join(self.dir, "called")))


if __name__ == "__main__":
    unittest.main()
