"""An issue taken from GitHub whose worker or agent died: the next one goes on from the branch and the PR that are on
GitHub, and never from those of somebody else."""
import json
import os
import unittest
from unittest import mock

from github_home import ONE, PRECHECK, GitHubHome, branch, triaged
from test_aerosmith import AUTOMATION, pr
from test_lost_workers import EXITED
from test_state_writer import races, state_command

import own_work

BUNDLE = f"{ONE}-b1"
FIRST, SECOND = branch(1, 1), branch(1, 2)


class WhereItDied(GitHubHome):
    def test_while_the_precheck_reads(self):
        before = self.ledger()
        self.write_gh(dict(self.gh, fail=["states: [OPEN]"]))
        self.assertEqual(self.precheck().returncode, 13)
        self.assertEqual((self.ledger(), self.read("pending")), (before, None))
        self.write_gh({"branches": ["main"]})
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual(triaged(self.read("pending")), [ONE])

    def test_while_the_precheck_writes(self):
        for file in ("state.json", "pending.json"):
            with self.subTest(file):
                marks = os.path.join(self.home, "marks")
                os.mkdir(marks)
                process = races.start(self, [PRECHECK, "--home", self.home], dict(self.env(), PAUSE_DIR=marks, PAUSE_AT=file))
                self.assertTrue(races.until(self, process, os.path.join(marks, "paused")))
                process.kill()
                process.communicate()
                self.assertEqual((self.tasks(), self.read("pending")), ({ONE: "unlabeled"}, None))
                self.assertEqual(triaged(self.tick()), [ONE])
                self.assertEqual(self.begin("w1")["run"], 1)
            self.setUp()

    def test_after_the_agent_claimed(self):
        self.precheck()
        self.ok("claim")
        self.assertIn("busy", self.precheck().stdout)
        self.age("processing")
        self.assertEqual(triaged(self.tick()), [ONE])
        self.assertEqual(self.begin("w1")["bundle"], BUNDLE)

    def test_before_the_worker_was_recorded(self):
        self.tick()
        self.assertEqual(self.ok("next")["branch"], FIRST)
        self.half_an_hour()
        again = self.begin("w2")
        self.assertEqual((again["run"], again["branch"], again["branch_pushed"], again["pr"]), (2, FIRST, False, None))

    def test_while_the_worker_works(self):
        b = self.work()
        self.assertEqual((b["branch"], b["branch_pushed"], b["pr"], b["base"]), (FIRST, False, None, None))
        self.lose("w1")
        again = self.begin("w2")
        self.assertEqual((again["run"], again["branch"], again["branch_pushed"], again["pr"]), (2, FIRST, False, None))

    def test_between_the_push_and_the_pr(self):
        self.work()
        self.push(FIRST)
        self.lose("w1")
        again = self.begin("w2")
        self.assertEqual((again["run"], again["branch"], again["branch_pushed"], again["pr"]), (2, FIRST, True, None))

    def test_between_the_pr_and_the_report(self):
        self.work()
        self.open_pr(pr(5), FIRST, body="Closes #1\n")
        self.lose("w1")
        again = self.begin("w2")
        self.assertEqual((again["bundle"], again["branch"], again["branch_pushed"], again["pr"]),
                         (BUNDLE, FIRST, True, {"url": pr(5), "state": "draft"}))
        self.assertEqual(self.done(BUNDLE, pr=pr(5), handled=[ONE]).returncode, 0)
        self.merge(pr(5))
        self.assertIsNone(self.half_an_hour())
        self.assertEqual((self.tasks(), list(self.ledger()["bundles"])), ({ONE: "merged"}, [BUNDLE]))


class LostPr(GitHubHome):
    def end(self, state):
        """PR 5, which says that it closes the issue, merges or closes."""
        if state == "MERGED":
            self.merge(pr(5))
            self.edit("tickets", ONE, active=False)
        else:
            self.edit_pr(pr(5), state=state)


class ThePrOfALostWorker(LostPr):
    def test_one_that_merged_or_closed_already_gets_no_second_worker(self):
        for state, task, events in (("MERGED", "closed", []), ("CLOSED", "stopped", ["pr_closed"])):
            with self.subTest(state):
                self.work()
                self.open_pr(pr(5), FIRST, body="Closes #1\n")
                self.end(state)
                batch = self.lose("w1")
                self.assertEqual([e["kind"] for e in (batch or {"events": []})["events"]], events)
                self.assertEqual((self.tasks(), self.bundle()["state"], self.bundle()["pr"]["url"]),
                                 ({ONE: task}, state.lower(), pr(5)))
                self.assertEqual(self.run_script("state.py", "next").returncode, 1)
            self.setUp()

    def test_an_open_one_goes_before_an_older_and_a_newer_one_that_closed(self):
        self.work()
        self.open_pr(pr(4), FIRST, state="CLOSED")
        self.open_pr(pr(5), FIRST)
        self.open_pr(pr(6), FIRST, state="CLOSED")
        self.lose("w1")
        self.assertEqual(self.bundle()["pr"]["url"], pr(5))

    def test_the_owner_is_told_of_it_when_no_further_worker_follows(self):
        self.work()
        self.lose("w1")
        self.begin("w2")
        self.open_pr(pr(5), FIRST)
        [stop] = self.lose("w2")["idle"]
        self.assertEqual((stop["pr"], stop["tasks"]), (pr(5), [ONE]))
        self.ok("reopen-task", ONE)
        self.tick()
        self.assertEqual(self.ok("next")["pr"]["url"], pr(5))

    def test_one_opened_after_the_worker_was_given_up_is_found_at_the_start(self):
        self.work()
        self.lose("w1")
        self.open_pr(pr(5), FIRST)
        again = self.begin("w2")
        self.assertEqual((again["branch_pushed"], again["pr"]), (True, {"url": pr(5), "state": "draft"}))
        self.assertEqual(self.bundle()["pr"]["url"], pr(5))

    def test_a_precheck_that_cannot_read_it_gives_nobody_up(self):
        self.work()
        self.half_an_hour()
        self.orca(w1=EXITED)
        self.half_an_hour()
        self.minutes_pass(30)
        before = self.ledger()
        self.write_gh(dict(self.gh, fail=["pullRequests"]))
        self.assertEqual(self.precheck().returncode, 13)
        self.assertEqual(self.ledger(), before)


class APrTakenUpWhileOpen(LostPr):
    """The first worker opened PR 5 and died without a report. PR 5 merges or closes later."""

    def setUp(self):
        super().setUp()
        self.work()
        self.open_pr(pr(5), FIRST, body="Closes #1\n")
        self.half_an_hour()
        self.orca(w1=EXITED)
        self.half_an_hour()
        self.minutes_pass(30)

    def over(self, state):
        self.end(state)
        batch = self.tick()
        self.assertEqual((self.tasks(), list(self.ledger()["bundles"]), self.bundle()["state"]),
                         ({ONE: {"MERGED": "closed", "CLOSED": "stopped"}[state]}, [BUNDLE], state.lower()))
        self.assertEqual([e["kind"] for e in (batch or {"events": []})["events"]], ["pr_closed"] * (state == "CLOSED"))

    def test_before_the_agent_routes(self):
        for state in ("MERGED", "CLOSED"):
            with self.subTest(state):
                self.precheck()
                self.assertEqual((self.tasks(), self.bundle()["state"]), ({ONE: "open"}, "pr_open"))
                self.age("pending")
                self.over(state)
            self.setUp()

    def test_while_it_waits_for_the_second_worker(self):
        for state in ("MERGED", "CLOSED"):
            with self.subTest(state):
                self.tick()
                self.assertEqual(self.bundle()["state"], "queued")
                self.over(state)
            self.setUp()

    def test_while_the_second_worker_has_it_and_dies(self):
        self.tick()
        self.begin("w2", EXITED)
        self.half_an_hour()
        self.minutes_pass(30)
        self.over("CLOSED")

    def test_the_owner_is_asked_when_it_merges_under_a_second_worker_that_dies(self):
        self.tick()
        self.begin("w2", EXITED)
        self.half_an_hour()
        self.minutes_pass(30)
        self.end("MERGED")
        [stop] = self.tick()["idle"]
        self.assertIn("2 workers did not finish it", stop["why"])
        self.assertEqual((stop["pr"], self.tasks(), self.bundle()["state"]), (pr(5), {ONE: "stopped"}, "merged"))

    def test_a_part_that_the_second_worker_reported_goes_on_in_a_new_pr(self):
        self.tick()
        self.begin("w2")
        self.edit_pr(pr(5), body="Part of #1\n")
        self.assertEqual(self.done(BUNDLE, pr=pr(5), handled=[]).returncode, 0)
        self.edit("tasks", ONE, state="open", attempts=1)
        self.merge(pr(5))
        self.tick()
        self.assertEqual(self.begin("w3")["branch"], SECOND)

    def test_an_issue_that_the_merge_left_open_goes_on_in_a_new_pr(self):
        self.tick()
        self.edit_pr(pr(5), body="Part of #1\n")
        self.merge(pr(5))
        self.tick()
        self.assertEqual(self.begin("w2")["branch"], SECOND)


class WhoseBranch(GitHubHome):
    STRANGERS = {"a fork": {"author": "stranger", "headRepository": "stranger/example-app"},
                 "a deleted fork": {"author": "stranger", "headRepository": None},
                 "the owner's own fork": {"headRepository": "owner/example-app"},
                 "a bot named like the owner, on a fork": {"author_type": "Bot", "headRepository": "stranger/example-app"}}

    def test_a_pr_from_a_fork_with_the_same_branch_name_changes_nothing(self):
        for name, who in self.STRANGERS.items():
            for state in ("OPEN", "CLOSED", "MERGED"):
                with self.subTest(name, state=state):
                    self.edit_pr(pr(66), state=state, headRefName=FIRST, **who)
                    b = self.work()
                    self.assertEqual((b["branch"], b["branch_pushed"], b["pr"]), (FIRST, False, None))
                    self.lose("w1")
                    self.assertIsNone(self.bundle()["pr"])
                self.setUp()

    def test_a_branch_from_which_somebody_else_opened_a_pr_is_not_used(self):
        for name, who in {"a colleague": {"author": "colleague"}, "a bot": {"author_type": "Bot"}}.items():
            with self.subTest(name):
                self.open_pr(pr(66), FIRST, **who)
                b = self.work()
                self.assertEqual((b["branch"], b["branch_pushed"], b["pr"]), (SECOND, False, None))
            self.setUp()

    def test_a_pr_of_somebody_else_is_not_the_lost_workers(self):
        self.work()
        self.open_pr(pr(66), FIRST, author="colleague")
        self.lose("w1")
        self.assertIsNone(self.bundle()["pr"])
        self.assertEqual(self.begin("w2")["branch"], SECOND)

    def test_the_case_of_the_owners_name_does_not_matter(self):
        self.open_pr(pr(5), FIRST, author="Owner")
        self.assertEqual(self.work()["pr"]["url"], pr(5))


class TheNextNumber(GitHubHome):
    def test_each_own_pr_that_is_over_uses_up_a_branch(self):
        self.open_pr(pr(5), FIRST, state="MERGED")
        self.open_pr(pr(6), SECOND, state="CLOSED")
        self.open_pr(pr(7), branch(12, 3))
        b = self.work()
        self.assertEqual((b["branch"], b["branch_pushed"], b["pr"]), (branch(1, 3), False, None))

    def test_an_open_pr_of_a_bundle_that_was_stopped_goes_on(self):
        self.work()
        self.open_pr(pr(5), FIRST)
        self.assertEqual(self.done(BUNDLE, pr=pr(5), handled=[]).returncode, 0)
        self.ok("stop", BUNDLE, "not now")
        self.edit("tasks", ONE, state="stopped")
        self.ok("reopen-task", ONE)
        self.tick()
        b = self.begin("w2")
        self.assertEqual((b["bundle"], b["branch"], b["pr"]["url"]), (f"{ONE}-b2", FIRST, pr(5)))

    def test_a_branch_that_is_only_longer_is_not_this_one(self):
        self.push(f"{FIRST}0")
        self.assertFalse(self.work()["branch_pushed"])

    def test_a_second_bundle_beside_an_open_pr_gets_a_branch_of_its_own(self):
        self.work()
        self.open_pr(pr(5), FIRST)
        self.assertEqual(self.done(BUNDLE, pr=pr(5), handled=[]).returncode, 0)
        ledger = self.ledger()
        work = dict(ledger["bundles"][BUNDLE], goal=ONE, pr=None, state="queued", seq=2, tasks=[ONE])
        del work["branch"]
        ledger["bundles"][f"{ONE}-b2"] = work
        ledger["tasks"][ONE].update(state="bundled", bundle=f"{ONE}-b2")
        self.save("state", ledger)
        b = self.ok("next")
        self.assertEqual((b["bundle"], b["branch"], b["pr"]), (f"{ONE}-b2", SECOND, None))


class TheStart(GitHubHome):
    def test_nothing_starts_when_github_does_not_answer(self):
        self.tick()
        before = self.ledger()
        for broken in ("pullRequests", "matching-refs"):
            with self.subTest(broken):
                self.write_gh(dict(self.gh, fail=[broken]))
                r = self.run_script("state.py", "next")
                self.assertEqual((r.returncode, r.stdout), (1, ""))
                self.assertIn("nothing was started: cannot read", r.stderr)
                self.assertEqual(self.ledger(), before)

    def test_nothing_starts_when_the_queue_changed_while_github_was_read(self):
        self.take_in(2)
        self.tick()
        read = own_work.next_branch

        def slowly(*args):
            self.edit("bundles", BUNDLE, seq=9)
            return read(*args)
        with mock.patch.object(own_work, "next_branch", slowly):
            code, _, said = self.main(state_command, "next")
        self.assertEqual(code, 1)
        self.assertIn("the queue changed", said)
        self.assertEqual({b["state"] for b in self.ledger()["bundles"].values()}, {"queued"})

    def test_github_is_not_read_when_no_slot_is_free(self):
        self.take_in(2)
        self.work()
        self.write_gh(dict(self.gh, fail=["graphql"]))
        self.assertIn("all 1 worker slots are busy", self.run_script("state.py", "next").stderr)

    def test_a_bundle_with_a_pr_starts_on_it_again(self):
        self.work()
        self.open_pr(pr(5), FIRST)
        self.assertEqual(self.done(BUNDLE, pr=pr(5), handled=[]).returncode, 0)
        self.tick()
        b = self.ok("next")
        self.assertEqual((b["branch"], b["branch_pushed"], b["pr"]["url"]), (FIRST, True, pr(5)))


class ItsGoal(GitHubHome):
    """An issue from GitHub is its own goal, whatever its label."""

    def test_it_takes_no_other(self):
        r = self.run_script("state.py", "target", ONE, "5", "--source", "inferred", "--evidence", "x")
        self.assertEqual(r.returncode, 1)
        self.assertIn("it takes no goal", r.stderr)

    def test_a_worker_cannot_send_it_back_for_one(self):
        self.precheck()
        batch, _ = self.agent_run(default="bug")
        self.assertEqual([t["needs"] for e in batch["triage"] for t in e["tasks"]], [["label"]])
        b = self.begin("w1")
        self.assertEqual((b["tasks"][0]["action"], b["branch"]), ("fix", FIRST))
        r = self.done(b["bundle"], pr=None, handled=[], retarget={ONE: "#5 caused it"})
        self.assertEqual(json.loads(r.stdout)["tasks"], {ONE: "stopped"})
        self.assertEqual(self.ledger()["tasks"][ONE]["goal"]["key"], ONE)


class Manual(unittest.TestCase):
    def test_the_worker_is_told_its_branch(self):
        with open(os.path.join(AUTOMATION, "skills", "aerosmith", "SKILL.md")) as f:
            manual = f.read()
        for part in ("`branch_pushed`", "git push origin HEAD:refs/heads/<branch>", "Never force-push"):
            self.assertIn(part, manual)


if __name__ == "__main__":
    unittest.main()
