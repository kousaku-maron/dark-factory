"""Tests for orca/lib/closed_pr_links.py against a GitHub in memory that stands in for `gh api`."""
import collections
import contextlib
import io
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import closed_pr_links  # noqa: E402
import commit_status  # noqa: E402
import report_queue  # noqa: E402
from commit_status import CommitStatusError, marked_url  # noqa: E402

REPO, SHA, OTHER_SHA, PAGE = "example-org/example-app", "a" * 40, "b" * 40, "c" * 32
KEY = report_queue.key_of(REPO, 7, SHA)
PR_URL = f"https://github.com/{REPO}/pull/7"
PAGE_URL = f"https://app.notion.com/p/{PAGE}"
OpenPr = collections.namedtuple("OpenPr", "repo number head_sha")


class RelinkTest(unittest.TestCase):
    def setUp(self):
        self.prs = {7: "closed"}
        self.statuses = {SHA: [self.status()]}
        self.written = []   # (sha, what GitHub got)
        self.trouble = {}   # {part of an endpoint: the CommitStatusError it raises}
        self.reports = self.pages(KEY)
        patch = mock.patch.object(commit_status, "gh_api", self.gh_api)
        patch.start()
        self.addCleanup(patch.stop)

    @staticmethod
    def status(state="success", link=PR_URL, writer="example-bot", name="fixes"):
        return {"context": name, "state": state, "description": f"It is {state}", "target_url": marked_url(link, writer)}

    @staticmethod
    def pages(*keys):
        reports = {}
        for key in keys:
            reports = report_queue.sent(report_queue.add(reports, key), key, None, PAGE, "digest", "2026-12-28T10:00:00+00:00")
        return reports

    def gh_api(self, *args, stdin="", timeout=None, **_):
        endpoint = next(arg for arg in args if arg.startswith("/"))
        for part, error in self.trouble.items():
            if part in endpoint:
                raise error
        if "POST" in args:
            self.written.append((endpoint.rpartition("/")[2], json.loads(stdin)))
            return "{}"
        if "/pulls/" in endpoint:
            return json.dumps({"state": self.prs[int(endpoint.rpartition("/")[2])]})
        return json.dumps({"statuses": self.statuses[endpoint.split("/")[5]]})

    def relink(self, *open_prs, stop_at=float("inf")):
        """The keys that need no link any more."""
        self.said = io.StringIO()
        with contextlib.redirect_stderr(self.said):
            done = closed_pr_links.relink("example-bot", "fixes", self.reports, open_prs, stop_at)
        self.assertLessEqual(set(done.values()), {PAGE})
        return list(done)

    def test_only_the_link_changes_whatever_the_state(self):
        for state in commit_status.STATES:
            with self.subTest(state=state):
                self.statuses[SHA], self.written = [self.status("pending", name="other"), self.status(state)], []
                self.assertEqual(self.relink(), [KEY])
                self.assertEqual(self.written, [(SHA, self.status(state, PAGE_URL))])

    def test_an_open_pr_is_left_to_the_precheck(self):
        for opened, on_github in (([OpenPr(REPO, 7, OTHER_SHA)], "closed"), ([OpenPr(REPO, 8, SHA)], "closed"), ([], "open")):
            with self.subTest(opened=opened, on_github=on_github):
                self.prs[7] = on_github
                self.assertEqual((self.relink(*opened), self.written), ([], []))
        self.prs[7] = "closed"
        self.assertEqual(self.relink(OpenPr("example-org/example-lib", 7, SHA)), [KEY])
        self.assertEqual(len(self.written), 1)

    def test_a_status_of_somebody_else_or_with_the_link_is_done_and_not_written(self):
        for statuses in ([], [self.status(writer="other-bot")], [{**self.status(), "target_url": None}],
                         [{**self.status(), "target_url": PR_URL}], [self.status(name="other")], [self.status(link=PAGE_URL)]):
            with self.subTest(statuses=statuses):
                self.statuses[SHA] = statuses
                self.assertEqual((self.relink(), self.written), ([KEY], []))

    def test_a_refusal_ends_it_and_any_other_failure_is_for_a_later_run(self):
        second = report_queue.key_of(REPO, 8, OTHER_SHA)
        self.reports = self.pages(KEY, second)
        self.prs[8], self.statuses[OTHER_SHA] = "closed", [self.status()]
        for endpoint in (f"/commits/{SHA}", "/pulls/7", f"/statuses/{SHA}"):
            for refused, done in ((True, [KEY, second]), (False, [second])):
                with self.subTest(endpoint=endpoint, refused=refused):
                    self.trouble, self.written = {endpoint: CommitStatusError("boom", refused=refused)}, []
                    self.assertCountEqual(self.relink(), done)
                    self.assertEqual([sha for sha, _ in self.written], [OTHER_SHA])
                    self.assertIn(f"the closed {REPO}#7 ", self.said.getvalue())

    def test_an_answer_that_is_no_json_is_for_a_later_run(self):
        with mock.patch.object(commit_status, "gh_api", lambda *args, **how: ""):
            self.assertEqual(self.relink(), [])

    def test_open_prs_that_take_all_the_time_of_a_run_do_not_hold_up_a_closed_one_for_ever(self):
        numbers = range(100, 120)
        self.reports = self.pages(*(report_queue.key_of(REPO, n, f"{n:040d}") for n in numbers), KEY)
        for n in numbers:  # open, and nobody told relink so
            self.prs[n], self.statuses[f"{n:040d}"] = "open", [self.status()]
        clock, gh_api = [0], commit_status.gh_api

        def one_second(*args, **how):
            clock[0] += 1
            return gh_api(*args, **how)

        with mock.patch.object(commit_status, "gh_api", one_second), \
                mock.patch.object(closed_pr_links.time, "monotonic", lambda: clock[0]):
            self.assertTrue(any(self.relink(stop_at=clock[0] + 10) == [KEY] for _ in range(200)))
        self.assertEqual([sha for sha, _ in self.written], [SHA])

    def test_nothing_is_asked_after_stop_at(self):
        self.trouble = {"/": AssertionError("asked")}
        self.assertEqual(self.relink(stop_at=0), [])


if __name__ == "__main__":
    unittest.main()
