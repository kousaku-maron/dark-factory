"""What the precheck makes of a head that GitHub gave before the push of a worker showed there, when the end of that worker
is recorded already: the rounds stay, the PR starts on no old commit, and a push by a person still resets the rounds.

Runs the real scripts against tests/fake_gh.py and tests/fake_orca.py, as test_stack_order.py does.
"""
import os
import subprocess
import sys
import unittest
from unittest import mock

from die_before import KILLED
from test_crazy_diamond import HERE, REPO, check, comment, minutes_ago, pr_node
from test_stack_order import CONFLICT, StackCase, key, stack
from test_state_writer import Race

import precheck
import state_files

FAILS = {"checks": [check("lint")]}
REMARK = {"comments": [comment("C1")]}


class OldReads(StackCase, Race):
    """A worker started on sha1 for a failed check, and pushes sha2."""

    def setUp(self):
        super().setUp()
        self.baseline(pr_node(1), pr_node(2))
        self.assertEqual(self.tick(*self.prs("sha1", **FAILS))[0], [key(1)])

    @staticmethod
    def prs(sha, **fields):
        return pr_node(1, sha=sha, **fields), pr_node(2)

    def entry(self):
        return self.state_file("rounds.json")["prs"][key(1)]

    def assert_rounds(self, total, last):
        self.assertEqual((self.entry()["rounds"]["total"], self.entry()["last_worker_head_sha"]), (total, last))

    def lose_the_worker(self):
        r = self.run_script("state.py", "done", key(1), "--run", self.workers()[key(1)]["run"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.age(1, "ended_at", 1)

    def five_minutes_pass(self):
        self.edit_state("rounds.json", lambda r: r["prs"][key(1)]["worker_push"].update(at=minutes_ago(6)))

    def start_five_minutes_later(self):
        """`next` waits no longer for a precheck that reads the push of the last worker."""
        self.five_minutes_pass()
        return self.start_all()

    def done_while_the_precheck_reads(self, *flags):
        self.precheck_while(lambda: self.done(1, "sha2", *flags), after=True)


class TheRoundsStay(OldReads):
    def test_the_worker_ends_right_after_the_precheck_read_the_head(self):
        self.done_while_the_precheck_reads()
        self.assert_rounds(1, "sha2")
        self.tick(*self.prs("sha2"))
        self.assert_rounds(1, "sha2")

    def test_the_precheck_read_a_commit_that_the_worker_pushed_before_its_last_one(self):
        self.set_prs(*self.prs("sha1b", **FAILS))
        self.done_while_the_precheck_reads()
        self.assert_rounds(1, "sha2")
        self.tick(*self.prs("sha2"))
        self.assert_rounds(1, "sha2")

    def test_the_limit_still_stops_the_next_failure(self):
        self.config(round_limits={"ci_failed": 1})
        self.done_while_the_precheck_reads()
        started, [event] = self.tick(*self.prs("sha2", **FAILS))
        self.assertEqual((started, event["kind"], event["detail"]["count"]), ([], "limit_reached", 1))

    def test_the_worker_ends_without_a_head_right_after_the_precheck_read_it(self):
        self.precheck_while(lambda: self.run_script("state.py", "done", key(1)), after=True)
        self.tick(*self.prs("sha2"))
        self.assert_rounds(1, "sha2")

    def test_the_next_worker_builds_on_the_push_of_one_that_ended_without_a_head(self):
        self.edit_state("rounds.json", lambda r: r["prs"].update({key(1): {
            "rounds": {"total": 4, "conflict": 4}, "last_worker_head_sha": "sha1", "limit_notified": {}}}))
        self.set_prs(*self.prs("sha2", **REMARK))
        self.precheck_while(lambda: self.run_script("state.py", "done", key(1)), after=True)
        self.route_all()
        self.assertEqual([r["head_sha"] for r in self.start_all()], ["sha2"])
        self.done(1, "sha3")
        self.assert_rounds(6, "sha3")

    def test_the_next_worker_starts_on_the_old_head_and_stops(self):
        self.set_prs(*self.prs("sha1", **FAILS, **REMARK))
        self.done_while_the_precheck_reads()
        self.route_all()
        [record] = self.start_five_minutes_later()
        self.assertEqual(record["head_sha"], "sha1")
        self.done(1, "sha1", "--moved")
        self.tick(*self.prs("sha2", **REMARK))
        self.assert_rounds(1, "sha2")

    def test_the_next_worker_starts_on_the_old_head_and_is_lost(self):
        self.set_prs(*self.prs("sha1", **FAILS, **REMARK))
        self.done_while_the_precheck_reads()
        self.route_all()
        self.assertEqual([r["head_sha"] for r in self.start_five_minutes_later()], ["sha1"])
        self.lose_the_worker()
        self.tick(*self.prs("sha2", **REMARK))
        self.assert_rounds(1, "sha2")

    def test_done_runs_again_after_it_died_between_its_two_files(self):
        self.edit_state("rounds.json", lambda r: r["prs"].update({key(1): {
            "rounds": {"total": 3, "conflict": 3}, "last_worker_head_sha": "sha1", "limit_notified": {}}}))
        run = self.workers()[key(1)]["run"]
        died = subprocess.run([sys.executable, os.path.join(HERE, "die_before.py"), "3", "state.py", "--home", self.home,
                               "done", key(1), "--run", run, "--head-sha", "sha2"], env=self.script_env(), timeout=60)
        self.assertEqual((died.returncode, self.state_of(1)), (KILLED, "running"))
        self.assert_rounds(4, "sha2")
        self.done(1, "sha2")
        self.assert_rounds(4, "sha2")

    def test_github_shows_the_old_head_for_a_while(self):
        self.done(1, "sha2")
        for _ in range(2):
            self.tick(*self.prs("sha1", **FAILS))
            self.assert_rounds(1, "sha2")
        self.tick(*self.prs("sha2"))
        self.assert_rounds(1, "sha2")


class APersonStillResetsThem(OldReads):
    def test_a_push_after_the_worker(self):
        self.done(1, "sha2")
        self.tick(*self.prs("sha3"))
        self.assert_rounds(0, None)

    def test_a_push_that_the_precheck_read_right_before_the_worker_ended(self):
        self.set_prs(*self.prs("sha3"))
        self.done_while_the_precheck_reads()
        self.tick()
        self.assert_rounds(0, None)

    def test_a_push_on_which_the_next_worker_built_before_a_precheck_could_tell(self):
        self.set_prs(*self.prs("sha3", **REMARK))
        self.done_while_the_precheck_reads()
        self.route_all()
        [record] = self.start_five_minutes_later()
        self.assertEqual(record["head_sha"], "sha3")
        self.done(1, "sha4")
        self.tick(*self.prs("sha4", **REMARK))
        self.assert_rounds(1, "sha4")
        self.assertEqual(self.entry()["rounds"]["ci_failed"], 0)

    def test_a_push_on_which_the_next_worker_was_lost_before_a_precheck_could_tell(self):
        for pushed, total in (("sha3", 0), ("sha4", 1)):
            with self.subTest(pushed):
                self.set_prs(*self.prs("sha3", **REMARK))
                self.done_while_the_precheck_reads()
                self.route_all()
                self.assertEqual([r["head_sha"] for r in self.start_five_minutes_later()], ["sha3"])
                self.lose_the_worker()
                self.tick(*self.prs(pushed, **REMARK))
                self.assertEqual((self.entry()["rounds"]["total"], self.entry()["rounds"]["ci_failed"]), (total, 0))
            self.setUp()

    def test_a_push_at_the_limit_does_not_tell_the_owner_of_the_limit(self):
        self.config(round_limits={"ci_failed": 1})
        self.set_prs(*self.prs("sha3", **FAILS))
        self.done_while_the_precheck_reads()
        self.assertIsNone(self.state_file("pending.json"))
        self.assertEqual(self.tick(), ([key(1)], []))

    def test_the_push_of_the_worker_is_taken_back(self):
        self.done(1, "sha2")
        self.tick(*self.prs("sha2"))
        self.assert_rounds(1, "sha2")
        self.tick(*self.prs("sha1", **FAILS))
        self.assert_rounds(0, None)

    def test_the_push_of_the_worker_is_taken_back_before_a_precheck_saw_it(self):
        self.done(1, "sha2")
        self.five_minutes_pass()
        self.tick(*self.prs("sha1", **FAILS))
        self.assert_rounds(0, None)

    def test_reset_rounds_while_the_precheck_reads(self):
        self.done(1, "sha2")
        self.set_prs(*self.prs("sha2"))
        self.precheck_while(lambda: self.run_script("state.py", "reset-rounds", key(1)), after=True)
        self.assert_rounds(0, None)


class AMovedWorkerInTheSameSecond(OldReads):
    def test_the_next_worker_does_not_start_on_the_old_head(self):
        now = state_files.utcnow()

        def stop():
            self.done(1, "sha1", "--moved")
            self.edit_state("workers.json", lambda w: w[key(1)]["moved"][-1].update(at=now.isoformat()))
        self.set_prs(*self.prs("sha1", **FAILS, **REMARK))
        with mock.patch.object(precheck.state_files, "utcnow", lambda: now):
            self.precheck_while(stop, after=True)
        self.route_all()
        self.assertEqual([r["head_sha"] for r in self.start_all()], [])
        self.set_prs(*self.prs("sha2", **FAILS, **REMARK))
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual([r["head_sha"] for r in self.start_all()], ["sha2"])


class TheNextWorkerStartsOnWhatTheLastOnePushed(OldReads):
    def assert_waits_for_the_push(self):
        self.assertEqual(self.start_all(), [])
        self.assertIn("what the last worker pushed", self.show()["waiting"][key(1)])
        self.set_prs(*self.prs("sha2", **REMARK))
        self.assertEqual(self.precheck().returncode, 0)
        [record] = self.start_all()
        self.assertEqual((record["head_sha"], [e["kind"] for e in record["events"]]), ("sha2", ["comment"]))
        self.assert_rounds(1, "sha2")

    def test_a_comment_that_came_with_the_old_head(self):
        self.set_prs(*self.prs("sha1", **FAILS, **REMARK))
        self.done_while_the_precheck_reads()
        self.route_all()
        self.assert_waits_for_the_push()

    def test_a_comment_that_an_agent_routes_after_the_worker_ended(self):
        for head in ("sha1", "sha1b"):
            with self.subTest(head):
                self.setUp()
                self.set_prs(*self.prs(head, **REMARK))
                self.assertEqual(self.precheck().returncode, 0)
                self.done(1, "sha2")
                self.route_all()
                self.assert_waits_for_the_push()

    def test_it_waits_five_minutes_at_most(self):
        self.set_prs(*self.prs("sha1", **REMARK))
        self.precheck()
        self.done(1, "sha2")
        self.route_all()
        self.assertEqual([r["head_sha"] for r in self.start_five_minutes_later()], ["sha1"])

    def test_it_waits_for_nothing_when_the_last_one_pushed_nothing(self):
        self.set_prs(*self.prs("sha1", **REMARK))
        self.precheck()
        self.done(1, "sha1")
        self.route_all()
        self.assertEqual([r["head_sha"] for r in self.start_all()], ["sha1"])


class WhatAnOldReadSaysOfTheHead(OldReads):
    """A conflict, a failed check, and a finding that the precheck read as the worker ended."""

    CASES = (("ci_failed", "sha1b", FAILS), ("conflict", "sha1", CONFLICT), ("verifier", "sha1", {}))

    def read_as_the_worker_ends(self, kind, sha, fields):
        self.setUp()
        self.config(verifier_artifacts_dir="state/verifications")
        if kind == "verifier":
            self.verifier_finds_a_defect(sha)
        self.set_prs(*self.prs(sha, **fields))
        self.done_while_the_precheck_reads()
        self.assertIsNone(self.state_file("pending.json"))

    def test_it_wakes_nobody_when_the_push_ended_it(self):
        for kind, sha, fields in self.CASES:
            with self.subTest(kind):
                self.read_as_the_worker_ends(kind, sha, fields)
                self.assertEqual(self.tick(*self.prs("sha2")), ([], []))

    def test_it_starts_a_worker_a_minute_later_when_it_is_still_there(self):
        for kind, sha, fields in self.CASES:
            with self.subTest(kind):
                self.read_as_the_worker_ends(kind, sha, fields)
                head = "sha1" if kind == "verifier" else "sha2"  # the finding is on this commit alone
                self.five_minutes_pass()
                self.assertEqual(self.tick(*self.prs(head, **fields))[0], [key(1)])
                self.assertEqual([e["kind"] for e in self.workers()[key(1)]["events"]], [kind])

    def test_a_push_of_a_person_that_was_read_then_starts_a_worker_a_minute_later(self):
        for kind, _, fields in self.CASES:
            with self.subTest(kind):
                self.read_as_the_worker_ends(kind, "sha3", fields)
                self.assertEqual(self.tick()[0], [key(1)])

    def test_while_github_shows_the_old_head(self):
        late = {"checks": [check("lint"), check("test")]}
        self.done(1, "sha2")
        self.assertEqual(self.tick(*self.prs("sha1", **late)), ([], []))
        self.assertEqual(self.tick(*self.prs("sha2")), ([], []))

    def test_when_the_old_head_stays(self):
        late = {"checks": [check("lint"), check("test")]}
        self.done(1, "sha2")
        self.assertEqual(self.tick(*self.prs("sha1", **late)), ([], []))
        self.five_minutes_pass()
        self.assertEqual(self.tick()[0], [key(1)])


    def test_a_conflict_that_was_gone_then_and_came_back_starts_a_worker(self):
        self.done(1, "sha1")
        self.tick(*self.prs("sha1"))
        self.assertEqual(self.tick(*self.prs("sha1", **CONFLICT))[0], [key(1)])
        self.set_prs(*self.prs("sha2"))
        self.done_while_the_precheck_reads()
        self.assertEqual(self.tick(*self.prs("sha2", **CONFLICT))[0], [key(1)])

    def test_the_outlook_names_a_conflict_that_waits(self):
        self.read_as_the_worker_ends("conflict", "sha3", CONFLICT)
        self.assertIsNotNone(self.outlook()["prs"][key(1)]["work"])

    def test_the_pr_above_waits_for_a_conflict_that_waits(self):
        self.done(1, "sha1")
        self.baseline(*stack(1, 2))
        self.assertEqual(self.tick(*stack(1, 2, pr1=FAILS))[0], [key(1)])
        self.set_prs(*stack(1, 2, pr1=dict(CONFLICT, sha="sha3"), pr2=CONFLICT))
        self.done_while_the_precheck_reads()
        self.route_all()
        self.assertEqual(self.start_all(), [])
        self.assertEqual(self.tick()[0], [key(1)])


class AFailureOfAnOldCommitInTheQueue(OldReads):
    LATE = {"checks": [check("lint"), check("test")]}

    def queue_a_late_failure(self, **more):
        """A second check fails on sha1, and an agent routes that after the worker pushed sha2 and ended."""
        self.set_prs(*self.prs("sha1", **self.LATE, **more))
        self.assertEqual(self.precheck().returncode, 0)
        self.done(1, "sha2")
        self.route_all()
        self.assertEqual(self.state_of(1), "queued")

    def test_it_starts_no_worker(self):
        self.queue_a_late_failure()
        self.assertEqual(self.tick(*self.prs("sha2")), ([], []))
        self.assertEqual(self.workers(), {})

    def test_the_rest_of_the_work_stays(self):
        self.queue_a_late_failure(**REMARK)
        self.assertEqual(self.tick(*self.prs("sha2", **REMARK))[0], [key(1)])
        self.assertEqual([e["kind"] for e in self.workers()[key(1)]["events"]], ["comment"])

    def test_a_failure_of_the_new_commit_starts_one(self):
        self.queue_a_late_failure()
        self.assertEqual(self.tick(*self.prs("sha2", **self.LATE))[0], [key(1)])
        self.assertIn("sha2", [e["detail"]["sha"] for e in self.workers()[key(1)]["events"]])

    def test_a_failure_dropped_after_an_old_read_comes_again(self):
        self.set_prs(*self.prs("sha2", **self.LATE))
        self.done(1, "sha2")
        self.assertEqual(self.precheck().returncode, 0)
        self.route_all()
        self.assertEqual(self.tick(*self.prs("sha1")), ([], []))
        self.assertEqual(self.workers(), {})
        self.assertEqual(self.tick(*self.prs("sha2", **self.LATE))[0], [key(1)])
        self.assertEqual([e["detail"]["sha"] for e in self.workers()[key(1)]["events"]], ["sha2"])

    def queue_a_failure_of_sha2_behind_a_hold(self):
        self.done(1, "sha2")
        self.assertEqual(self.tick(*self.prs("sha2")), ([], []))
        self.set_prs(*self.prs("sha2", **FAILS))
        self.assertEqual(self.precheck().returncode, 0)
        self.run_script("state.py", "hold", REPO, "1", "--for", "1h")
        self.route_all()
        self.assertEqual(self.state_of(1), "queued")

    def test_a_kill_while_it_is_dropped_loses_no_failure(self):
        for n in range(1, 20):
            with self.subTest(n):
                self.setUp()
                self.queue_a_failure_of_sha2_behind_a_hold()
                self.run_script("state.py", "release", REPO, "1")
                self.set_prs(*self.prs("sha3"))
                r = subprocess.run([sys.executable, os.path.join(HERE, "die_before.py"), str(n), "precheck.py", "--home",
                                    self.home], env=self.script_env(), timeout=60, capture_output=True, text=True)
                self.assertEqual(self.tick(*self.prs("sha2", **FAILS))[0], [key(1)])
            if r.returncode != KILLED:
                return
        self.fail("the precheck never came to its end")

    def test_a_draft_that_fails_too_starts_one_once_it_is_ready(self):
        for draft in (FAILS, {}):  # the checks of the draft failed, or still ran
            with self.subTest(draft):
                self.setUp()
                self.config(exclude={"drafts": "true"})
                self.queue_a_failure_of_sha2_behind_a_hold()
                self.tick(*self.prs("sha3", draft=True, **draft))
                self.tick(*self.prs("sha3", draft=True, **FAILS))
                self.run_script("state.py", "release", REPO, "1")
                self.assertEqual(self.tick(*self.prs("sha3", **FAILS))[0], [key(1)])

    def test_the_pr_of_a_lost_worker_stays_queued(self):
        self.lose_the_worker()
        self.assertEqual(self.tick(*self.prs("sha2"))[0], [key(1)])


class AShortSha(OldReads):
    FULL = "0123456789abcdef0123456789abcdef01234567"

    def test_done_refuses_it_and_changes_nothing(self):
        before = self.workers(), self.state_file("rounds.json")
        for sha in (self.FULL[:7], self.FULL[:39], self.FULL[:7].upper()):
            r = self.run_script("state.py", "done", key(1), "--run", before[0][key(1)]["run"], "--head-sha", sha)
            self.assertEqual((r.returncode, r.stdout), (2, ""), sha)
            self.assertIn("all 40 digits", r.stderr)
            self.assertEqual((self.workers(), self.state_file("rounds.json")), before)
        self.done(1, self.FULL)
        self.tick(*self.prs(self.FULL))
        self.assert_rounds(1, self.FULL)


if __name__ == "__main__":
    unittest.main()
