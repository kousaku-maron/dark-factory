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
from test_crazy_diamond import HERE, check, comment, minutes_ago, pr_node
from test_stack_order import StackCase, key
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
        [record] = self.start_all()
        self.assertEqual(record["head_sha"], "sha1")
        self.done(1, "sha1", "--moved")
        self.tick(*self.prs("sha2", **REMARK))
        self.assert_rounds(1, "sha2")

    def test_the_next_worker_starts_on_the_old_head_and_is_lost(self):
        self.set_prs(*self.prs("sha1", **FAILS, **REMARK))
        self.done_while_the_precheck_reads()
        self.route_all()
        self.assertEqual([r["head_sha"] for r in self.start_all()], ["sha1"])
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
        [record] = self.start_all()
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
                self.assertEqual([r["head_sha"] for r in self.start_all()], ["sha3"])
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
        self.edit_state("rounds.json", lambda r: r["prs"][key(1)]["worker_push"].update(at=minutes_ago(6)))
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


if __name__ == "__main__":
    unittest.main()
