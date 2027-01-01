"""Which failed runs of GitHub Actions the precheck starts again by itself, and that it never does so twice.

The jobs have the shape that GitHub gave for real runs: a download that failed, a test that failed beside the job that only
sums up the others, and a job that got no machine.
"""
import os
import unittest

from test_ci_and_marks import in_run
from test_crazy_diamond import OTHER_REPO, REPO, BotHome, base_config, check, minutes_ago, pr_node, running
from test_jobs import JobCase, fix

INSTALL, TESTS, SUMMARY = "Install gitleaks 8.30.1", "Run ./dev/run-all.sh", "check-repo (ubuntu-latest)"
RULES = {REPO: {"setup_steps": ["Install gitleaks *", "Run actions/checkout@*"], "summary_jobs": [SUMMARY]}}
DAY = 24 * 60


def job(name, *failed, conclusion="failure", attempt=1, **more):
    """A job whose steps with these names failed."""
    steps = [{"name": "Set up job", "conclusion": "success"}, *({"name": n, "conclusion": conclusion} for n in failed),
             {"name": "Upload the result", "conclusion": "skipped"}]
    return {"name": name, "status": "completed", "conclusion": conclusion, "run_attempt": attempt, "runner_id": 1000018156,
            "steps": steps, **more}


def no_machine(name, conclusion="cancelled", attempt=1):
    return job(name, conclusion=conclusion, attempt=attempt, runner_id=0, steps=[])


PASSED = job("Workflow audit", conclusion="success")
SCAN, TEST = job("Secret scan", INSTALL), job("test (ubuntu-latest, 2)", TESTS)
SUM = job(SUMMARY, 'Run echo "test shards"')


class RerunHome(BotHome):
    def setUp(self):
        super().setUp()
        self.write_config(dict(base_config(), ci_reruns=RULES))

    def fail_with(self, runs, *, pr=1, **more):
        """PR pr with one failed check in each of these runs, {run id: jobs}."""
        self.set_prs(pr_node(pr, checks=[self.failed(run) for run in runs]), pr_node(3 - pr), runs={
            f"{REPO}/{run}": jobs for run, jobs in runs.items()}, **more)

    @staticmethod
    def failed(run, name=None, conclusion="FAILURE", suite="FAILURE"):
        url = f"https://github.com/{REPO}/actions/runs/{run}/job/1"
        return in_run({**check(name or f"job-{run}", conclusion), "detailsUrl": url}, suite, f"workflow-{run}")

    def cancel_in(self, run, *jobs, suite="FAILURE", beside=(), other_runs=None, **more):
        """PR 1 with this run, in which a job ended as cancelled and none as failed, and with the checks in beside."""
        self.set_prs(pr_node(1, checks=[self.failed(run, conclusion="CANCELLED", suite=suite), *beside]), pr_node(2),
                     runs={f"{REPO}/{n}": list(found) for n, found in {run: jobs, **(other_runs or {})}.items()}, **more)

    def started_again(self):
        """The ids of the runs in the order they were started again."""
        return [c["full_argv"][-1].split("/")[-2] for c in self.calls() if c["full_argv"][-1].endswith("/rerun-failed-jobs")]

    def reads(self):
        """How often the jobs of a run were read."""
        return len([c for c in self.calls() if "/jobs?" in c["full_argv"][-1]])

    def backdate(self, minutes):
        self.edit_state("reruns.json", lambda saved: [e.update(at=minutes_ago(minutes)) for e in saved.values()])

    def forget(self):
        """The next precheck sees the failures of PR 1 for the first time."""
        for name in ("reruns.json", "pending.json"):
            if self.state_file(name):
                os.remove(os.path.join(self.state, name))
        self.edit_state("seen.json", lambda seen: seen["prs"][f"{REPO}#1"].update(ci={}))


class Precheck(RerunHome):
    def test_without_the_setting_nothing_is_read_or_started(self):
        for reruns in ({}, {"ci_reruns": {OTHER_REPO: {"setup_steps": ["*"]}}, "repositories": [REPO, OTHER_REPO]}):
            with self.subTest(reruns):
                self.write_config({**base_config(), **reruns})
                self.fail_with({7: [SCAN]})
                [ev] = self.events()
                self.assertEqual((ev["kind"], ev["detail"]["new"]), ("ci_failed", ["job-7"]))
                self.assertFalse([c for c in self.calls() if "/actions/" in c["full_argv"][-1]])
                self.assertIsNone(self.state_file("reruns.json"))
                self.forget()

    def test_a_failed_setup_is_started_again_once_and_wakes_nobody(self):
        self.fail_with({7: [PASSED, SCAN]})
        self.assertIn(f"rerun: {REPO}#1: run 7: {INSTALL}", self.assert_quiet().stdout)
        self.assert_quiet()  # GitHub still shows the old attempt
        self.fail_with({7: [PASSED, dict(SCAN, run_attempt=2, status="queued", conclusion=None, steps=[])]})
        self.assert_quiet()
        self.set_prs(pr_node(1, checks=[running("job-7")]), pr_node(2))
        self.assert_quiet()
        self.set_prs(pr_node(1, checks=[check("job-7", "SUCCESS")]), pr_node(2))
        self.assert_quiet()
        self.assertEqual(self.started_again(), ["7"])

    def test_what_fails_again_goes_to_a_worker(self):
        self.fail_with({7: [SCAN]})
        self.assert_quiet()
        self.fail_with({7: [PASSED, dict(SCAN, run_attempt=2)]})
        self.assertEqual([e["detail"]["new"] for e in self.events()], [["job-7"]])
        self.assertEqual(self.started_again(), ["7"])

    def test_a_run_that_somebody_else_started_again_goes_to_a_worker(self):
        self.fail_with({7: [dict(SCAN, run_attempt=2)]})
        self.assertEqual(len(self.events()), 1)
        self.assertEqual(self.started_again(), [])

    def test_which_failures_are_started_again(self):
        for name, jobs, again in (
                ("a setup step beside the summary", [SCAN, SUM], True),
                ("no machine, as GitHub ends it after 15 minutes", [no_machine("test (macos-latest, 1/2)"), SUM], True),
                ("no machine at once", [no_machine("Secret scan", "failure")], True),
                ("no machine and a setup step", [no_machine("test"), SCAN], True),
                ("a test", [TEST, SUM], False),
                ("a setup step in one job and a test in another", [SCAN, TEST], False),
                ("a setup step and another step in one job", [job("Secret scan", INSTALL, "Send the report")], False),
                ("no machine for one job and a test in another", [no_machine("test"), TEST], False),
                ("a job that was cancelled in a test", [SCAN, job("test", TESTS, conclusion="cancelled")], False),
                ("a job that failed without a failed step", [job("test")], False),
                ("only the summary", [PASSED, SUM], False),
                ("a run with more jobs than one answer has", [SCAN, *[PASSED] * 100], False),
                ("a run that still has a job to do", [SCAN, dict(PASSED, status="in_progress", conclusion=None)], False)):
            with self.subTest(name):
                self.fail_with({7: jobs})
                before = len(self.started_again())
                self.assertEqual(self.precheck().returncode, 1 if again else 0)
                self.assertEqual(len(self.started_again()) - before, int(again))
                self.forget()

    def test_the_failures_of_another_run_wait_for_the_one_that_was_started_again(self):
        self.fail_with({7: [SCAN], 8: [TEST, SUM]})
        self.assert_quiet()
        self.assertEqual(self.started_again(), ["7"])
        self.set_prs(pr_node(1, checks=[running("job-7"), self.failed(8)]), pr_node(2))
        self.assert_quiet()
        self.set_prs(pr_node(1, checks=[check("job-7", "SUCCESS"), self.failed(8)]), pr_node(2))
        self.assertEqual([[f["name"] for f in e["detail"]["failed"]] for e in self.events()], [["job-8"]])

    def test_the_third_failure_of_a_step_in_7_days_goes_to_a_worker(self):
        for run, pr in ((7, 1), (8, 2)):
            self.fail_with({run: [SCAN]}, pr=pr)
            self.assert_quiet()
        self.fail_with({9: [SCAN]})
        self.assertEqual(len(self.events()), 1)
        self.assertEqual(self.started_again(), ["7", "8"])

    def test_a_failure_of_the_second_attempt_counts_too(self):
        self.fail_with({7: [SCAN]})
        self.assert_quiet()
        self.fail_with({7: [dict(SCAN, run_attempt=2)]})
        self.events()
        self.fail_with({8: [SCAN]}, pr=2)
        self.assertEqual(len(self.events()), 1)

    def test_other_steps_and_older_failures_do_not_count(self):
        for run in (7, 8):
            self.fail_with({run: [job("Secret scan", INSTALL if run == 7 else "Run actions/checkout@1")]}, pr=run - 6)
            self.assert_quiet()
        self.fail_with({9: [SCAN]})
        self.assert_quiet()
        self.backdate(7 * DAY + 1)
        self.fail_with({10: [SCAN]})
        self.assert_quiet()
        self.assertEqual(self.started_again(), ["7", "8", "9", "10"])
        self.assertEqual(list(self.state_file("reruns.json")), [f"{REPO}/10/1"])

    def test_a_start_that_never_arrived_is_not_repeated(self):
        """As when the precheck dies after it saved the entry, or GitHub refuses."""
        self.fail_with({7: [SCAN]}, refuse_reruns="gh: Forbidden (HTTP 403)")
        self.assertIn("run 7 could not be started again", self.assert_quiet().stderr)
        self.assert_quiet()
        self.backdate(11)
        self.assertEqual(len(self.events()), 1)
        self.assertEqual(self.started_again(), ["7"])

    def test_a_run_that_cannot_be_read_goes_to_a_worker(self):
        self.fail_with({7: [SCAN]})
        self.set_prs(*self.fx["prs"], runs={})
        r = self.precheck()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("the jobs of run 7 cannot be read", r.stderr)

    def test_a_held_an_excluded_and_an_ignored_pr_are_left_alone(self):
        self.fail_with({7: [SCAN]})
        for more in ({"exclude": {"branches": ["feature/1"]}}, {"actions": {"ci_failed": "ignore"}}):
            self.write_config({**base_config(), "ci_reruns": RULES, **more})
            self.assert_quiet()
            self.forget()
        self.write_config({**base_config(), "ci_reruns": RULES})
        self.assertEqual(self.run_script("state.py", "hold", REPO, "1", "--for", "1h").returncode, 0)
        self.assert_quiet()
        self.assertEqual(self.started_again(), [])
        self.run_script("state.py", "release", REPO, "1")
        self.assert_quiet()
        self.assertEqual(self.started_again(), ["7"])


class OnlyCancelled(RerunHome):
    """GitHub ends a job that got no machine as cancelled, and its run as failed. No check of such a run failed."""

    def test_it_is_started_again_once(self):
        self.cancel_in(7, PASSED, no_machine("test"))
        self.assertIn(f"rerun: {REPO}#1: run 7: no machine for a job", self.assert_quiet().stdout)
        self.assert_quiet()  # GitHub still shows the old attempt
        self.cancel_in(7, PASSED, no_machine("test", attempt=2))
        for minutes in (0, 11, 7 * DAY + 1):
            self.backdate(minutes)
            self.assert_quiet()
        self.assertEqual(self.started_again(), ["7"])

    def test_which_runs_are_not_started_again(self):
        for name, jobs, suite in (
                ("somebody or a new push cancelled the whole run", [no_machine("test")], "CANCELLED"),
                ("a job was cancelled in a test", [job("test", TESTS, conclusion="cancelled")], "FAILURE"),
                ("one job got no machine, and another was cancelled in a test",
                 [no_machine("test"), job("test 2", TESTS, conclusion="cancelled")], "FAILURE"),
                ("somebody else started it again", [no_machine("test", attempt=2)], "FAILURE"),
                ("the run has not ended", [no_machine("test")], None)):
            with self.subTest(name):
                self.cancel_in(7, *jobs, suite=suite)
                self.assert_quiet()
                self.assertEqual(self.started_again(), [])
                self.forget()

    def test_a_check_that_a_later_run_replaced_does_not_count(self):
        later = {**self.failed(8, "job-7", "SUCCESS", "SUCCESS"), "startedAt": "2027-01-01T02:00:00Z"}
        later["checkSuite"]["workflowRun"]["workflow"]["name"] = "workflow-7"
        self.cancel_in(7, no_machine("test"), beside=[later])
        self.assert_quiet()
        self.assertEqual(self.reads(), 0)

    def test_a_run_that_is_decided_is_not_read_again(self):
        for name, jobs, more in (
                ("left alone", [job("test", TESTS, conclusion="cancelled")], {}),
                ("started again by somebody else", [no_machine("test", attempt=2)], {}),
                ("GitHub refused", [no_machine("test")], {"refuse_reruns": "gh: Forbidden (HTTP 403)"})):
            with self.subTest(name):
                self.cancel_in(7, *jobs, **more)
                self.assert_quiet()
                self.backdate(11)
                before = self.reads()
                for _ in range(3):
                    self.assert_quiet()
                self.assertEqual((before > 0, self.reads()), (True, before))
                self.forget()

    def test_a_run_that_could_not_be_read_is_read_again(self):
        self.cancel_in(7, no_machine("test"))
        self.set_prs(*self.fx["prs"], runs={})
        self.assertIn("the jobs of run 7 cannot be read", self.assert_quiet().stderr)
        self.cancel_in(7, no_machine("test"))
        self.assert_quiet()
        self.assertEqual(self.started_again(), ["7"])

    def test_a_failure_in_another_run_waits_for_it(self):
        self.cancel_in(7, no_machine("test"), beside=[self.failed(8)], other_runs={8: [TEST]})
        self.assert_quiet()
        self.assertEqual(self.started_again(), ["7"])
        self.set_prs(pr_node(1, checks=[check("job-7", "SUCCESS"), self.failed(8)]), pr_node(2))
        self.assertEqual([e["detail"]["new"] for e in self.events()], [["job-8"]])

    def test_a_run_whose_failure_a_worker_got_is_not_started_again_later(self):
        """Its failed check decides, and the cancelled one beside it does not open the question again."""
        self.cancel_in(7, no_machine("test"), TEST, beside=[self.failed(7, "gate")])
        self.assertEqual(len(self.events()), 1)
        os.remove(os.path.join(self.state, "reruns.json"))  # as after 7 days
        reads = self.reads()
        self.cancel_in(7, no_machine("test"), SUM, beside=[self.failed(7, "gate")])
        self.assert_quiet()
        self.assertEqual((self.reads(), self.started_again()), (reads, []))


class Config(RerunHome):
    def test_what_is_wrong_is_named(self):
        for reruns, problem in (
                ("yes", "ci_reruns: must be a mapping"),
                ({OTHER_REPO: {}}, f"ci_reruns.{OTHER_REPO}: not one of repositories"),
                ({REPO: "yes"}, f"ci_reruns.{REPO}: must be a mapping"),
                ({REPO: {"steps": ["x"]}}, f"ci_reruns.{REPO}.steps: unknown key"),
                ({REPO: {"setup_steps": "x"}}, f"ci_reruns.{REPO}.setup_steps: must be a list of names")):
            with self.subTest(problem):
                self.write_config(dict(base_config(), ci_reruns=reruns))
                r = self.precheck()
                self.assertEqual(r.returncode, 10, r.stdout)
                self.assertIn(problem, r.stdout)


class Jobs(JobCase, RerunHome):
    """What dark-factory sees."""

    def setUp(self):
        super().setUp()
        self.write_config(dict(base_config(), ci_reruns=RULES))
        self.fail_with({7: [SCAN]})

    def test_a_look_starts_nothing_and_offers_no_worker(self):
        before = self.saved()
        self.assertEqual(self.states("--look"), {fix(1): "blocked"})
        self.assertEqual((self.started_again(), self.saved()), ([], before))

    def test_a_scan_starts_it_once_and_hands_over_what_fails_again(self):
        for _ in range(2):
            self.assertEqual(self.states(), {fix(1): "blocked"})
        self.fail_with({7: [dict(SCAN, run_attempt=2)]})
        for _ in range(2):
            self.assertEqual(self.states(), {fix(1): "ready"})
        self.take(fix(1))
        self.assertEqual(self.agent_run()[0], [f"{REPO}#1"])
        self.assertEqual(self.started_again(), ["7"])


if __name__ == "__main__":
    unittest.main()
