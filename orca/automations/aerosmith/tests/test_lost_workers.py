"""A worker that ends without its report: its bundle goes back to the queue, and its tasks stop at the limit of tries.

Runs the real scripts against tests/fake_orca.py, which says what Orca says of each worker.
"""
import datetime
import json
import os
import unittest

from test_aerosmith import A, D, base_config, body, issue, key, pr, row
from test_state_writer import Race

LIVE = {"state": "ready", "stage": "input_accepted", "liveness": "live"}
EXITED = dict(LIVE, liveness="exited")
UNCLEAR = {"no proof that it lives": dict(LIVE, liveness="unverifiable"),
           "failed, and its terminal lives": {"state": "failed", "stage": "settled", "liveness": "live"}}
TIMES = ("started_at", "asked_at", "ended_at", "silent_since")
FIRST, SECOND = f"{A}-b1", f"{D}-b1"
PR = pr(11)


class LostWorker(Race):
    def setUp(self):
        super().setUp()
        self.at_once(1)
        self.write_fixture(dict(self.fx, rows=[row(A), row(D)]))
        self.tick()
        self.workers = {}

    def at_once(self, workers):
        self.write_config(dict(base_config(), max_parallel_workers=str(workers)))

    def tick(self):
        """One precheck and the agent it wakes, which labels, routes, and starts no worker. Returns the batch or None."""
        r = self.precheck()
        self.assertIn(r.returncode, (0, 1), r.stdout + r.stderr)
        self.assertNotIn("busy", r.stdout)
        return self.agent_run()[0] if r.returncode == 0 else None

    def begin(self, dispatch, says=LIVE):
        """`next` and `started` with this dispatch, of which Orca says that; returns what `next` printed."""
        b = self.ok("next")
        self.ok("started", b["bundle"], "--run", str(b["run"]), "--item", "1", "--dispatch", dispatch)
        self.orca(**{dispatch: says})
        return b

    def orca(self, **says):
        """What Orca says from now on of these workers. None: it knows no such worker."""
        self.workers.update(says)
        with open(self.orca_file, "w", encoding="utf-8") as f:
            json.dump(self.workers, f)

    def orca_calls(self):
        with open(f"{self.orca_file}.log", encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    def minutes_pass(self, minutes):
        ledger = self.ledger()
        for b in ledger["bundles"].values():
            for name in TIMES:
                if b.get(name):
                    b[name] = (datetime.datetime.fromisoformat(b[name]) - datetime.timedelta(minutes=minutes)).isoformat()
        self.save("state", ledger)

    def half_an_hour(self):
        """The time from one precheck to the next, then that precheck and its agent."""
        self.minutes_pass(30)
        return self.tick()

    def run_of(self, bundle=FIRST):
        b = self.ledger()["bundles"][bundle]
        return b["state"], b["run"], b["dispatch"]

    def tries(self, tid=body(A)):
        task = self.ledger()["tasks"][tid]
        return task["state"], task["attempts"]

    def lose(self, dispatch):
        """The worker ends without a report, and two prechecks later it is given up. Returns the last one's batch."""
        self.orca(**{dispatch: EXITED})
        self.half_an_hour()
        return self.half_an_hour()


class BackToTheQueue(LostWorker):
    def test_a_worker_that_ended_frees_its_slot_and_its_bundle_starts_again(self):
        for name, says in (("exited", EXITED), ("unknown to Orca", None),
                           ("its report was never handled", dict(LIVE, state="succeeded", stage="settled"))):
            with self.subTest(name):
                self.begin("w1", says)
                self.assertIsNone(self.half_an_hour(), "the agent may still handle its report")
                self.assertEqual(self.run_of(), ("running", 1, "w1"))
                self.assertEqual(self.half_an_hour()["workers"]["startable"], 1)
                self.assertEqual(self.run_of(), ("queued", 2, None))
                again = self.begin("w2", EXITED)
                self.assertEqual((again["bundle"], again["run"], [t["id"] for t in again["tasks"]]), (FIRST, 2, [body(A)]))
                self.assertIsNone(self.half_an_hour(), "the second worker has a grace of its own")
                self.assertEqual(self.run_of(), ("running", 2, "w2"))
            self.setUp()

    def test_a_worker_at_work_keeps_its_bundle_however_long_it_takes(self):
        self.begin("w1")
        for _ in range(3):
            self.minutes_pass(24 * 60)
            self.tick()
        self.assertEqual((self.run_of(), self.tries()), (("running", 1, "w1"), ("bundled", 1)))
        self.assertEqual(self.orca_calls(), [["orchestration", "worker-show", "--dispatch", "w1", "--json"]] * 3)

    def test_a_worker_that_lives_after_orca_said_it_ended_keeps_its_bundle(self):
        self.begin("w1", None)
        self.half_an_hour()
        self.orca(w1=LIVE)
        self.half_an_hour()
        self.assertEqual(self.run_of(), ("running", 1, "w1"))
        self.orca(w1=None)
        self.assertIsNone(self.half_an_hour())
        self.assertEqual(self.run_of(), ("running", 1, "w1"), "the grace starts again")

    def test_a_worker_orca_says_nothing_clear_about_counts_as_alive(self):
        for name, says in dict(UNCLEAR, **{"Orca does not run": None}).items():
            with self.subTest(name):
                self.begin("w1", says)
                if says is None:
                    os.remove(self.orca_file)
                for _ in range(3):
                    self.minutes_pass(7 * 60)
                    self.tick()
                self.assertEqual((self.run_of(), self.tries()), (("running", 1, "w1"), ("bundled", 1)))
            self.setUp()

    def test_an_end_that_orca_no_longer_confirms_waits_for_a_clear_answer(self):
        self.begin("w1", EXITED)
        self.half_an_hour()
        self.orca(w1=UNCLEAR["no proof that it lives"])
        for _ in range(3):
            self.minutes_pass(7 * 60)
            self.tick()
        self.assertEqual(self.run_of(), ("running", 1, "w1"))
        self.orca(w1=EXITED)
        self.half_an_hour()
        self.assertEqual(self.run_of(), ("queued", 2, None))

    def test_the_answers_about_two_bundles_at_the_same_run_are_kept_apart(self):
        for says in ((EXITED, LIVE), (LIVE, EXITED)):
            with self.subTest(says=says):
                self.at_once(2)
                self.assertEqual([self.begin(w, s)["run"] for w, s in zip(("w1", "w2"), says)], [1, 1])
                self.half_an_hour()
                self.half_an_hour()
                expected = {id(EXITED): ("queued", 2, None)}
                self.assertEqual([self.run_of(FIRST), self.run_of(SECOND)],
                                 [expected.get(id(s), ("running", 1, w)) for w, s in zip(("w1", "w2"), says)])
            self.setUp()

    def test_an_agent_that_sees_the_end_ends_the_run_although_the_terminal_lives(self):
        self.begin("w1")
        self.assertEqual(self.ok("done", FIRST, "--run", "1", "--dispatch", "w1"), {"bundle": FIRST, "lost": True})
        self.assertEqual(self.run_of(), ("running", 1, "w1"), "the next precheck gives the run up")
        self.minutes_pass(1)
        self.tick()
        self.assertEqual((self.run_of(), self.tries()), (("queued", 2, None), ("bundled", 2)))
        for run in ("1", "2"):
            self.assertEqual(self.ended_by_hand(run, "w1"), 1)
        self.assertEqual(self.run_of(), ("queued", 2, None))

    def ended_by_hand(self, run, dispatch):
        return self.run_script("state.py", "done", FIRST, "--run", run, "--dispatch", dispatch).returncode

    def test_only_the_end_of_the_recorded_worker_ends_the_run_by_hand(self):
        self.ok("next")
        self.assertEqual(self.ended_by_hand("1", "w1"), 1, "no worker is recorded")
        self.ok("started", FIRST, "--run", "1", "--dispatch", "w1")
        self.orca(w1=LIVE)
        self.assertEqual(self.ended_by_hand("1", "w2"), 1, "a second worker that was refused and stopped")
        self.assertEqual(self.run_script("state.py", "done", FIRST, "--run", "1").returncode, 2)
        self.half_an_hour()
        self.assertEqual(self.run_of(), ("running", 1, "w1"))


class Tries(LostWorker):
    def test_the_second_lost_worker_stops_the_tasks_and_the_owner_is_told_once(self):
        self.begin("w1")
        self.assertEqual(self.lose("w1")["events"], [])
        self.assertEqual(self.tries(), ("bundled", 2))
        self.begin("w2")
        [event] = self.lose("w2")["events"]
        self.assertEqual({k: event[k] for k in ("id", "kind", "bundle", "ticket", "item", "tasks", "dispatch")},
                         {"id": f"worker_lost:{FIRST}:2", "kind": "worker_lost", "bundle": FIRST, "ticket": A, "item": 1,
                          "tasks": [body(A)], "dispatch": "w2"})
        self.assertEqual((self.tries(), self.run_of()[0]), (("stopped", 2), "stopped"))
        self.assertIn("2 workers", self.ledger()["tasks"][body(A)]["reason"])
        self.assertEqual((self.half_an_hour() or {}).get("events", []), [])
        self.assertEqual(self.run_of()[0], "stopped")

    def test_the_owner_can_open_a_stopped_task_again(self):
        self.begin("w1")
        self.lose("w1")
        self.begin("w2")
        self.lose("w2")
        self.ok("reopen-task", body(A))
        self.tick()
        self.assertEqual(self.run_of(f"{A}-b2"), ("queued", 1, None))

    def test_a_run_that_got_no_worker_is_no_try(self):
        for _ in range(3):
            self.ok("next")
            self.half_an_hour()
        self.assertEqual((self.run_of(), self.tries()), (("queued", 4, None), ("bundled", 1)))

    def test_only_the_tasks_at_the_limit_stop_and_the_others_go_on(self):
        self.begin("w1")
        self.lose("w1")
        self.edit_rows(**{A: {"body": issue(1), "edited": "2026-12-02T00:00:00.000Z"}})
        self.tick()
        self.assertEqual((self.tries(), self.tries(key(1))), (("bundled", 2), ("bundled", 1)))
        self.begin("w2")
        [event] = self.lose("w2")["events"]
        self.assertEqual(event["tasks"], [body(A)])
        self.assertEqual((self.tries(), self.tries(key(1)), self.run_of()), (("stopped", 2), ("bundled", 2),
                                                                             ("queued", 3, None)))
        self.assertEqual([t["id"] for t in self.begin("w3")["tasks"]], [key(1)])

    def test_a_task_that_comes_after_the_worker_ended_waits_for_the_next_one(self):
        self.begin("w1", EXITED)
        self.half_an_hour()
        self.edit_rows(**{A: {"body": issue(1), "edited": "2026-12-02T00:00:00.000Z"}})
        self.minutes_pass(5)
        self.orca(w1=UNCLEAR["no proof that it lives"])
        self.tick()
        self.assertEqual(self.tasks(A)[key(1)], "open")
        self.orca(w1=EXITED)
        self.half_an_hour()
        self.assertEqual((self.tries(), self.tries(key(1))), (("bundled", 2), ("bundled", 1)))

    def test_the_owner_is_told_on_the_ticket_of_the_task_that_stopped(self):
        goal = pr(100)
        self.set_pr(goal)
        self.edit_rows(**{A: {"body": issue(1), "edited": "2026-12-02T00:00:00.000Z"},
                          D: {"body": issue(2), "edited": "2026-12-02T00:00:00.000Z"}})
        self.precheck()
        self.agent_run(targets={key(1): 100, key(2): 100})
        ledger = self.ledger()
        bid = ledger["tasks"][key(1)]["bundle"]
        self.assertEqual(ledger["tasks"][key(2)]["bundle"], bid)
        ledger["tickets"][D]["item"] = 77
        ledger["tasks"][key(2)]["attempts"] = 2
        ledger["bundles"][bid]["seq"] = 0
        self.save("state", ledger)
        self.assertEqual(self.begin("w1")["bundle"], bid)
        [event] = self.lose("w1")["events"]
        self.assertEqual((event["tasks"], event["ticket"], event["tickets"], event["item"]), ([key(2)], D, [D], 77))

    def test_a_ticket_that_was_withdrawn_gets_no_further_worker(self):
        self.begin("w1")
        self.edit_rows(**{A: {"status": "Done"}})
        self.lose("w1")
        self.assertEqual((self.run_of()[0], self.tries()), ("stopped", ("open", 1)))
        self.assertEqual(self.begin("w2")["bundle"], SECOND)
        self.edit_rows(**{A: {"status": "Todo"}})
        self.tick()
        self.assertEqual(self.run_of(f"{A}-b2"), ("queued", 1, None))

    def with_a_pr(self):
        """The first bundle has a PR, and w2 works on more tasks for it."""
        self.begin("w1")
        self.set_pr(PR)
        self.report(FIRST, pr=PR, handled=[body(A)])
        self.edit_rows(**{A: {"body": issue(1), "edited": "2026-12-02T00:00:00.000Z"}})
        self.tick()

    def test_a_lost_worker_of_a_pr_that_landed_or_closed_is_not_followed_by_one_on_that_pr(self):
        for state, of_first in (("MERGED", "merged"), ("CLOSED", "stopped")):
            with self.subTest(state):
                self.with_a_pr()
                self.begin("w2")
                self.set_pr(PR, state=state)
                batch = self.lose("w2")
                self.assertEqual([e["kind"] for e in batch["events"]], ["pr_closed"] if state == "CLOSED" else [])
                self.assertEqual((self.run_of()[0], self.tasks(A)[body(A)]), (state.lower(), of_first))
                self.assertEqual((self.run_of(f"{A}-b2"), self.tries(key(1))), (("queued", 1, None), ("bundled", 2)))
            self.setUp()

    def test_the_owners_answer_about_a_pr_outlives_a_lost_worker(self):
        self.with_a_pr()
        self.begin("w2")
        self.set_pr(PR, draft=False, review="REVIEW_REQUIRED")
        self.edit_rows(**{A: {"body": issue(1) + " " + issue(2), "edited": "2026-12-03T00:00:00.000Z"}})
        self.tick()
        self.assertEqual(self.tasks(A)[key(2)], "open", "the owner is asked")
        self.ok("answer", A, "new")
        self.lose("w2")
        self.assertEqual((self.run_of()[0], self.ledger()["tasks"][key(2)]["bundle"]), ("pr_open", f"{A}-b2"))

    def test_the_owners_answer_about_a_bundle_without_a_pr_outlives_a_lost_worker(self):
        for answer, bundle in (("new", f"{A}-b2"), ("merge", FIRST)):
            for answered_late in (False, True):
                with self.subTest(answer, answered_late=answered_late):
                    self.write_config(dict(base_config(), max_parallel_workers="1", merge={"draft": "ask"}))
                    self.begin("w1")
                    self.edit_rows(**{A: {"body": issue(1), "edited": "2026-12-02T00:00:00.000Z"}})
                    self.tick()
                    if not answered_late:
                        self.ok("answer", A, answer)
                    self.lose("w1")
                    if answered_late:
                        self.assertEqual(self.tasks(A)[key(1)], "open")
                        self.ok("answer", A, answer)
                        self.tick()
                    self.assertEqual((self.run_of(), self.ledger()["tasks"][key(1)]["bundle"]),
                                     (("queued", 2, None), bundle))
                self.setUp()

    def test_a_run_that_got_no_worker_does_not_start_again_on_a_pr_that_landed(self):
        self.with_a_pr()
        self.ok("next")
        self.set_pr(PR, state="MERGED")
        self.half_an_hour()
        self.assertEqual((self.run_of()[0], self.tasks(A)[body(A)]), ("merged", "merged"))
        self.assertEqual((self.run_of(f"{A}-b2"), self.tries(key(1))), (("queued", 1, None), ("bundled", 1)))

    def test_a_ticket_that_was_withdrawn_does_not_lead_the_next_run(self):
        self.set_pr(pr(100), state="MERGED")
        self.edit_rows(**{A: {"body": issue(1), "edited": "2026-12-02T00:00:00.000Z"},
                          D: {"body": issue(2), "edited": "2026-12-02T00:00:00.000Z"}})
        self.precheck()
        self.agent_run(targets={key(1): 100, key(2): 100})
        ledger = self.ledger()
        bid = ledger["tasks"][key(1)]["bundle"]
        ledger["bundles"][bid]["seq"] = 0
        self.save("state", ledger)
        self.assertEqual(self.begin("w1")["ticket"], A)
        self.edit_rows(**{A: {"status": "Done"}})
        self.lose("w1")
        again = self.begin("w2")
        self.assertEqual((again["bundle"], again["ticket"], list(again["tickets"]), [t["id"] for t in again["tasks"]]),
                         (bid, D, [D], [key(2)]))

    def stop_the_first_of_two_tickets(self):
        """A's task and then D's wait for one PR. The second worker of A's is lost, and D's goes on. Returns the bundle."""
        self.set_pr(pr(100), state="MERGED")
        self.edit_rows(**{A: {"body": issue(1), "edited": "2026-12-02T00:00:00.000Z"}})
        self.precheck()
        self.agent_run(targets={key(1): 100})
        ledger = self.ledger()
        bid = ledger["tasks"][key(1)]["bundle"]
        ledger["bundles"][bid]["seq"] = 0
        self.save("state", ledger)
        self.begin("w1")
        self.lose("w1")
        self.edit_rows(**{D: {"body": issue(2), "edited": "2026-12-02T00:00:00.000Z"}})
        self.precheck()
        self.agent_run(targets={key(2): 100})
        self.assertEqual(list(self.begin("w2")["tickets"]), [A, D])
        [event] = self.lose("w2")["events"]
        self.assertEqual((event["bundle"], event["ticket"], event["tasks"]), (bid, A, [key(1)]))
        return bid

    def test_a_ticket_whose_task_stopped_does_not_lead_the_next_run(self):
        bid = self.stop_the_first_of_two_tickets()
        again = self.begin("w3")
        self.assertEqual((again["bundle"], again["ticket"], list(again["tickets"]), [t["id"] for t in again["tasks"]]),
                         (bid, D, [D], [key(2)]))

    def test_a_stopped_task_that_opens_again_brings_its_ticket_back(self):
        bid = self.stop_the_first_of_two_tickets()
        self.ok("reopen-task", key(1))
        self.tick()
        again = self.begin("w3")
        self.assertEqual((again["bundle"], again["ticket"], list(again["tickets"]), [t["id"] for t in again["tasks"]]),
                         (bid, D, [D, A], [key(2), key(1)]))

    def test_a_bundle_with_a_pr_goes_on_following_it_when_its_new_tasks_stop(self):
        self.with_a_pr()
        for w in ("w2", "w3"):
            self.assertEqual(self.begin(w)["pr"]["url"], PR)
            batch = self.lose(w)
        self.assertEqual([(e["kind"], e["pr"], e["tasks"]) for e in batch["events"]], [("worker_lost", PR, [key(1)])])
        self.assertEqual((self.tasks(A), self.run_of()[0]), ({body(A): "in_pr", key(1): "stopped"}, "pr_open"))
        self.set_pr(PR, state="MERGED")
        self.tick()
        self.assertEqual((self.tasks(A), self.run_of()[0]), ({body(A): "merged", key(1): "stopped"}, "merged"))


class LateReports(LostWorker):
    """A worker that was given up reports after all."""

    def append_for(self, run, bundle=FIRST):
        payload = {"id": A, "bundle": bundle, "run": run, "heading": f"Bot: run {run}", "text": PR}
        return self.run_script("notion_codex_adapter.py", "append", stdin=json.dumps(payload))

    def test_a_report_in_time_is_the_end_of_the_run(self):
        self.begin("w1", EXITED)
        self.half_an_hour()
        self.report(FIRST, pr=PR, handled=[body(A)])
        self.half_an_hour()
        self.assertEqual((self.run_of(), self.tries()), (("pr_open", 1, None), ("in_pr", 1)))

    def test_a_report_while_a_precheck_gives_the_worker_up_is_kept(self):
        self.begin("w1", EXITED)
        self.half_an_hour()
        self.minutes_pass(30)
        self.assert_busy(self.precheck_while(lambda: self.report(FIRST, pr=PR, handled=[body(A)])))
        self.assertEqual((self.run_of(), self.tries()), (("pr_open", 1, None), ("in_pr", 1)))

    def test_a_late_report_changes_nothing_of_the_next_run(self):
        self.begin("w1")
        self.lose("w1")
        for start in (lambda: None, lambda: self.begin("w2")):  # the bundle waits, then the next worker is at work
            start()
            before = self.ledger()
            self.assertEqual(self.done(FIRST, run=1, pr=PR, handled=[body(A)]).returncode, 1)
            self.assertEqual(self.run_script("state.py", "started", FIRST, "--run", "1", "--dispatch", "w1").returncode, 1)
            for run, bundle in ((1, FIRST), (1, None), (None, FIRST)):
                self.assertEqual(self.append_for(run, bundle).returncode, 3)
            self.assertEqual((self.ledger(), self.appends()), (before, []))
        self.assertEqual(self.append_for("2").returncode, 0, "the next worker's section has its place")
        self.report(FIRST, pr=PR, handled=[body(A)])
        self.assertEqual(self.tries(), ("in_pr", 2))

    def test_a_section_written_while_the_worker_is_given_up_is_recorded_for_its_own_run(self):
        self.begin("w1", EXITED)
        self.half_an_hour()
        self.minutes_pass(30)
        payload = json.dumps({"id": A, "bundle": FIRST, "run": 1, "heading": "Bot: run 1", "text": PR})
        append = [os.path.join(os.path.dirname(__file__), "..", "scripts", "notion_codex_adapter.py"), "--home", self.home,
                  "append", {"stdin": payload}]
        ended = self.race(append, "state.lock", ("precheck.py",))
        self.assertEqual([r.returncode for r in ended], [0, 0], ended)
        self.assertEqual((self.run_of(), self.ledger()["bundles"][FIRST]["appended_runs"]), (("queued", 2, None), [[1, A]]))
        self.assertEqual([w["heading"] for w in self.ledger()["tickets"][A]["own_writes"]], ["Bot: run 1"])


if __name__ == "__main__":
    unittest.main()
