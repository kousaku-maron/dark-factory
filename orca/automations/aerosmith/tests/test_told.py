"""What becomes of a question, a handoff, and an event when the agent dies before it told the owner or the worker, and
after. Until the agent acknowledges that it told them, the next agent gets the same thing to tell; from then on, none.

Runs the real scripts as test_aerosmith.py does. An agent is dead an hour after it last wrote processing.json.
"""
import json
import os
import unittest

from test_aerosmith import A, D, E, base_config, base_fixture, body, issue, key, pr, row
from test_state_writer import Race

PR = pr(21)
BUNDLE, WORKER = f"{A}-b1", f"dispatch-{A}-b1"


class Agent(Race):
    """The steps of an agent, each of which may be its last. The worker of A's bundle runs."""

    def setUp(self):
        super().setUp()
        self.write_config(dict(base_config(), max_parallel_workers="1"))
        self.write_fixture(dict(base_fixture(), rows=[row(A), row(D), row(E)]))
        self.assertEqual(self.precheck().returncode, 0)
        self.agent_run()
        self.assertEqual(self.start()["bundle"], BUNDLE)

    def add_issues(self, *ns):
        self.edit_rows(**{A: {"body": " ".join(issue(n) for n in ns), "edited": f"2026-12-02T00:0{len(ns)}:00.000Z"}})

    def claim(self):
        r = self.precheck()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return self.ok("claim")

    def die(self):
        self.age("processing")

    def pending(self):
        """What the next precheck has for an agent."""
        self.precheck()
        return self.read("pending") or {"triage": [], "route": [], "changed": [], "events": [], "idle": []}

    def triage(self, goal):
        """Claims, labels issue 1, and names this goal for it."""
        self.claim()
        self.ok("label", key(1), "bug")
        self.ok("target", key(1), goal, "--source", "inferred", "--evidence", "a test")

    def route(self, goal):
        [r] = [r for r in self.ok("route")["routes"] if r.get("goal") == goal]
        return r

    def refused(self, *args):
        r = self.run_script("state.py", *args)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        return r.stderr


class AsksTheOwner(Agent):
    def assert_asked_until_acked(self, goal):
        first = self.route(goal)
        self.assertEqual(first["to"], "ask")
        self.die()
        self.assertIn(goal, self.pending()["route"], "the owner was not asked, and nobody will")
        self.ok("claim")
        self.assertEqual(self.route(goal), first)
        self.refused("ack-ask", goal, body(E))
        self.ok("ack-ask", goal, key(1))
        self.assertEqual(self.route(goal)["to"], "asked")
        self.die()
        self.assertNotIn(goal, self.pending()["route"])

    def in_review(self):
        """A's PR is in review, and issue 1 would go into it."""
        self.report(BUNDLE, pr=PR, handled=[body(A)])
        self.set_pr(PR, draft=False)
        self.add_issues(1)
        self.triage("none")

    def test_whether_a_task_may_go_into_a_bundles_pr(self):
        self.in_review()
        self.assert_asked_until_acked(A)

    def test_whether_a_task_may_go_into_a_goal_pr_of_someone_else(self):
        self.edit_pr(pr(100), state="OPEN", isDraft=True, reviewDecision="", author="someone-else")
        self.add_issues(1)
        self.triage("100")
        self.assert_asked_until_acked("pr#100")

    def test_which_pr_caused_an_issue(self):
        self.add_issues(1)
        self.claim()
        self.ok("label", key(1), "bug")
        self.die()
        needs = [(t["id"], t["needs"]) for e in self.pending()["triage"] for t in e["tasks"]]
        self.assertEqual(needs, [(key(1), ["target"])])
        self.ok("claim")
        self.ok("ask-target", key(1))
        self.die()
        self.assertEqual(self.pending()["triage"], [])

    def test_an_answer_to_an_agent_that_died_after_it_asked_counts(self):
        self.in_review()
        self.assertEqual(self.route(A)["to"], "ask")
        self.die()
        self.ok("answer", A, "new")
        self.assertIn(A, self.pending()["route"])
        self.ok("claim")
        r = self.route(A)
        self.assertEqual((r["to"], r["bundle"]), ("new", f"{A}-b2"))

    def test_whether_to_open_a_task_again_that_no_worker_touched(self):
        for _ in range(3):
            self.report(self.ledger()["tasks"][body(A)]["bundle"], pr=None, left=[body(A)])
            self.edit_ledger(lambda led: [b.update(state="stopped") for b in led["bundles"].values()
                                          if b["goal"] != A])
            if self.tasks(A)[body(A)] == "open":
                self.claim()
                self.ok("route")
                self.release()
                self.start()
        self.assertEqual(self.tasks(A)[body(A)], "stopped")
        for _ in range(2):  # the agent of the report died, and so did the next one
            self.assertEqual(self.pending()["idle"], [{"ticket": A, "item": 1, "tasks": [body(A)]}])
            self.ok("claim")
            self.die()
        self.ok("ack-idle", body(A), *self.ask_about())
        self.assertEqual(self.pending()["idle"], [])

    def edit_ledger(self, change):
        ledger = self.ledger()
        change(ledger)
        self.save("state", ledger)

    def release(self):
        self.ok("release", self.read("processing")["generated_at"])


class TellsTheWorker(Agent):
    """Issue 1 comes while the worker of A's bundle runs."""

    def setUp(self):
        super().setUp()
        self.add_issues(1)
        self.triage("none")
        self.first = self.route(A)
        self.assertEqual((self.first["to"], self.first["dispatch"], self.first["tasks"]), ("worker", WORKER, [key(1)]))

    def test_a_handoff_comes_again_until_it_is_acked(self):
        self.die()
        self.assertIn(A, self.pending()["route"], "the worker was not told, and nobody will tell it")
        self.ok("claim")
        self.assertEqual(self.route(A), self.first)
        self.ok("ack-handoff", BUNDLE, WORKER, key(1))
        self.ok("ack-handoff", BUNDLE, WORKER, key(1))
        self.die()
        self.assertNotIn(A, self.pending()["route"])
        task = self.ledger()["tasks"][key(1)]
        self.assertEqual((task["state"], task["bundle"], task["attempts"]), ("bundled", BUNDLE, 1))

    def test_each_task_is_acked_on_its_own(self):
        self.die()
        self.add_issues(1, 2)
        self.claim()
        self.ok("label", key(2), "bug")
        self.ok("target", key(2), "none", "--source", "inferred", "--evidence", "a test")
        self.assertEqual(self.route(A)["tasks"], [key(1), key(2)])
        self.ok("ack-handoff", BUNDLE, WORKER, key(1))
        self.assertEqual(self.route(A)["tasks"], [key(2)])

    def test_a_task_the_worker_never_got_goes_to_the_next_one(self):
        self.die()
        self.report(BUNDLE, pr=PR, handled=[body(A)])
        self.set_pr(PR)
        self.claim()
        self.assertEqual(self.route(A)["to"], "reopen")
        self.assertEqual(self.ledger()["tasks"][key(1)]["attempts"], 1, "the first worker is no try")

    def test_a_task_the_worker_got_from_an_agent_that_died_counts_in_its_report(self):
        self.die()
        self.edit_rows(**{A: {"status": "Done"}})
        self.pending()
        out = self.report(BUNDLE, pr=PR, handled=[body(A), key(1)])
        self.assertEqual(out["tasks"], {body(A): "in_pr", key(1): "in_pr"})

    def test_a_worker_that_ended_meanwhile_has_no_task(self):
        self.report(BUNDLE, pr=PR, handled=[body(A)])
        self.assertIn("route again", self.refused("ack-handoff", BUNDLE, WORKER, key(1)))
        self.assertEqual(self.route(A)["to"], "reopen")

    def test_only_the_worker_and_the_tasks_that_route_named_are_acked(self):
        before = self.ledger()
        for args in ((BUNDLE, "another", key(1)), (f"{D}-b1", WORKER, key(1)), ("nope", WORKER, key(1)),
                     (BUNDLE, WORKER, body(D)), (BUNDLE, WORKER, "nope")):
            with self.subTest(args=args):
                self.refused("ack-handoff", *args)
        self.assertEqual(self.ledger(), before)

    def test_the_owners_answer_holds_until_the_worker_is_told(self):
        self.write_config(dict(base_config(), max_parallel_workers="1", merge={"draft": "ask"}))
        self.assertEqual(self.route(A)["to"], "ask")
        self.ok("ack-ask", A, key(1))
        self.ok("answer", A, "merge")
        for _ in range(2):
            self.assertEqual(self.route(A)["to"], "worker")
            self.die()
            self.claim()
        self.ok("ack-handoff", BUNDLE, WORKER, key(1))
        self.assertEqual(self.ledger()["questions"], {})


class ReportsWhatADeadAgentHandedOver(Race):
    """PR 100 caused issue 1 of A and issue 2 of D. The worker of issue 1 was handed issue 2 by an agent that died before
    ack-handoff, and settled both."""

    GOAL_BUNDLE = "pr#100-b1"

    def setUp(self):
        super().setUp()
        self.set_pr(pr(100), state="MERGED", draft=False)
        self.write_fixture(dict(base_fixture(), rows=[row(A, text=issue(1)), row(D)]))
        self.assertEqual(self.precheck().returncode, 0)
        self.agent_run(labels={body(A): "feature", body(D): "feature"}, targets={key(1): 100})
        self.assertEqual(self.start()["bundle"], self.GOAL_BUNDLE)
        self.edit_rows(**{D: {"body": issue(2), "edited": "2026-12-02T00:00:00.000Z"}})
        self.assertEqual(self.precheck().returncode, 0)
        self.ok("claim")
        self.ok("label", key(2), "bug")
        self.ok("target", key(2), "100", "--source", "inferred", "--evidence", "a test")
        [r] = self.ok("route")["routes"]
        self.assertEqual((r["to"], r["bundle"], r["tasks"]), ("worker", self.GOAL_BUNDLE, [key(2)]))
        self.age("processing")

    def take_handed(self, run=1, **report):
        path = os.path.join(self.home, "handed.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(report, f)
        return self.run_script("state.py", "take-handed", self.GOAL_BUNDLE, "--run", str(run), "--report", path)

    def append_to(self, page):
        payload = {"id": page, "bundle": self.GOAL_BUNDLE, "run": 1, "heading": "Bot: fixed", "text": PR}
        return self.run_script("notion_codex_adapter.py", "append", stdin=json.dumps(payload))

    def test_the_ticket_of_the_handed_issue_gets_its_section_once_and_done_passes(self):
        report = {"pr": PR, "handled": [key(1), key(2)]}
        for _ in range(2):  # the agent of the report may die too, and the next one does the same again
            r = self.take_handed(**report)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(json.loads(r.stdout), {"bundle": self.GOAL_BUNDLE, "tickets": [A, D],
                                                    "tasks": [key(1), key(2)]})
        for page in (A, D):
            r = self.append_to(page)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(self.append_to(page).returncode, 3)
        out = self.report(self.GOAL_BUNDLE, **report)
        self.assertEqual(out["tasks"], {key(1): "in_pr", key(2): "in_pr"})
        self.assertEqual([c["arguments"]["page_id"] for c in self.appends()], [A, D])
        self.assertEqual(self.ledger()["tasks"][key(2)]["attempts"], 1)

    def test_a_task_the_report_does_not_name_stays_out_of_the_bundle(self):
        r = self.take_handed(pr=PR, handled=[key(1)])
        self.assertEqual((r.returncode, json.loads(r.stdout or "{}").get("tickets")), (0, [A]), r.stderr)
        self.assertEqual(self.tasks(D)[key(2)], "open")
        self.assertEqual(self.append_to(D).returncode, 3)

    def test_only_the_run_at_work_takes_them(self):
        report = {"pr": PR, "handled": [key(1), key(2)]}
        before = self.ledger()
        r = self.take_handed(run=2, **report)
        self.assertEqual((r.returncode, self.ledger()), (1, before))
        self.assertIn("is at run 1, not run 2", r.stderr)
        self.report(self.GOAL_BUNDLE, pr=PR, handled=[key(1)])
        before = self.ledger()
        r = self.take_handed(**report)
        self.assertEqual((r.returncode, self.ledger()), (1, before))
        self.assertIn("is pr_open, not running", r.stderr)
        self.assertEqual(self.append_to(D).returncode, 3)


class TellsOfEvents(Agent):
    """A's PR closed, and D is no longer assigned to the owner."""

    def setUp(self):
        super().setUp()
        self.report(BUNDLE, pr=PR, handled=[body(A)])
        self.set_pr(PR, state="CLOSED", draft=False)
        self.edit_rows(**{D: {"assignees": []}})

    def news(self):
        batch = self.pending()
        return [e["id"] for e in batch["changed"] + batch["events"]]

    def test_only_what_a_dead_agent_did_not_tell_comes_again(self):
        closed = f"pr_closed:{BUNDLE}"
        for told, left in ((None, [D, closed]), (closed, [D]), (D, [])):
            if told:
                self.ok("ack-event", self.ok("claim")["generated_at"], told)
                self.die()
            self.assertEqual(self.news(), left)

    def test_an_event_that_is_not_claimed_is_refused(self):
        self.refused("ack-event", self.claim()["generated_at"], "nope")

    def test_an_agent_that_only_took_long_does_not_acknowledge_a_change_it_never_saw(self):
        first = dict(self.claim(), generated_at="2026-01-01T00:00:00+00:00")
        self.save("processing", first, minutes_old=90)
        self.edit_rows(**{D: {"status": "In review"}})
        self.assertEqual(self.claim()["changed"][-1]["reason"], "status changed")
        self.refused("ack-event", first["generated_at"], D)
        self.die()
        self.assertEqual([c["reason"] for c in self.pending()["changed"]], ["assignee removed", "status changed"])


class WrongRun(Agent):
    """The worker's spec names another run than `next` printed, and the agent recorded the worker with the right one."""

    def test_the_slot_is_free_after_a_done_with_the_bundles_run(self):
        self.assertIn("change nothing", self.refused("started", BUNDLE, "--run", "2", "--dispatch", WORKER))
        r = self.done(BUNDLE, run=2, pr=None, left=[body(A)])
        self.assertEqual((r.returncode, self.ledger()["bundles"][BUNDLE]["state"]), (1, "running"))
        self.report(BUNDLE, pr=None, left=[body(A)])
        task = self.ledger()["tasks"][body(A)]
        self.assertEqual((task["state"], task["attempts"]), ("open", 0), "no try")
        self.assertEqual(self.start()["bundle"], f"{D}-b1")


if __name__ == "__main__":
    unittest.main()
