"""An issue taken from GitHub over more than one PR: when it came back, where its tries end and the owner is asked, and
how it leaves the queue."""
import datetime
import json
import os
import unittest

from github_home import ONE, GitHubHome, branch, github_config
from test_aerosmith import AUTOMATION, key, pr

BUNDLE, SECOND = f"{ONE}-b1", f"{ONE}-b2"
BOT, OWNER, STRANGER = ["Bot", "github-actions"], ["User", "owner"], ["User", "stranger"]
MERGED, LATER = "2026-12-10T10:00:00Z", "2026-12-10T10:30:00Z"


def days_ago(days=0, **more):
    at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days, **more)
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


class Rounds(GitHubHome):
    def fix(self, number=1, n=1, url=None, merged=MERGED, created=None, bundle=None, action="Part of"):
        """A worker opens the n-th PR of the issue and reports it, and it merges, or stays open with merged=None."""
        url, bundle = url or pr(100 * number + n), bundle or f"{key(number)}-b{n}"
        b = self.begin(f"w{number}-{n}")
        self.assertEqual((b["bundle"], b["branch"], b["pr"]), (bundle, branch(number, n), None))
        self.open_pr(url, b["branch"], body=f"{action} #{number}\n", createdAt=created or days_ago(0))
        r = self.done(bundle, pr=url, handled=[key(number)])
        self.assertEqual(r.returncode, 0, r.stderr)
        if merged:
            self.edit_pr(url, state="MERGED", mergedAt=merged)

    def says(self, *who_and_when, number=1):
        self.edit_issue(number, said=list(who_and_when))

    def state_of(self, number=1):
        return self.tasks()[key(number)]

    def asked(self):
        """A precheck and its agent; returns what the agent has to ask the owner."""
        return (self.tick() or {"idle": []})["idle"]

    def assert_asked(self, why, number=1, pr_url=None):
        """The owner is asked about the stopped issue, again and again until the agent acknowledges it, and no event says
        it a second time."""
        for _ in range(2):
            batch = self.tick()
            self.assertEqual(batch["events"], [])
            [entry] = batch["idle"]
            self.assertIn(why, entry.pop("why"))
            item = self.ledger()["tickets"][key(number)]["item"]
            self.assertEqual(entry, {"ticket": key(number), "item": item, "tasks": [key(number)], "pr": pr_url})
            self.assertEqual(self.state_of(number), "stopped")
        self.ok("ack-idle", key(number), *self.ask_about())
        self.assertIsNone(self.tick())


class ComingBack(Rounds):
    def setUp(self):
        super().setUp()
        self.tick()
        self.fix()

    def test_a_bots_issue_comes_back_with_a_comment_of_that_bot_after_the_merge(self):
        for name, said in {"nothing": [], "before the merge": [[*BOT, "2026-12-10T09:59:59Z"]],
                           "at the merge": [[*BOT, MERGED]], "somebody else": [[*STRANGER, LATER], [*OWNER, LATER]],
                           "another bot": [["Bot", "another", LATER]],
                           "a user of that name": [["User", "github-actions", LATER]]}.items():
            with self.subTest(name):
                self.says(*said)
                self.assertIsNone(self.tick())
                self.assertEqual(self.state_of(), "merged")
        self.says([*BOT, LATER], [*STRANGER, LATER])
        self.assertEqual(self.tick()["route"], [ONE])
        self.fix(n=2)
        self.assertEqual((self.bundle()["state"], self.bundle(SECOND)["pr"]["url"]), ("merged", pr(102)))

    def test_a_new_comment_waits_because_the_bot_may_be_about_to_close_the_issue(self):
        self.says([*BOT, days_ago(minutes=3)])
        self.assertIsNone(self.tick())
        self.assertEqual(self.state_of(), "merged")
        self.says([*BOT, days_ago(minutes=7)])
        self.assertEqual(self.tick()["route"], [ONE])

    def test_one_that_is_not_to_be_worked_on_waits(self):
        self.says([*BOT, LATER])
        self.edit("tickets", ONE, active=False)
        self.assertIsNone(self.tick())
        self.assertEqual(self.state_of(), "merged")
        self.edit("tickets", ONE, active=True)
        self.assertEqual(self.tick()["route"], [ONE])

    def test_one_that_its_bot_closed_stays_done(self):
        self.edit_issue(1, state="CLOSED", said=[[*BOT, LATER]])
        self.assertIsNone(self.tick())
        self.assertEqual(self.state_of(), "merged")

    def test_the_second_time_the_owner_is_asked_before_a_third_pr(self):
        self.says([*BOT, LATER])
        self.tick()
        self.fix(n=2, merged="2026-12-11T10:00:00Z")
        self.assertIsNone(self.tick(), "the comment is older than the second merge")
        self.says([*BOT, LATER], [*BOT, "2026-12-11T11:00:00Z"])
        self.assert_asked("came back 2 times", pr_url=pr(102))
        self.assertEqual([c for c in self.gh_calls() if "comment" in c or "--method" in c], [], "nothing is written there")

    def test_the_owners_answer_starts_the_count_again(self):
        self.test_the_second_time_the_owner_is_asked_before_a_third_pr()
        self.edit("tasks", ONE, title="A title of its own")
        self.ok("reopen-task", ONE)
        self.tick()
        self.fix(n=3, merged="2026-12-12T10:00:00Z")
        self.says([*BOT, "2026-12-12T11:00:00Z"])
        self.assertEqual((self.asked(), self.state_of()), ([], "bundled"))

    def test_the_workers_of_the_round_before_do_not_count(self):
        self.edit("tasks", ONE, attempts=2, untouched=2, unstarted=2)
        self.says([*BOT, LATER])
        self.tick()
        task = self.ledger()["tasks"][ONE]
        self.assertEqual((task["attempts"], task["untouched"], task["unstarted"], task["returned"]), (1, 0, 0, 1))

    def test_a_late_report_of_the_round_before_changes_nothing(self):
        self.says([*BOT, LATER])
        self.tick()
        before = self.ledger()
        self.assertEqual(self.done(BUNDLE, pr=pr(101), handled=[ONE]).returncode, 0)
        self.assertEqual(self.ledger(), before)

    def test_a_precheck_that_cannot_read_it_changes_nothing(self):
        self.assertIsNone(self.tick())
        self.says([*BOT, LATER])
        before = self.ledger()
        for broken in ("states: [OPEN]", "REOPENED_EVENT", "comments(", "mergedAt"):
            with self.subTest(broken):
                self.write_gh(dict(self.gh, fail=[broken]))
                self.assertEqual(self.precheck().returncode, 13)
                self.assertEqual(self.ledger(), before)

    def gh_calls(self):
        with open(self.gh_log) as f:
            return [json.loads(line) for line in f]


class APersonsIssue(Rounds):
    """Issue 2 is the owner's."""

    def setUp(self):
        super().setUp()
        self.edit("tickets", ONE, active=False)
        self.take_in(2, "The button does nothing", by_bot=False)
        self.tick()

    def test_it_comes_back_when_somebody_opens_it_again_after_the_merge(self):
        self.fix(2, action="Closes")
        for name, changes in {"it is still open": {}, "opened again before": {"reopened": ["2026-12-09T00:00:00Z"]},
                              "its author wrote": {"said": [[*OWNER, LATER]]},
                              "a bot wrote": {"said": [[*BOT, LATER]]}}.items():
            with self.subTest(name):
                self.edit_issue(2, **changes)
                self.assertIsNone(self.tick())
        self.edit_issue(2, reopened=["2026-12-09T00:00:00Z", LATER])
        self.tick()
        self.assertEqual(self.begin("w2")["branch"], branch(2, 2))

    def test_one_closed_before_the_work_comes_back_when_it_is_open_again(self):
        self.edit("tasks", key(2), state="open", bundle=None)
        ledger = self.ledger()
        ledger["bundles"].clear()
        self.save("state", ledger)
        self.edit_issue(2, state="CLOSED")
        self.assertIsNone(self.tick())
        self.assertEqual(self.state_of(2), "closed")
        self.edit_issue(2, state="OPEN")
        self.tick()
        self.assertEqual((self.state_of(2), self.ledger()["tasks"][key(2)]["returned"]), ("bundled", 1))
        self.assertEqual(self.begin("w1")["branch"], branch(2, 1))

    def test_nothing_is_read_for_a_ticket_that_names_the_issue(self):
        ledger = self.ledger()
        ledger["tasks"][key(2)].update(state="merged", ticket=ONE)
        ledger["bundles"].clear()
        self.save("state", ledger)
        self.write_gh(dict(self.gh, fail=["graphql"]))
        self.assertIsNone(self.tick())


class Limits(Rounds):
    """Workers and starts that came to nothing: at each limit the issue stops."""

    def test_two_workers_that_did_not_finish(self):
        self.work()
        self.assertEqual(self.lose("w1")["idle"], [])
        self.begin("w2")
        self.lose("w2")
        self.assert_asked("2 workers did not finish it")

    def test_two_workers_that_fixed_a_part(self):
        self.work()
        self.open_pr(pr(5), branch(1, 1))
        self.assertEqual(self.done(BUNDLE, pr=pr(5), handled=[]).returncode, 0)
        self.assertEqual(self.state_of(), "open")
        self.tick()
        self.begin("w2")
        self.assertEqual(json.loads(self.done(BUNDLE, pr=pr(5), handled=[]).stdout)["idle"], [ONE])
        self.assert_asked("", pr_url=pr(5))

    def test_a_worker_that_opened_no_pr(self):
        """The agent may die right after done, before it asked."""
        for action in ("repair", "fix"):
            with self.subTest(action):
                self.edit("tasks", ONE, action=action)
                self.work()
                r = self.done(BUNDLE, pr=None, handled=[], reason="It did not fail here.")
                self.assertEqual(json.loads(r.stdout)["idle"], [ONE])
                self.assert_asked("It did not fail here.")
            self.setUp()

    def test_three_workers_that_did_no_work(self):
        for n in (1, 2, 3):
            self.tick()
            b = self.begin(f"w{n}")
            r = self.done(b["bundle"], pr=None, left=[ONE])
        self.assertEqual((json.loads(r.stdout)["idle"], self.state_of()), ([ONE], "stopped"))
        self.assertEqual([e["tasks"] for e in self.tick()["idle"]], [[ONE]])

    def test_three_starts_that_got_no_worker(self):
        self.tick()
        for _ in range(2):
            self.ok("next")
            self.half_an_hour()
            self.assertEqual(self.state_of(), "bundled")
        self.ok("next")
        self.half_an_hour()
        self.assertEqual(self.bundle()["state"], "stopped")
        self.assert_asked("3 starts got no worker")
        self.ok("reopen-task", ONE)
        self.tick()
        self.ok("next")
        self.half_an_hour()
        self.assertEqual(self.state_of(), "bundled", "the count starts again")

    def test_the_owners_answer_gives_two_more_workers(self):
        self.test_two_workers_that_did_not_finish()
        self.ok("reopen-task", ONE)
        self.tick()
        self.assertEqual(self.begin("w3")["bundle"], SECOND)
        self.assertEqual(self.lose("w3")["idle"], [])
        self.assertEqual(self.state_of(), "bundled")


class TheSameTitle(Rounds):
    """CI opens a new issue each time the same test fails, because it closes the old one when the test passes."""

    def setUp(self):
        super().setUp()
        self.tick()

    def another(self, number, **how):
        """Closes the issue numbered one lower, and takes this new one in."""
        self.edit_issue(number - 1, state="CLOSED")
        self.take_in(number, **how)

    def two_prs(self, first, second):
        self.fix(created=days_ago(first))
        self.another(2)
        self.tick()
        self.fix(2, created=days_ago(second))
        self.another(3)

    def test_it_waits_while_a_pr_for_the_title_is_open(self):
        self.fix(merged=None)
        self.another(2)
        batch = self.tick()
        self.assertEqual((batch["workers"]["queued"], batch["workers"]["startable"], self.state_of(2)), (0, 0, "bundled"))
        r = self.run_script("state.py", "next")
        self.assertEqual(r.returncode, 1)
        self.assertIn("a PR for another issue with its title is open", r.stderr)
        self.assertIsNone(self.tick(), "it wakes nobody")
        self.edit_pr(pr(101), state="MERGED", mergedAt=MERGED)
        self.assertEqual(self.tick()["workers"]["startable"], 1)
        self.fix(2)

    def test_a_pr_that_nobody_goes_on_with_holds_up_nothing(self):
        """The worker of issue 1 left a part, and its bot closed the issue meanwhile."""
        self.begin("w1")
        self.open_pr(pr(5), branch(1, 1))
        self.done(BUNDLE, pr=pr(5), handled=[])
        self.edit("tickets", ONE, active=False)
        self.another(2)
        self.tick()
        self.assertEqual((self.state_of(), self.bundle()["state"]), ("closed", "pr_open"))
        self.assertEqual(self.begin("w2")["bundle"], f"{key(2)}-b1")

    def test_a_pr_that_waits_for_its_next_worker_holds_up_the_title(self):
        self.at_once(1)
        self.fix(created=days_ago(6))
        self.another(2)
        self.tick()
        self.begin("w2")
        self.open_pr(pr(5), branch(2, 1), createdAt=days_ago(0))
        self.done(f"{key(2)}-b1", pr=pr(5), handled=[])
        self.take_in(3)
        for _ in range(3):
            self.assertEqual(self.asked(), [], "the open PR may fix it too")
        self.assertEqual((self.bundle(f"{key(2)}-b1")["state"], self.state_of(3)), ("queued", "bundled"))
        self.assertEqual(self.begin("w3")["pr"]["url"], pr(5))

    def test_two_open_prs_for_a_title_do_not_wait_for_each_other(self):
        self.at_once(2)
        self.take_in(2, title="Another check fails")
        self.tick()
        for number in (1, 2):
            b = self.begin(f"w{number}")["bundle"]
            self.open_pr(pr(number + 4), branch(number, 1))
            self.done(b, pr=pr(number + 4), handled=[])
        self.edit("tasks", key(2), title="Tests fail on main")
        self.tick()
        self.assertEqual({self.begin(f"w{n}")["pr"]["url"] for n in (3, 4)}, {pr(5), pr(6)})

    def test_it_waits_while_a_worker_for_the_title_works(self):
        self.at_once(2)
        self.another(2)
        self.tick()
        self.begin("w1")
        self.assertEqual(self.run_script("state.py", "next").returncode, 1)

    def test_only_a_bots_issue_with_the_same_title_waits(self):
        self.fix(merged=None)
        self.take_in(2, title="Another check fails")
        self.take_in(3, by_bot=False)
        self.tick()
        self.assertEqual({self.begin("w2")["bundle"]}, {f"{key(2)}-b1"})
        self.at_once(2)
        self.assertEqual(self.begin("w3")["bundle"], f"{key(3)}-b1")

    def test_the_next_worker_on_its_own_pr_does_not_wait_for_itself(self):
        self.begin("w1")
        self.open_pr(pr(5), branch(1, 1))
        self.done(BUNDLE, pr=pr(5), handled=[])
        self.tick()
        self.assertEqual(self.begin("w2")["pr"]["url"], pr(5))

    def test_the_owner_is_asked_before_the_third_pr_in_seven_days(self):
        self.two_prs(6, 1)
        self.assert_asked(f"2 PRs in 7 days were for issues with this title; the last: {pr(201)}", 3)

    def test_the_question_waits_until_the_open_pr_for_the_title_merged(self):
        self.fix(created=days_ago(6))
        self.another(2)
        self.tick()
        self.fix(2, merged=None)
        self.take_in(3)
        self.tick()
        self.assertEqual((self.asked(), self.state_of(3)), ([], "bundled"), "the open PR may fix it too")
        self.edit_pr(pr(201), state="MERGED", mergedAt=MERGED)
        self.assert_asked("2 PRs in 7 days", 3)

    def test_a_worker_at_work_is_not_stopped(self):
        self.two_prs(6, 1)
        self.edit("tasks", key(3), asked_until=days_ago(0))
        self.tick()
        self.begin("w3")
        self.edit("tasks", key(3), asked_until=None)
        self.tick()
        self.assertEqual((self.state_of(3), self.bundle(f"{key(3)}-b1")["state"]), ("bundled", "running"))

    def test_the_second_pr_is_finished_when_a_part_was_left(self):
        self.fix(created=days_ago(6))
        self.another(2)
        self.tick()
        self.begin("w2")
        self.open_pr(pr(5), branch(2, 1), createdAt=days_ago(0))
        self.done(f"{key(2)}-b1", pr=pr(5), handled=[])
        for _ in range(2):
            self.assertEqual(self.asked(), [])
        self.assertEqual(self.begin("w3")["pr"]["url"], pr(5))

    def test_one_that_is_not_to_be_worked_on_is_not_asked_about(self):
        self.two_prs(6, 1)
        self.edit("tickets", key(3), active=False)
        self.assertIsNone(self.tick())
        self.assertEqual(self.state_of(3), "open")
        self.edit("tickets", key(3), active=True)
        self.assert_asked("2 PRs in 7 days", 3)

    def test_one_that_waited_in_the_queue_is_asked_about_too(self):
        self.fix(merged=None)
        self.another(2)
        self.take_in(3)
        self.tick()
        self.assertEqual(self.state_of(3), "bundled")
        self.edit_pr(pr(101), state="MERGED", mergedAt=MERGED)
        self.tick()
        self.fix(2)
        self.assert_asked("2 PRs in 7 days", 3)
        self.assertEqual(self.bundle(f"{key(3)}-b1")["state"], "stopped")

    def test_older_prs_and_other_titles_do_not_count(self):
        for name, first, how in (("older", 8, {}), ("another title", 1, {"title": "Another check fails"}),
                                 ("a person's", 1, {"by_bot": False})):
            with self.subTest(name):
                self.two_prs(first, 1)
                if how:
                    self.edit_issue(3, state="CLOSED")
                    self.take_in(4, **how)
                    self.edit("tickets", key(3), active=False)
                self.assertEqual(self.asked(), [])
                self.assertEqual(self.state_of(4 if how else 3), "bundled")
            self.setUp()

    def test_the_owners_answer_lets_the_title_have_two_more(self):
        self.two_prs(6, 1)
        self.assert_asked("2 PRs in 7 days", 3)
        self.ok("reopen-task", key(3))
        self.assertEqual((self.asked(), self.state_of(3)), ([], "bundled"))
        later = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.fix(3, created=later)
        self.another(4)
        self.assertEqual((self.asked(), self.state_of(4)), ([], "bundled"))
        self.fix(4, created=later)
        self.another(5)
        self.assert_asked("2 PRs in 7 days", 5)


class LeavingTheQueue(Rounds):
    def test_one_that_somebody_works_on_waits_outside_the_queue(self):
        self.tick()
        self.edit("tickets", ONE, active=False)
        self.assertIsNone(self.tick())
        task = self.ledger()["tasks"][ONE]
        self.assertEqual((task["state"], task["attempts"], self.bundle()["state"]), ("open", 0, "stopped"))
        self.assertEqual(self.run_script("state.py", "next").returncode, 1)
        self.edit("tickets", ONE, active=True)
        self.tick()
        self.assertEqual((self.begin("w1")["bundle"], self.ledger()["tasks"][ONE]["attempts"]), (SECOND, 1))

    def test_one_that_closed_is_closed(self):
        self.tick()
        self.edit("tickets", ONE, active=False)
        self.edit_issue(1, state="CLOSED")
        self.assertIsNone(self.tick())
        self.assertEqual(self.state_of(), "closed")

    def test_one_with_a_pr_goes_on_following_it(self):
        self.work()
        self.open_pr(pr(5), branch(1, 1))
        self.done(BUNDLE, pr=pr(5), handled=[])
        self.tick()
        self.edit("tickets", ONE, active=False)
        self.assertIsNone(self.tick())
        self.assertEqual((self.state_of(), self.bundle()["state"], self.bundle()["tasks"]), ("open", "pr_open", []))
        self.edit("tickets", ONE, active=True)
        self.tick()
        self.assertEqual(self.begin("w2")["pr"]["url"], pr(5))

    def test_a_worker_at_work_goes_on(self):
        self.work()
        self.edit("tickets", ONE, active=False)
        self.assertIsNone(self.tick())
        self.assertEqual(self.bundle()["state"], "running")


class TheAnswer(Rounds):
    """A part of the issue was left, and the config asks about a PR in review."""

    def setUp(self):
        super().setUp()
        self.write_config(github_config(merge={"review": "ask"}))
        self.edit("tickets", ONE, active=False)
        self.take_in(2, "The button does nothing", by_bot=False)
        self.tick()
        self.begin("w1")
        self.open_pr(pr(5), branch(2, 1), isDraft=False, reviewDecision="REVIEW_REQUIRED", body="Part of #2\n")
        self.done(f"{key(2)}-b1", pr=pr(5), handled=[])
        self.precheck()
        self.ok("claim")
        [route] = self.ok("route")["routes"]
        self.assertEqual((route["to"], route["goal"]), ("ask", key(2)))

    def test_it_is_taken_for_the_id_of_the_issue(self):
        for given, to, expected in (("merge", "reopen", f"{key(2)}-b1"), ("new", "new", f"{key(2)}-b2")):
            with self.subTest(given):
                self.ok("ack-ask", key(2), key(2))
                self.assertEqual(self.ok("answer", key(2).upper(), given),
                                 {"goal": key(2), "bundle": f"{key(2)}-b1", "pr": pr(5), "answer": given})
                [route] = self.ok("route")["routes"]
                self.assertEqual((route["to"], route["bundle"]), (to, expected))
                b = self.begin("w2")
                self.assertEqual((b["branch"], (b["pr"] or {}).get("url")),
                                 (branch(2, 1), pr(5)) if given == "merge" else (branch(2, 2), None))
            self.setUp()

    def test_an_issue_without_a_question_has_no_answer(self):
        r = self.run_script("state.py", "answer", key(9), "new")
        self.assertEqual(r.returncode, 1)
        self.assertIn("has no open question", r.stderr)


class Manual(unittest.TestCase):
    def test_the_agent_asks_the_owner_and_writes_nothing_on_github(self):
        with open(os.path.join(AUTOMATION, "skills", "aerosmith", "SKILL.md")) as f:
            manual = f.read()
        self.assertIn("An issue that aerosmith took from GitHub itself is here when it stopped at any limit", manual)
        self.assertIn("write nothing about it on GitHub", manual)


if __name__ == "__main__":
    unittest.main()
