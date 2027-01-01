"""What crazy-diamond takes for the CI of a PR: every check, however many there are, and never a mark, which is a commit
status that an Automation wrote. The scripts run against tests/fake_gh.py.
"""
import json
import os
import sys
import unittest

from test_crazy_diamond import REPO, SCRIPTS, BotHome, check, comment, pr_node, running

sys.path.insert(0, SCRIPTS)
import ci_wait  # noqa: E402
from commit_status import marked_url  # noqa: E402
from github import GhError  # noqa: E402

KEY = f"{REPO}#1"
PASSED = check("ci", "SUCCESS")
AUTOMATIONS = ("crazy-diamond", "moody-blues")
STATES = ("PENDING", "FAILURE", "ERROR", "SUCCESS")


def mark(automation, state):
    return {"__typename": "StatusContext", "context": automation, "state": state, "description": "",
            "targetUrl": marked_url(f"https://github.com/{REPO}/pull/1", automation)}


def every_mark():
    return [[mark(automation, state) for automation in AUTOMATIONS] for state in STATES] + [
        [mark("crazy-diamond", "PENDING"), mark("moody-blues", "FAILURE")]]


def in_run(c, conclusion, workflow="CI"):
    """The check as a job of a GitHub Actions run that ended with this conclusion, or that has not ended (None)."""
    return {**c, "startedAt": "2027-01-01T01:13:01Z", "checkSuite": {
        "status": "COMPLETED" if conclusion else "IN_PROGRESS", "conclusion": conclusion, "app": {"slug": "github-actions"},
        "workflowRun": {"event": "pull_request", "workflow": {"name": workflow}}}}


def passed(count):
    return [check(f"job-{i}", "SUCCESS") for i in range(count)]


class Precheck(BotHome):
    def outcome(self, checks, **pr):
        """What a precheck makes of PR 1 with these checks, from the state the test began with."""
        for name in ("pending.json", "processing.json"):
            if os.path.exists(os.path.join(self.state, name)):
                os.remove(os.path.join(self.state, name))
        for name, data in self.before.items():
            self.edit_state(name, lambda d, data=data: (d.clear(), d.update(data)))
        self.set_prs(pr_node(1, checks=checks, **pr), pr_node(2))
        r = self.precheck()
        self.assertIn(r.returncode, (0, 1), r.stderr)
        head = {k: v for k, v in self.state_file("heads.json")["prs"][KEY].items() if k not in ("checks_since",)}
        return (r.returncode, r.stdout, (self.state_file("pending.json") or {}).get("events"), head,
                self.state_file("seen.json")["prs"][KEY], self.state_file("outlook.json")["prs"][KEY])

    def setUp(self):
        super().setUp()
        self.before = {name: self.state_file(name) for name in ("seen.json", "heads.json")}

    def test_a_mark_changes_nothing(self):
        """Neither the start of a fix, nor the wait for the other checks, nor that nothing is left to do."""
        for ci in ([], [PASSED], [check("lint")], [PASSED, running("test")], [check("lint"), running("test")]):
            for pr in ({}, {"mergeable": "CONFLICTING"}, {"comments": [comment("C1")]}):
                expected = self.outcome(ci, **pr)
                for marks in every_mark():
                    with self.subTest(ci=[c["name"] for c in ci], pr=pr, marks=[(m["context"], m["state"]) for m in marks]):
                        self.assertEqual(self.outcome([marks[0], *ci, marks[1]], **pr), expected)

    def test_with_green_ci_nothing_is_left_beside_a_pending_and_a_failed_mark(self):
        code, _, events, head, seen, outlook = self.outcome(
            [PASSED, mark("crazy-diamond", "PENDING"), mark("moody-blues", "FAILURE")])
        self.assertEqual((code, events, head["due"], seen["ci"]["reported"]), (1, None, None, []))
        self.assertEqual((outlook["work"], outlook["ci"]), (None, False))

    def test_a_status_with_the_name_of_an_automation_and_another_url_counts(self):
        self.set_prs(pr_node(1, checks=[dict(mark("moody-blues", "FAILURE"), targetUrl="https://ci.example.com/1")]))
        [ev] = self.events()
        self.assertEqual(ev["detail"]["new"], ["moody-blues"])

    def test_a_job_that_failed_in_a_cancelled_run_wakes_nobody(self):
        """As the job that collects the results of the others does when someone cancels the run."""
        code, _, events, head, seen, outlook = self.outcome(
            [in_run(check("test", "CANCELLED"), "CANCELLED"), in_run(check("gate"), "CANCELLED")])
        self.assertEqual((code, events, head["due"], seen["ci"]["reported"]), (1, None, None, []))
        self.assertEqual((outlook["work"], outlook["ci"]), (None, False))

    def test_a_failure_in_another_run_counts_beside_a_cancelled_run(self):
        real = {**check("lint"), "detailsUrl": "https://example.com/runs/real"}
        for name in ("lint", "gate"):  # gate: both runs have a job of this name
            with self.subTest(name):
                _, _, events, *_ = self.outcome(
                    [in_run(check("gate"), "CANCELLED"), in_run({**real, "name": name}, "FAILURE", "Nightly")])
                self.assertEqual([e["detail"]["failed"] for e in events], [[{"name": name, "url": real["detailsUrl"]}]])

    def test_a_cancelled_job_in_a_run_that_failed_hides_no_failure(self):
        _, _, events, *_ = self.outcome([in_run(check("test", "CANCELLED"), "FAILURE"), in_run(check("gate"), "FAILURE")])
        self.assertEqual([e["detail"]["new"] for e in events], [["gate"]])

    def test_a_cancelled_suite_that_is_no_run_hides_no_failure(self):
        """Another app puts checks that have nothing to do with each other in one suite."""
        _, _, events, *_ = self.outcome([{**check("lint"), "checkSuite": {
            "status": "COMPLETED", "conclusion": "CANCELLED", "app": {"slug": "other"}, "workflowRun": None}}])
        self.assertEqual([e["detail"]["new"] for e in events], [["lint"]])

    def test_a_failure_waits_until_its_run_has_a_result(self):
        """The last job of a run ends some seconds before the run does, and only then GitHub says that it was cancelled."""
        code, _, events, head, seen, _ = self.outcome([in_run(check("gate"), None)])
        self.assertEqual((code, events, head["due"], seen["ci"]["reported"]), (1, None, "ci_failed", []))
        for conclusion, new in (("CANCELLED", []), ("FAILURE", [["gate"]])):
            with self.subTest(conclusion):
                _, _, events, *_ = self.outcome([in_run(check("gate"), conclusion)])
                self.assertEqual([e["detail"]["new"] for e in events or []], new)

    def test_the_checks_after_the_first_page_count_and_a_mark_there_does_not(self):
        for page in (2, 3):
            before = passed(100 * (page - 1))
            for last, events, due in ((check("late"), ["ci_failed"], None), (running("late"), [], "ci"),
                                      (mark("moody-blues", "FAILURE"), [], None)):
                with self.subTest(page=page, last=last):
                    calls = len(self.calls())
                    _, _, got, head, _, _ = self.outcome([*before, last])
                    self.assertEqual(([e["kind"] for e in got or []], head["due"]), (events, due))
                    self.assertEqual(len(self.calls()) - calls, page)

    def test_up_to_100_checks_take_no_further_call(self):
        calls = len(self.calls())
        self.outcome(passed(100))
        self.assertEqual(len(self.calls()) - calls, 1)

    def test_nothing_is_judged_when_the_rest_of_the_checks_is_missing(self):
        self.set_prs(pr_node(1, checks=passed(101)), gone=["sha1"])
        r = self.precheck()
        self.assertEqual(r.returncode, 12, r.stdout + r.stderr)
        self.assertIn(f"GitHub did not give the rest of the checks of https://github.com/{REPO}/pull/1", r.stdout)


class WaitChecks(BotHome):
    def wait(self, checks):
        self.set_prs(pr_node(1, checks=checks))
        r = self.run_script("state.py", "wait-checks", "--repo", REPO, "--pr", "1")
        return r.returncode, json.loads(r.stdout)

    def test_it_ends_beside_any_mark(self):
        for marks in every_mark():
            with self.subTest(marks=marks):
                self.assertEqual(self.wait([PASSED, *marks]), (0, {"result": "passed", "checks": []}))
                self.assertEqual(self.wait([*marks, PASSED, check("lint")]), (1, {
                    "result": "failed", "checks": [{"name": "lint", "url": "https://example.com/runs/lint"}]}))

    def test_wrong_arguments_are_refused(self):
        for args in ((), ("--repo", REPO), ("--repo", "nope", "--pr", "1"), ("--repo", REPO, "--pr", "x")):
            with self.subTest(args=args):
                self.assertEqual(self.run_script("state.py", "wait-checks", *args).returncode, 2)


class Clock:
    """A clock that only sleep() moves, and the answers of GitHub in order; the last one stays."""

    def __init__(self):
        self.now = 0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    @staticmethod
    def reads(answers):
        left = list(answers)

        def read():
            answer = left.pop(0) if len(left) > 1 else left[0]
            if isinstance(answer, Exception):
                raise answer
            return answer
        return read


class Wait(unittest.TestCase):
    RUNS, GREEN = [{"name": "ci", "bucket": "pending", "link": ""}], [{"name": "ci", "bucket": "pass", "link": ""}]

    def wait(self, *answers):
        clock = Clock()
        return ci_wait.wait(clock.reads(answers), clock, clock.sleep)[0], clock.now

    def test_it_waits_for_the_last_check(self):
        self.assertEqual(self.wait(self.RUNS, self.RUNS, self.GREEN), ("passed", 20))

    def test_a_push_whose_checks_are_not_listed_yet_is_not_passed(self):
        self.assertEqual(self.wait([], [], self.RUNS, self.GREEN), ("passed", 30))
        self.assertEqual(self.wait([]), ("none", 60))

    def test_it_ends_before_the_time_an_agent_may_give_a_command(self):
        self.assertEqual(self.wait(self.RUNS), ("running", 540))

    def test_one_failed_call_is_no_answer(self):
        error = GhError("api", "x")
        self.assertEqual(self.wait(self.RUNS, error, error, self.GREEN), ("passed", 30))
        with self.assertRaises(GhError):
            self.wait(self.RUNS, error, error, error, self.GREEN)


if __name__ == "__main__":
    unittest.main()
