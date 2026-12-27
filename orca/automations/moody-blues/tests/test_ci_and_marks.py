"""How moody-blues judges the CI of a PR: from every check, however many there are, and never from a mark, which is a
commit status that an Automation wrote. The scripts run against tests/fake_gh.py.
"""
import json
import os
import unittest

from test_moody_blues import OTHER_REPO, REPO, SHA1, SHA2, SHA3, check_run, model, pr_node, status_ctx
from test_refusals import KEY, ScriptCase
from commit_status import marked_url

NOT_GREEN = "its checks are not green"
STILL_RUN = "its checks still run"
READY = "ready: starts next"
RUNNING = check_run("ci", None, status="IN_PROGRESS")
FAILED = check_run("ci", "FAILURE")
CI = {
    "green": [[check_run("ci"), check_run("lint", "SKIPPED"), status_ctx("build")]],
    "pending": [[check_run("lint"), RUNNING], [status_ctx("build", "PENDING")], [status_ctx("build", "EXPECTED")],
                [FAILED, RUNNING]],
    "failed": [[check_run("lint"), FAILED], [status_ctx("build", "FAILURE")], [status_ctx("build", "ERROR")]],
    "none": [[]],
}


def mark(automation, state):
    return {**status_ctx(automation, state), "targetUrl": marked_url(f"https://github.com/{REPO}/pull/1", automation)}


def passed(count):
    return [check_run(f"job-{i}") for i in range(count)]


class Judgment(unittest.TestCase):
    def ci(self, contexts, rollup_state=None):
        return model.parse_pr(pr_node(1, contexts=contexts, rollup_state=rollup_state)).ci

    def test_a_mark_changes_nothing(self):
        for expected, cases in CI.items():
            for contexts in cases:
                self.assertEqual(self.ci(contexts), expected)
                for automation in ("moody-blues", "crazy-diamond"):
                    for state in ("PENDING", "FAILURE", "ERROR", "SUCCESS"):
                        with self.subTest(contexts=contexts, automation=automation, state=state):
                            one = mark(automation, state)
                            self.assertEqual(self.ci([one, *contexts], rollup_state=state), expected)
                            self.assertEqual(self.ci([*contexts, one], rollup_state=state), expected)

    def test_a_status_with_the_name_of_an_automation_and_another_url_counts(self):
        for state, expected in (("PENDING", "pending"), ("FAILURE", "failed"), ("SUCCESS", "green")):
            with self.subTest(state=state):
                self.assertEqual(self.ci([check_run("ci"), status_ctx("moody-blues", state)]), expected)


class Precheck(ScriptCase):
    def setUp(self):
        super().setUp()
        self.seed_seen()

    def precheck(self, *nodes, **more):
        """({key: what the PR waits for}, the number of GraphQL calls) of a run."""
        self.github(*nodes, **more)
        for path in (self.log, os.path.join(self.home, "state", "moody-blues", "pending.json")):
            if os.path.exists(path):
                os.remove(path)
        r = self.run_script("precheck.py")
        self.assertIn(r.returncode, (0, 1), r.stderr)
        calls = sum(argv[:2] == ["api", "graphql"] for argv in self.read_calls())
        heads = json.loads(self.run_script("state.py", "show").stdout)["heads"]["prs"]
        return {key: head["waiting"] for key, head in heads.items()}, calls

    def test_a_pr_with_green_ci_and_a_pending_mark_is_verified(self):
        self.github(pr_node(1, contexts=[check_run("ci"), mark("moody-blues", "PENDING")], rollup_state="PENDING"))
        r = self.run_script("precheck.py")
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(os.path.join(self.home, "state", "moody-blues", "pending.json"), encoding="utf-8") as f:
            prs = json.load(f)["prs"]
        self.assertEqual([(pr["key"], pr["ci"]) for pr in prs], [(KEY, "green")])

    def test_the_checks_after_the_first_page_count_and_a_mark_there_does_not(self):
        for page in (2, 3):
            before = passed(100 * (page - 1))
            for last, waiting in (
                    (FAILED, NOT_GREEN),
                    (RUNNING, STILL_RUN),
                    (mark("crazy-diamond", "FAILURE"), READY),
                    (mark("moody-blues", "PENDING"), READY)):
                with self.subTest(page=page, last=last):
                    self.assertEqual(self.precheck(pr_node(1, contexts=[*before, last])), ({KEY: waiting}, page))

    def test_up_to_100_checks_take_no_further_call(self):
        self.assertEqual(self.precheck(pr_node(1, contexts=passed(100)), pr_node(2, has_rollup=False),
                                       pr_node(3, has_commits=False))[1], 1)

    def test_one_call_reads_the_next_page_of_every_pr(self):
        self.write_config(f"repositories:\n  - {REPO}\n  - {OTHER_REPO}\n")
        waiting, calls = self.precheck(
            pr_node(1, sha=SHA1, contexts=[*passed(250), FAILED]), pr_node(2, sha=SHA2, contexts=passed(150)),
            pr_node(3, sha=SHA3, repo=OTHER_REPO, contexts=[*passed(120), RUNNING]), pr_node(4, sha="4444444"),
            repos=[REPO, OTHER_REPO])
        self.assertEqual(waiting, {KEY: NOT_GREEN, f"{REPO}#2": READY, f"{OTHER_REPO}#3": STILL_RUN,
                                   f"{REPO}#4": READY})
        self.assertEqual(calls, 3)

    def test_nothing_is_judged_when_the_rest_of_the_checks_is_missing(self):
        for commit in (None, {}, {"statusCheckRollup": None}):
            with self.subTest(commit=commit):
                self.github(pr_node(1, contexts=passed(101)), commits={SHA1: commit})
                self.assert_stops(12, "api", "GitHub did not give the rest of the checks of "
                                             f"https://github.com/{REPO}/pull/1")


if __name__ == "__main__":
    unittest.main()
