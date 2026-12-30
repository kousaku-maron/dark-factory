"""harvest writes a status only while no one has changed it since the status that the write was decided on: every write
goes through set_status, which reads the version history from that time first. Each test here puts a person's edit where
the runs before the write could not see it, and asserts what Notion took and what the owner was asked."""
import os
import signal
import unittest

from test_harvest import OTHER, OWNER, T1, FixStatusHome, pr

IN_REVIEW = f"status_mismatch:{T1}:draft:In review"
LANDED = f"status_mismatch:{T1}:landed:In progress"
AUTO = {"github_moved": "auto", "owner_changed": "ask", "other_changed": "ask"}
ASK = {"github_moved": "ask", "owner_changed": "ask", "other_changed": "ask"}


class WriteGuardHome(FixStatusHome):
    def taken(self):
        """The statuses Notion took from harvest."""
        return [c["payload"]["status"] for c in self.calls(self.tr_log) if c["op"] == "wrote"]

    def dies_after(self, *names):
        r = self.precheck_dying_after(*names)
        self.assertEqual(r.returncode, -signal.SIGKILL, r.stdout + r.stderr)
        if self.read("pending"):
            os.remove(os.path.join(self.state, "pending.json"))  # the agent took it

    def asked_and_answered_fix(self):
        self.edit("In review", OTHER)
        self.assertEqual(self.events()[IN_REVIEW]["action"], "ask")
        self.assertEqual(self.ledger("fix", IN_REVIEW).returncode, 0)

    def pr_lands(self):
        self.gh["items"] = [pr(2, state="MERGED", merged_at="2026-12-12T00:00:00Z")]

    def assertAsksAndWritesNothing(self, key):
        events = self.events()
        self.assertEqual(self.taken(), [])
        self.assertEqual({k: e["action"] for k, e in events.items()}, {key: "ask"})
        self.assertEqual(self.events(), {})  # once
        return events[key]


class PersonsEditTest(WriteGuardHome):
    """A person's edit that no run before the write could tell of."""

    def test_an_answer_ends_with_its_drift_though_the_run_that_saw_it_go_died(self):
        for modes in (AUTO, ASK):
            for partial in (False, True):
                with self.subTest(modes=modes, partial=partial):
                    self.setUp()
                    self.set_fix(**modes)
                    self.asked_and_answered_fix()
                    self.edit("In progress", OTHER)
                    if partial:
                        with self.view_read_in_part(reads_t1=True):
                            self.dies_after("last-run.json")
                    else:
                        self.dies_after("last-run.json")
                    self.edit("In review", OTHER)
                    self.assertAsksAndWritesNothing(IN_REVIEW)

    def test_an_answer_ends_when_the_status_was_changed_and_set_back_between_two_runs(self):
        self.asked_and_answered_fix()
        self.edit("In progress", OTHER)
        self.edit("In review", OTHER)
        self.assertAsksAndWritesNothing(IN_REVIEW)

    def test_an_edit_only_a_run_that_missed_the_other_ticket_saw_is_not_github_moving_on(self):
        for person, cause in ((OTHER, "other_changed"), (OWNER, "owner_changed")):
            with self.subTest(person=person):
                self.setUp()
                self.pr_3_on_another_ticket_too()
                self.edit("In review", person)
                with self.view_read_in_part(reads_t1=True):  # PR 3 counts for T1 now, so In review looks right
                    self.events()
                    self.events()
                self.assertEqual(self.assertAsksAndWritesNothing(IN_REVIEW)["cause"], cause)

    def test_a_status_set_back_after_it_moved_before_the_write_is_asked_about(self):
        self.pr_lands()
        self.tracker["moved"] = {T1: "In review"}
        self.assertEqual(self.events(), {})
        del self.tracker["moved"]
        self.edit("In review", OTHER)
        self.edit("In progress", OTHER)
        self.assertAsksAndWritesNothing(LANDED)

    def test_a_status_set_back_after_a_run_died_between_its_state_files_is_asked_about(self):
        for lands_first in (True, False):
            with self.subTest(lands_first=lands_first):
                self.setUp()
                self.edit("In review", OTHER)
                self.dies_after("seen.json:2")  # it asked about In review, and observed.json does not say so
                if lands_first:
                    self.pr_lands()
                self.edit("In progress", OTHER)
                self.pr_lands()
                self.assertAsksAndWritesNothing(LANDED)

    def test_a_run_that_missed_the_other_ticket_of_a_pr_does_not_write_the_state_of_that_pr(self):
        self.pr_3_on_another_ticket_too()
        self.edit("Not started", OTHER)  # right for T1, whose only PR is a draft
        self.assertEqual(self.events(), {})
        with self.view_read_in_part(reads_t1=True):
            self.events()
            self.events()
        self.events()
        self.assertEqual(self.taken(), [])


if __name__ == "__main__":
    unittest.main()
