"""Tests for orca/lib/pr_checks.py: every check of the head of each PR is read, in as few calls as GitHub allows."""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from pr_checks import ChecksUnread, complete_contexts, head_contexts  # noqa: E402

REPO = "example-org/example-app"


def page(checks, start):
    end = start + 100
    return {"nodes": checks[start:end], "pageInfo": {"hasNextPage": end < len(checks), "endCursor": str(end)}}


def pr(sha, checks):
    rollup = None if checks is None else {"contexts": page(checks, 0)}
    return {"url": f"https://github.com/{REPO}/pull/1", "headRefOid": sha, "repository": {"nameWithOwner": REPO},
            "commits": {"nodes": [{"commit": {"statusCheckRollup": rollup}}]}}


def checks(count):
    return [{"__typename": "CheckRun", "name": f"job-{i}"} for i in range(count)]


class GitHub:
    def __init__(self, commits):
        self.commits, self.calls = commits, 0

    def __call__(self, query):
        self.calls += 1
        return {alias: {"object": sha in self.commits and {
                    "statusCheckRollup": {"contexts": page(self.commits[sha], int(after))}} or None}
                for alias, sha, after in re.findall(r'(\w+): repository\(.*?object\(oid: "(\w+)"\).*?after: "(\d+)"', query)}


class CompleteContextsTest(unittest.TestCase):
    def test_every_check_of_every_pr_is_there(self):
        sizes = {"a": 0, "b": 100, "c": 101, "d": 250}
        commits = {sha: checks(n) for sha, n in sizes.items()}
        nodes, github = {sha: pr(sha, all_checks) for sha, all_checks in commits.items()}, GitHub(commits)
        complete_contexts(nodes.values(), github)
        self.assertEqual({sha: head_contexts(node) for sha, node in nodes.items()}, commits)
        self.assertEqual(github.calls, 2)

    def test_a_head_without_checks_or_commits_has_none_and_asks_nothing(self):
        nodes, github = [pr("a", None), {**pr("a", None), "commits": {"nodes": []}}, {}], GitHub({})
        complete_contexts(nodes, github)
        self.assertEqual([head_contexts(node) for node in nodes], [[], [], []])
        self.assertEqual(github.calls, 0)

    def test_a_missing_rest_is_an_error(self):
        with self.assertRaisesRegex(ChecksUnread, f"the rest of the checks of https://github.com/{REPO}/pull/1"):
            complete_contexts([pr("a", checks(101))], GitHub({}))


if __name__ == "__main__":
    unittest.main()
