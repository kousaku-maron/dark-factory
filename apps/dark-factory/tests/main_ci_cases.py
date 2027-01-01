"""What test-stuck.sh checks with the built command about CI that stays red on the default branch."""
import time

import stuck_cases
from stuck_cases import LEAVE, RERUN, WITHDRAWN

REPORT = "issue を立てる"
CHECK = 900
REPOSITORY = "OWNER/my-app"
LINK = f"https://github.com/{REPOSITORY}/actions/runs/"
RERAN = "POST repos/OWNER/my-app/actions/runs/{}/rerun"
OPENED = "POST repos/OWNER/my-app/issues title=CI が落ちたまま: check.yml (main) assignees[]=owner"
NO_RUNNER = {"name": "test (macos)", "conclusion": "cancelled", "runner_id": 0}
BROKEN = {"name": "test (ubuntu)", "conclusion": "failure", "runner_id": 5}
# The job of BROKEN in a later run.
GREEN = {**BROKEN, "conclusion": "success"}
WAITED = {**NO_RUNNER, "name": "test (ubuntu)"}
MACOS_BROKEN = {**BROKEN, "name": "test (macos)"}
MACOS_GREEN = {**GREEN, "name": "test (macos)"}
# It had a runner and was cancelled, as fail-fast does to the other jobs when one fails.
MACOS_STOPPED = {**MACOS_BROKEN, "conclusion": "cancelled"}


def hours_ago(hours):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - hours * 3600))


def run(number, conclusion="failure", *jobs, **changes):
    """A run of a workflow as GitHub shows it. One without a conclusion is not over."""
    jobs = list(jobs) or [BROKEN if conclusion == "failure" else {"name": "test (ubuntu)", "conclusion": conclusion, "runner_id": 5}]
    return {"id": number, "workflow_id": CHECK, "head_sha": f"{number:07x}", "head_branch": "main", "event": "push",
            "status": "completed" if conclusion else "in_progress", "conclusion": conclusion,
            "created_at": hours_ago(2),
            "jobs": [{"name": "lint", "conclusion": "success", "runner_id": 4}, *jobs], **changes}


def workflow(*runs, number=CHECK, path="check.yml", **changes):
    return {"id": number, "name": "CI", "path": f".github/workflows/{path}", "state": "active",
            "runs": [dict(r, workflow_id=number) for r in runs], **changes}


def issue(*runs, by="Bot", association="NONE", text="It failed.", **changes):
    return {"user": {"type": by}, "author_association": association, "updated_at": hours_ago(1), "body": " ".join([text, *(f"Run: {LINK}{r}." for r in runs)]), **changes}


class Case(stuck_cases.Case):
    def ci(self, *runs, issues=(), **changes):
        """A factory whose repository has one workflow, with these runs on main."""
        f = self.factory()
        with f.change() as world:
            world["workflows"] = [workflow(*runs)]
            world["open_issues"] = list(issues)
            world.update(changes)
        return f

    def asked_about_ci(self, *runs, **more):
        f = self.ci(*(runs or [run(1, "success"), run(2)]), **more)
        f.after_an_hour()
        self.assertIn("Asked on item 1", f.next())
        return f

    def add(self, f, *runs):
        with f.change() as world:
            world["workflows"][0]["runs"].extend(runs)


class Asking(Case):
    def assert_not_asked(self, f):
        f.after_an_hour()
        self.assertEqual(f.next(), "")
        self.assertEqual(f.world["items"], {})

    def test_it_is_asked_after_an_hour_and_only_once(self):
        f = self.ci(run(1, "success"), run(2))
        f.turn()
        self.assert_a_look_adds_the_time_since_the_last(f, "main_ci")
        self.assertEqual(f.next("--peek"), "")
        f.after_an_hour()
        self.assertIn("something to ask the owner", f.next("--peek"))
        self.assertIn("Asked on item 1 about OWNER/my-app workflow 900", f.next())
        self.assertEqual(f.asked(), [[RERUN, REPORT, LEAVE]])
        self.assertEqual(f.item()["item"]["title"], "落ちたままの CI: OWNER/my-app check.yml (main)")
        text = f.item()["events"][1]["data"]["text"]
        for part in (LINK + "2", LINK + "1", "成功しなかったジョブ: test (ubuntu)\n"):
            self.assertIn(part, text)
        # Another commit on the broken branch is the same failure.
        self.add(f, run(3))
        f.after_an_hour()
        self.assertEqual(f.next(), "")
        self.assertEqual((len(f.world["items"]), len(f.asked()), f.world["writes"]), (1, 1, []))

    def test_each_workflow_is_asked_about_on_its_own(self):
        f = self.ci()
        with f.change() as world:
            world["workflows"] = [workflow(run(1)), workflow(run(2, "success"), number=901, path="docs.yml"),
                                  workflow(run(3), number=902, path="lint.yml"), workflow(run(4), number=903, state="disabled_manually")]
        f.after_an_hour()
        self.assertEqual(f.next().count("Asked on item"), 2)
        self.assertIn("lint.yml", f.item(2)["item"]["title"])

    def test_what_is_no_failure_of_the_branch_is_not_asked_about(self):
        red = (run(1, "success"), run(2))
        cases = {
            "fixed": [*red, run(3, "success")], "fixed, and then skipped": [*red, run(3, "success"), run(4, "skipped")],
            "fixed behind a hundred that were skipped": [*red, run(3, "success"), *[run(n, "skipped") for n in range(10, 125)]],
            "only lacked a runner": [run(1, "success"), run(2, "failure", NO_RUNNER)],
            "the newest only lacked a runner, and what failed passed in it": [*red, run(3, "failure", NO_RUNNER, GREEN)],
            "what failed passed since, each in another run": [run(1, "success"), run(2, "failure", BROKEN, MACOS_BROKEN), run(3, "failure", WAITED, MACOS_GREEN),
                                                              run(4, "failure", GREEN, NO_RUNNER)],
            "what failed passed since, and the job that was stopped with it lacked a runner": [run(1, "success"), run(2, "failure", BROKEN, MACOS_STOPPED),
                                                                                                run(3, "failure", GREEN, NO_RUNNER)],
            "it could not start, and now only lacks a runner": [run(1, "success"), run(2, "startup_failure", jobs=[]), run(3, "failure", NO_RUNNER)],
            "a newer one is not over": [*red, run(3, None)],
            "a pull request": [run(1, "success"), run(2, event="pull_request")], "another branch": [run(1, "success"), run(2, head_branch="x")]}
        for name, runs in cases.items():
            with self.subTest(name):
                self.assert_not_asked(self.ci(*runs))

    def test_what_says_nothing_hides_no_failure(self):
        red = (run(1, "success"), run(2))
        many = [run(n, "skipped") for n in range(10, 125)]
        cases = {"skipped and cancelled": [*red, run(3, "skipped"), run(4, "cancelled")], "behind a hundred that were skipped": [*red, *many],
                 "behind a hundred, and none passed": [run(2), *many],
                 "another job lacked a runner": [run(1, "success"), run(2, "failure", NO_RUNNER, BROKEN)],
                 "the same job lacked a runner since": [*red, run(3, "failure", WAITED)],
                 "the same job was skipped since": [*red, run(3, "failure", NO_RUNNER, {**BROKEN, "conclusion": "skipped"})],
                 "another job of the same name passed since": [*red, run(3, "failure", WAITED, GREEN)],
                 "one of two passed since": [run(1, "success"), run(2, "failure", BROKEN, MACOS_BROKEN), run(3, "failure", WAITED, MACOS_GREEN)],
                 "a later failure passed since, and this one did not": [*red, run(3, "failure", WAITED, MACOS_BROKEN), run(4, "failure", WAITED, MACOS_GREEN)],
                 "what failed did not pass since, and another job was stopped with it": [run(1, "success"), run(2, "failure", BROKEN, MACOS_STOPPED),
                                                                                         run(3, "failure", WAITED, NO_RUNNER)],
                 "a job was cancelled and no other one failed": [run(1, "success"), run(2, "failure", MACOS_STOPPED), run(3, "failure", GREEN, NO_RUNNER)],
                 "a job failed, and was stopped with another one since": [run(1, "success"), run(2, "failure", MACOS_BROKEN), run(3, "failure", BROKEN, MACOS_STOPPED),
                                                                          run(4, "failure", GREEN, NO_RUNNER)],
                 "out of time": [run(1, "timed_out")], "an older one is not over": [run(1, None), run(2)]}
        for name, runs in cases.items():
            with self.subTest(name):
                self.asked_about_ci(*runs)

    def test_it_is_asked_once_the_newer_run_failed_too_and_the_hour_goes_on_meanwhile(self):
        f = self.ci(run(1, "success"), run(2))
        f.turn()
        self.add(f, run(3, None))
        f.after_an_hour()
        self.assertEqual(f.next(), "")
        with f.change() as world:
            world["workflows"][0]["runs"][-1].update(run(3))
        f.look()
        self.assertIn("Asked on item 1", f.next())

    def test_a_run_that_lacked_a_runner_does_not_end_the_hour(self):
        f = self.ci(run(1, "success"), run(2))
        f.turn()
        self.add(f, run(3, "failure", WAITED))
        f.after_an_hour()
        self.assertIn("Asked on item 1", f.next())
        text = f.item()["events"][1]["data"]["text"]
        for part in (f"(main)]({LINK}2)", "成功しなかったジョブ: test (ubuntu)\n", LINK + "1", LINK + "3"):
            self.assertIn(part, text)
        self.assertNotIn("一番新しい終わった実行が失敗した", text)

    def test_a_failure_behind_thirty_runs_that_lacked_a_runner_is_not_looked_for(self):
        lacking = [run(n, "failure", WAITED) for n in range(3, 33)]
        self.assert_not_asked(self.ci(run(1, "success"), run(2), *lacking))
        self.asked_about_ci(run(1, "success"), run(2), *lacking[1:])

    def test_it_waits_for_a_run_since_the_failure_also_when_a_newer_one_lacked_a_runner(self):
        for name, before in {"another run": [run(2), run(3, None)], "the one that failed, started again": [run(2, None)]}.items():
            with self.subTest(name):
                f = self.ci(run(1, "success"), run(2))
                f.turn()
                with f.change() as world:
                    world["workflows"][0]["runs"][1:] = [dict(r, workflow_id=CHECK) for r in (*before, run(4, "failure", WAITED))]
                f.after_an_hour()
                self.assertEqual(f.next(), "")
                with f.change() as world:
                    world["workflows"][0]["runs"][-2].update(status="completed", conclusion="failure", jobs=[BROKEN])
                f.look()
                self.assertIn("Asked on item 1", f.next())

    def test_an_issue_that_tells_of_it(self):
        runs = (run(1), run(2, "success"), run(3), run(4, "failure", NO_RUNNER), run(5))
        known = {"of a bot": issue(5), "about an earlier run of this failure": issue(3), "of a bot, still open from before": issue(1),
                 "of a bot, without a link": issue(), "of a bot, with a link that is gone": issue(77),
                 "of somebody who may write": issue(5, by="User", association="MEMBER")}
        unknown = {"about the lack of a runner": issue(4), "about a run that passed": issue(2), "about another workflow": issue(8),
                   "of a bot, not touched since": issue(1, updated_at=hours_ago(3)), "without a link, not touched since": issue(updated_at=hours_ago(3)),
                   "about a pull request": issue(6), "of anybody": issue(5, by="User"), "a pull request of a bot": issue(5, pull_request={}),
                   "of a user, about an older failure": issue(1, by="User", association="OWNER"),
                   "of a user, without a link": issue(by="User", association="OWNER")}
        for name, one in {**known, **unknown}.items():
            with self.subTest(name):
                # The first page has others.
                f = self.ci(*runs, run(6, event="pull_request"), issues=[*[issue(by="User")] * 100, issue(8), one])
                with f.change() as world:
                    world["workflows"].append(workflow(run(8), run(9, "success"), number=901, path="docs.yml"))
                if name in known:
                    self.assert_not_asked(f)
                else:
                    f.after_an_hour()
                    self.assertIn("Asked on item 1", f.next())

    def test_it_is_asked_an_hour_after_the_issue_closed(self):
        f = self.ci(run(1), issues=[issue(1)])
        self.assert_not_asked(f)
        with f.change() as world:
            world["open_issues"] = []
        f.turn()
        self.assertEqual(f.next(), "")
        f.after_an_hour()
        self.assertIn("Asked on item 1", f.next())

    def test_only_what_can_be_done_is_offered(self):
        old = hours_ago(31 * 24)
        for runs, has_issues, choices in (([run(1)], False, [RERUN, LEAVE]), ([run(1, created_at=old)], True, [REPORT, LEAVE]),
                                          ([run(1, "startup_failure", jobs=[])], True, [REPORT, LEAVE])):
            with self.subTest(choices=choices, run=runs[0]["conclusion"]):
                self.assertEqual(self.asked_about_ci(*runs, has_issues=has_issues).asked(), [choices])

    def test_a_station_that_cannot_be_read_holds_up_nothing(self):
        f = self.ci(run(1))
        with f.change() as world:
            world["stations"]["moody-blues"]["broken"] = True
        f.after_an_hour()
        self.assertIn("Asked on item 1", f.next())
        f.say(RERUN)
        f.look()
        self.assertIn("Closed item 1", f.next())
        self.assertEqual(f.world["writes"], [RERAN.format(1)])

    def test_pull_requests_are_asked_about_when_github_does_not_show_the_workflows(self):
        f = self.factory(stuck_cases.pull(7, stuck_cases.CANCELLED))
        f.after_an_hour()
        with f.change() as world:
            world["gh_fails"] = [{"at": ["actions/workflows"], "says": "Resource not accessible (HTTP 403)"}]
        self.assertIn("Asked on item 1 about OWNER/my-app#7", f.next())


class Answers(Case):
    def answer(self, f, text, **data):
        f.say(text, **data)
        f.look()
        return f.next()

    def test_rerun_and_again_when_it_is_still_red_an_hour_later(self):
        f = self.asked_about_ci()
        self.assertIn("Closed item 1", self.answer(f, RERUN, answers="e2"))
        self.assertEqual(f.world["writes"], [RERAN.format(2)])
        self.assertEqual(f.item()["reason"], "CI をもう一度流した")
        f.after_an_hour()
        f.an_hour_after_the_question()
        self.assertEqual(f.next(), "")
        with f.change() as world:
            world["workflows"][0]["runs"][1].update(status="completed", conclusion="failure")
        f.look()
        self.assertIn("Asked on item 2", f.next())

    def test_it_is_asked_again_when_it_dies_while_it_ends_the_question(self):
        for at in ("orca done", "orca comment"):
            with self.subTest(at):
                f = self.asked_about_ci()
                f.say(RERUN)
                f.look()
                with f.change() as world:
                    world["hooks"] = [{"at": [at], "kill": True}]
                self.assertEqual(f.next(), "")
                self.assertEqual(f.world["hooks"], [])
                f.ten_minutes_later()
                f.look()
                self.assertIn("Closed item 1", f.next())
                self.assertIsNotNone(f.item()["item"]["closedAt"])
                with f.change() as world:
                    world["workflows"][0]["runs"][1].update(status="completed", conclusion="failure")
                f.after_an_hour()
                self.assertEqual(f.next(), "")
                f.an_hour_after_the_question()
                self.assertIn("Asked on item 2", f.next())
                self.assertEqual(f.world["writes"], [RERAN.format(2)])

    def test_the_newest_failed_run_is_started_again(self):
        f = self.asked_about_ci()
        self.add(f, run(3))
        self.answer(f, RERUN)
        self.assertEqual(f.world["writes"], [RERAN.format(3)])

    def test_when_the_newest_run_only_lacked_a_runner(self):
        for choice, written in ((RERUN, RERAN.format(3)), (REPORT, OPENED)):
            with self.subTest(choice):
                f = self.asked_about_ci()
                self.add(f, run(3, "failure", WAITED))
                f.look()
                self.assertEqual(f.next(), "")
                self.assert_left(f)
                self.assertIn("Closed item 1", self.answer(f, choice))
                self.assertEqual(f.world["writes"], [written])
        opened = f.world["open_issues"][0]["body"]
        self.assertIn("gh run view 2 ", opened)
        # The issue is about the run that failed, so nobody is asked again.
        f.after_an_hour()
        f.an_hour_after_the_question()
        self.assertEqual(f.next(), "")

    def test_an_issue_that_aerosmith_can_take(self):
        f = self.asked_about_ci()
        self.answer(f, REPORT)
        self.assertEqual(f.world["writes"], [OPENED])
        self.assertEqual(f.item()["reason"], "issue を立てた")
        opened = f.world["open_issues"][0]["body"]
        self.assertIn(LINK + "2", opened)
        self.assertIn("test (ubuntu)", opened)
        f.after_an_hour()
        f.an_hour_after_the_question()
        self.assertEqual(f.next(), "")
        self.assertEqual(f.file("main_ci")["watched"], [])

    def test_leave_until_it_was_green_once(self):
        for by_closing in (False, True):
            with self.subTest(by_closing=by_closing):
                f = self.asked_about_ci()
                if by_closing:
                    with f.change() as world:
                        world["items"]["1"]["item"]["closedAt"] = 1
                    f.look()
                    f.next()
                else:
                    self.answer(f, LEAVE)
                self.assertIsNotNone(f.item()["item"]["closedAt"])
                self.add(f, run(3))
                f.after_an_hour()
                self.assertEqual(f.next(), "")
                self.add(f, run(4, "success"), run(5))
                f.after_an_hour()
                self.assertIn("Asked on item 2", f.next())
                self.assertEqual(f.world["writes"], [])


class NothingIsDone(Case):
    def test_without_an_answer_that_is_one_of_the_choices(self):
        for name, events in {"nothing": [], "not offered": [("CI を閉じる", "owner")], "the bot says it": [(REPORT, "bot")],
                             "taken back": [(REPORT, "owner"), ("やっぱり待って", "owner")]}.items():
            with self.subTest(name):
                f = self.asked_about_ci()
                for text, actor in events:
                    f.say(text, actor=actor)
                f.look()
                f.rewrite("main_ci", lambda watch: watch.update(answered=[{"item": 1, "choice": "report"}]))
                f.next()
                self.assert_left(f)

    def test_the_question_ends_when_the_state_is_over(self):
        def is_fixed(world):
            world["workflows"][0]["runs"].append(run(3, "success"))

        def is_known(world):
            world["open_issues"] = [issue(2)]

        def passes_while_another_job_lacks_a_runner(world):
            world["workflows"][0]["runs"].append(run(3, "failure", NO_RUNNER, GREEN))

        def passes_while_the_job_stopped_with_it_lacks_a_runner(world):
            world["workflows"][0]["runs"][1]["jobs"].append(MACOS_STOPPED)
            passes_while_another_job_lacks_a_runner(world)

        def fails_anew(world):
            world["workflows"][0]["runs"].extend([run(3, "success"), run(4)])

        def is_gone(world):
            world["workflows"] = []

        for change in (is_fixed, is_known, passes_while_another_job_lacks_a_runner, passes_while_the_job_stopped_with_it_lacks_a_runner,
                       fails_anew, is_gone):
            for choice in (None, RERUN, REPORT):
                with self.subTest(change.__name__, choice=choice):
                    f = self.asked_about_ci()
                    if choice:
                        # It changes after the last look of the server, right before the answer is done.
                        f.say(choice)
                        f.look()
                    with f.change() as world:
                        change(world)
                    if not choice:
                        f.look()
                    self.assertIn("Closed item 1", f.next())
                    self.assertEqual(f.world["writes"], [])
                    self.assertIn(WITHDRAWN, f.item()["reason"])

    def test_an_answer_waits_while_a_newer_run_is_not_over(self):
        for seen in (False, True):
            with self.subTest(the_server_saw_it=seen):
                f = self.asked_about_ci()
                f.say(REPORT)
                f.look()
                self.add(f, run(3, None))
                if seen:
                    f.look()
                    self.assertEqual(f.next("--peek"), "")
                f.next()
                self.assert_left(f)
                with f.change() as world:
                    world["workflows"][0]["runs"][-1].update(run(3))
                f.ten_minutes_later()
                f.look()
                f.next()
                self.assertEqual(f.world["writes"], [OPENED])

    def test_the_question_stays_while_somebody_runs_it_again(self):
        f = self.asked_about_ci()
        with f.change() as world:
            world["workflows"][0]["runs"][1].update(status="queued", conclusion=None)
        f.look()
        self.assertEqual(f.next(), "")
        self.assert_left(f)

    def test_twice_when_it_dies_right_after_it_was_done(self):
        for choice, written in ((RERUN, RERAN.format(2)), (REPORT, OPENED)):
            with self.subTest(choice):
                f = self.asked_about_ci()
                f.say(choice)
                f.look()
                with f.change() as world:
                    world["hooks"] = [{"at": ["gh api --method POST"], "kill": True}]
                self.assertEqual(f.next(), "")
                f.ten_minutes_later()
                f.next()
                self.assertEqual(f.world["writes"], [written])

    def test_when_github_cannot_say_or_refuses(self):
        f = self.asked_about_ci()
        f.say(REPORT)
        f.look()
        with f.change() as world:
            world["gh_fails"] = [{"at": ["/jobs"], "says": "HTTP 502"}]
        f.next()
        self.assert_left(f)
        with f.change() as world:
            world["gh_fails"] = [{"at": ["--method POST"], "says": "Issues are disabled (HTTP 410)"}]
        f.ten_minutes_later()
        self.assertIn("GitHub refused it", f.next())
        self.assertEqual(len(f.asked()), 2)
        self.assert_left(f)
