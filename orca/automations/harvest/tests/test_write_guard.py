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
                with self.view_read_in_part(reads_t1=True):  # In review would look right if PR 3 counted for T1
                    self.assertEqual(self.assertAsksAndWritesNothing(IN_REVIEW)["cause"], cause)
                self.assertEqual(self.events(), {})
                self.assertEqual(self.taken(), [])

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


class WhatTheWriteNeedsTest(WriteGuardHome):
    """What makes a write be asked about, and what does not."""

    def assertWritesOnceAndAsksNothing(self, status):
        self.assertEqual(self.events(), {})
        self.assertEqual(self.taken(), [status])
        self.landed(status)
        self.assertEqual(self.events(), {})
        self.assertEqual(self.taken(), [status])

    def test_github_moving_on_is_written_at_once(self):
        self.pr_lands()
        self.assertWritesOnceAndAsksNothing("Done")

    def test_an_answer_is_written_at_once_however_many_runs_there_were_between(self):
        self.set_fix(**ASK)
        self.edit("In review", OTHER)
        self.events()
        self.assertEqual(self.events(), {})
        self.assertEqual(self.ledger("fix", IN_REVIEW).returncode, 0)
        self.assertWritesOnceAndAsksNothing("In progress")

    def test_edits_of_other_properties_ask_nothing(self):
        self.asked_and_answered_fix()
        self.edit_title(OTHER)
        self.edit_title(OWNER)
        self.assertWritesOnceAndAsksNothing("In progress")
        self.edit_title(OTHER)
        self.pr_lands()
        self.assertEqual(self.events(), {})
        self.assertEqual(self.taken(), ["In progress", "Done"])

    def test_a_write_the_config_makes_over_a_persons_edit_asks_nothing(self):
        self.set_fix(github_moved="auto", owner_changed="auto", other_changed="auto")
        self.edit("In review", OTHER)
        self.assertWritesOnceAndAsksNothing("In progress")

    def test_a_status_a_person_set_and_a_run_accepted_is_no_edit_since(self):
        self.edit("Not started", OTHER)  # right for a draft PR
        self.assertEqual(self.events(), {})
        self.pr_lands()
        self.assertWritesOnceAndAsksNothing("Done")

    def test_a_history_that_cannot_tell_is_asked_about_with_the_reason(self):
        self.pr_lands()
        for fixture, value, why in (("history_unreadable", "You need edit access.", "You need edit access."),
                                    ("history_from", "2099-01-01T00:00:00+00:00", "does not reach back")):
            with self.subTest(why=why):
                self.setUp()
                self.pr_lands()
                self.tracker[fixture] = value
                ev = self.assertAsksAndWritesNothing(LANDED)
                self.assertEqual(ev["cause"], "unknown")
                self.assertIn(why, ev["cause_detail"])

    def test_the_new_answer_is_written_after_an_ask_that_replaced_a_write(self):
        self.asked_and_answered_fix()
        self.edit("In progress", OTHER)
        self.edit("In review", OTHER)
        self.assertIn("status changed", self.assertAsksAndWritesNothing(IN_REVIEW)["cause_detail"])
        self.assertEqual(self.ledger("fix", IN_REVIEW).returncode, 0)
        self.assertWritesOnceAndAsksNothing("In progress")

    def test_an_ask_that_replaced_a_write_is_told_again_when_its_run_dies(self):
        for name in ("last-run.json", "pending.json", "seen.json:2"):
            with self.subTest(name=name):
                self.setUp()
                self.asked_and_answered_fix()
                self.edit("In progress", OTHER)
                self.edit("In review", OTHER)
                self.dies_after(name)
                events = self.events()
                self.assertEqual(self.taken(), [])
                self.assertEqual([e["action"] for e in events.values()], [] if name == "seen.json:2" else ["ask"])
                self.assertEqual(self.ledger("fix", IN_REVIEW).returncode, 0)
                self.assertWritesOnceAndAsksNothing("In progress")

    def test_a_run_that_missed_the_other_ticket_of_a_pr_still_writes(self):
        def deleted(other):
            self.tracker["tickets"].remove(other)

        def left_the_data_source(other):
            other["in_data_source"] = False

        def left_the_view(other):
            other["in_view"] = False

        def names_the_pr_no_more(other):
            other["urls"] = []

        def names_the_pr_in_its_body(other):
            other["urls"], other["body_urls"] = [], other["urls"]

        for change in (None, deleted, left_the_data_source, left_the_view, names_the_pr_no_more,
                       names_the_pr_in_its_body):
            with self.subTest(change=change and change.__name__):
                self.setUp()
                self.pr_3_on_another_ticket_too()
                if change:
                    change(self.tracker["tickets"][1])
                self.gh["items"] = [pr(n, state="MERGED", merged_at="2026-12-12T00:00:00Z") for n in (2, 3)]
                with self.view_read_in_part(reads_t1=True):
                    self.assertNotIn(LANDED, self.events())
                    self.assertEqual(self.taken(), ["Done"])

    def test_the_other_ticket_of_a_pr_keeps_it_while_it_names_it(self):
        for body in (False, True):
            with self.subTest(body=body):
                self.setUp()
                self.pr_3_on_another_ticket_too()
                if body:
                    other = self.tracker["tickets"][1]
                    other["urls"], other["body_urls"] = [], other["urls"]
                self.pr_lands()
                self.gh["items"].append(pr(3))  # open: with it, T1 would be in review
                with self.view_read_in_part(reads_t1=True):
                    self.events()
                    self.assertEqual(self.taken(), ["Done"])


class TwoKindsTest(WriteGuardHome):
    """all_prs_closed with a set_to: it is about whatever status the ticket has, next to a status_mismatch."""

    def setUp(self):
        super().setUp()
        self.config["status_map"]["all_closed"] = {"allowed": ["Archived"], "set_to": "Archived"}
        self.set_fix(**ASK)
        self.gh["items"] = [pr(2, state="CLOSED")]
        self.closed, self.mismatch = sorted(self.events())

    def test_an_answer_to_the_newer_of_two_asks_is_enough(self):
        self.edit("In review", OTHER)
        self.events()
        self.edit("In progress", OTHER)
        self.assertEqual(list(self.events()), [self.mismatch])  # asked again, about a status set since the other ask
        for key in (self.closed, self.mismatch):
            self.assertEqual(self.ledger("fix", key).returncode, 0)
        self.assertEqual(self.events(), {})
        self.assertEqual(self.taken(), ["Archived"])

    def test_an_answer_told_as_outdated_is_not_used_when_the_status_comes_back(self):
        self.edit("In review", OTHER)
        self.assertEqual(self.ledger("fix", self.closed).returncode, 0)
        self.assertIn("answer_outdated", self.events_while_a_person_sets("In progress")[self.closed])
        self.events()
        self.events()
        self.assertEqual(self.taken(), [])

    def events_while_a_person_sets(self, status):
        """The events of a run that lists the tickets before a person sets a status, and reads GitHub after it."""
        listed = self.tracker["tickets"][0]["status"]
        self.tracker["edit_after_list"] = {"id": T1, "by": OTHER, "from": listed, "status": status}
        events = self.events()
        del self.tracker["edit_after_list"]
        self.tracker["tickets"][0]["status"] = status
        return events


if __name__ == "__main__":
    unittest.main()
