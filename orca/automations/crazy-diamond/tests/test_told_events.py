"""What becomes of an event when the agent dies before it told the owner or the running worker about it, and after.

Runs the real scripts against tests/fake_gh.py and tests/fake_orca.py, as test_crazy_diamond.py does. An agent is dead
once it did not touch processing.json for an hour.
"""
import json
import os
import unittest

from test_crazy_diamond import REPO, check, comment, minutes_ago, pr_node
from test_replies import KEY, ReplyHome, asks
from test_stack_order import CONFLICT, SETTLED, StackCase, key

REMARK = {"comments": [comment("c1", "Please rename it")]}


class Agent:
    """Mixed into a BotHome: the steps of an agent, each of which may be its last."""

    def claim(self, kind):
        """Claims what the precheck finds, and returns its one event of this kind."""
        r = self.precheck()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.run_script("state.py", "claim")
        self.assertEqual(r.returncode, 0, r.stderr)
        [event] = [e for e in json.loads(r.stdout)["events"] if e["kind"] == kind]
        return event

    def route(self, event):
        r = self.run_script("state.py", "route", event["key"])
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def ack(self, event, code=0):
        r = self.run_script("state.py", "ack-event", event["key"], *self.ask_about(event))
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r

    def die(self):
        path = os.path.join(self.state, "processing.json")
        os.utime(path, (os.path.getmtime(path) - 3700,) * 2)

    def comes(self, event):
        """Whether the next precheck has this event for an agent."""
        self.precheck()
        return event["key"] in [e["key"] for e in (self.state_file("pending.json") or {"events": []})["events"]]

    def assert_told_until_acked(self, kind, to):
        """An agent that dies before it told of the event leaves it to the next one, which gets the same answer. Once the
        event is acked, it is over, also when that agent dies too."""
        event = self.claim(kind)
        first = self.route(event)
        self.assertEqual(first["to"], to)
        self.die()
        again = self.claim(kind)
        self.assertEqual(self.route(again), first)
        self.ack(again)
        self.die()
        self.assertFalse(self.comes(event), "the event came again after it was told")
        return first


class TellsTheOwner(Agent, StackCase):
    def setUp(self):
        super().setUp()
        self.baseline(pr_node(1), pr_node(2))

    def test_a_change_whose_action_is_notify(self):
        for kind, change in {"conflict": CONFLICT, "ci_failed": {"checks": [check("lint")]}, "comment": REMARK,
                             "verifier": {}}.items():
            with self.subTest(kind):
                self.setUp()
                more = {"verifier_artifacts_dir": "state/verifications"} if kind == "verifier" else {}
                self.config(actions={kind: "notify"}, **more)
                if more:
                    self.verifier_finds_a_defect()
                self.set_prs(pr_node(1, **change), pr_node(2))
                self.assert_told_until_acked(kind, "owner")

    def test_a_round_limit(self):
        self.config(round_limits={"total": 1})
        self.assert_quiet()  # it writes rounds.json, which the baseline does not
        self.edit_state("rounds.json", lambda r: r["prs"][key(1)]["rounds"].update(total=1))
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2))
        self.assert_told_until_acked("limit_reached", "owner")

    def test_a_pr_whose_workers_were_lost(self):
        self.tick(pr_node(1, **CONFLICT), pr_node(2))
        self.orca(workers={self.workers()[key(1)]["dispatch"]: SETTLED})
        self.edit_state("workers.json", lambda w: w[key(1)].update(
            started_at=minutes_ago(30), ended_at=minutes_ago(11), asked_at=minutes_ago(6),
            lost=[{"dispatch": d, "at": minutes_ago(9), "why": "x"} for d in "ab"]))
        self.assert_told_until_acked("worker_lost", "owner")

    def hold_runs_out(self):
        self.assertEqual(self.run_script("state.py", "hold", REPO, "1", "--for", "1h").returncode, 0)
        self.edit_state("holds.json", lambda h: h["holds"][f"{REPO} 1"].update(until=minutes_ago(1)))

    def test_a_hold_that_ran_out(self):
        self.hold_runs_out()
        self.assert_told_until_acked("hold_expired", "owner")
        self.assertEqual(self.state_file("holds.json")["holds"], {})

    def test_a_hold_renewed_while_the_owner_is_told_stays(self):
        self.hold_runs_out()
        event = self.claim("hold_expired")
        self.assertEqual(self.route(event)["to"], "owner")
        self.assertEqual(self.run_script("state.py", "hold", REPO, "1", "--for", "1h").returncode, 0)
        self.ack(event)
        self.assertEqual(list(self.state_file("holds.json")["holds"]), [f"{REPO} 1"])


class TellsTheOwnerOfReplies(Agent, ReplyHome):
    def test_replies_that_were_left(self):
        self.write(("C1", [asks()]))
        self.on_github(pr={"state": "MERGED"})
        self.set_prs(pr_node(2), states={KEY: "MERGED"})
        self.assert_told_until_acked("replies_left", "owner")


class TellsTheRunningWorker(Agent, StackCase):
    """A worker runs on PR 1 when a comment comes in."""

    def setUp(self):
        super().setUp()
        self.baseline(pr_node(1), pr_node(2))
        self.assertEqual(self.tick(pr_node(1, **CONFLICT), pr_node(2))[0], [key(1)])
        self.set_prs(pr_node(1, **CONFLICT, **REMARK), pr_node(2))

    def test_a_handoff(self):
        dispatch = self.workers()[key(1)]["dispatch"]
        self.assertEqual(self.assert_told_until_acked("comment", "worker")["dispatch"], dispatch)
        self.assertEqual([e["kind"] for e in self.workers()[key(1)]["events"]], ["conflict", "comment"])

    def test_the_worker_ends_before_the_next_agent_can_tell_it(self):
        event = self.claim("comment")
        self.assertEqual(self.route(event)["to"], "worker")
        self.die()
        self.done(1)
        self.assertEqual(self.outlook()["prs"][key(1)]["work"], "it has a change no agent has taken up yet")
        again = self.claim("comment")
        self.assertEqual(self.route(again), {"to": "queue", "key": key(1)})
        [record] = self.start_all()
        self.assertEqual([e["kind"] for e in record["events"]], ["comment"])

    def test_the_worker_ends_while_the_agent_tells_it(self):
        event = self.claim("comment")
        self.assertEqual(self.route(event)["to"], "worker")
        self.done(1)
        self.assertIn("route it again", self.ack(event, code=1).stderr)
        self.assertEqual(self.route(event)["to"], "queue")

    def test_the_worker_turns_out_to_have_ended_without_a_report(self):
        event = self.claim("comment")
        self.assertEqual(self.route(event)["to"], "worker")
        r = self.run_script("state.py", "done", key(1), "--run", self.workers()[key(1)]["run"])
        self.assertTrue(json.loads(r.stdout)["lost"])
        self.ack(event)
        self.finish()
        self.age(1, "ended_at", 1)
        self.assertEqual(self.precheck().returncode, 0)
        [record] = self.start_all()
        self.assertEqual([e["kind"] for e in record["events"]], ["conflict", "comment"])

    def test_a_worker_lost_before_it_was_told_leaves_the_change_to_the_next_one_once(self):
        event = self.claim("comment")
        self.route(event)
        self.die()
        self.edit_state("workers.json", lambda w: w[key(1)].update(dispatch=None, started_at=minutes_ago(16)))
        self.assertEqual(self.route(self.claim("comment"))["to"], "queue")
        self.assertEqual([e["kind"] for e in self.workers()[key(1)]["events"]], ["conflict", "comment"])


class WhileAWorkerStarts(Agent, StackCase):
    """An agent that a worker's report woke got PR 1 from `state.py next` and starts its worker, which has no dispatch yet,
    when another agent routes a comment on that PR."""

    def setUp(self):
        super().setUp()
        self.baseline(pr_node(1), pr_node(2))
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2))
        self.first = self.claim("conflict")
        self.assertEqual(self.route(self.first)["to"], "queue")
        self.finish()
        r = self.run_script("state.py", "next")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.record = json.loads(r.stdout)
        self.set_prs(pr_node(1, **CONFLICT, **REMARK), pr_node(2))
        self.event = self.claim("comment")

    def assert_the_comment_is_not_lost(self):
        """The first worker ends, and it was never told of the comment. The comment starts the next one."""
        self.started(key(1), self.record["run"], "ctx_first")
        self.done(1)
        self.die()
        self.assertEqual(self.route(self.claim("comment"))["to"], "queue")
        [record] = self.start_all()
        self.assertEqual([e["kind"] for e in record["events"]], ["comment"])

    def test_an_agent_that_acks_without_telling_loses_nothing(self):
        self.route(self.event)
        self.assertIn("route it again", self.ack(self.event, code=1).stderr)
        self.assert_the_comment_is_not_lost()

    def test_an_agent_that_finishes_without_telling_loses_nothing(self):
        self.route(self.event)
        r = self.run_script("state.py", "finish", self.state_file("processing.json")["generated_at"])
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn(self.event["key"], r.stderr)
        self.assert_the_comment_is_not_lost()

    def test_it_waits_and_goes_to_the_worker_once_that_has_a_dispatch(self):
        self.assertEqual(self.route(self.event), {"to": "wait", "key": key(1)})
        self.assertEqual(self.route(self.event)["to"], "wait")
        self.started(key(1), self.record["run"], "ctx_first")
        answer = self.route(self.event)
        self.assertEqual((answer["to"], answer["dispatch"]), ("worker", "ctx_first"))
        self.ack(self.event)
        self.finish()
        self.assertEqual([e["kind"] for e in self.workers()[key(1)]["events"]], ["conflict", "comment"])

    def test_it_goes_to_the_queue_when_the_start_is_given_up(self):
        self.assertEqual(self.route(self.event)["to"], "wait")
        self.die()
        self.edit_state("workers.json", lambda w: w[key(1)].update(started_at=minutes_ago(16)))
        self.assertEqual(self.route(self.claim("comment"))["to"], "queue")
        [record] = self.start_all()
        self.assertEqual([e["kind"] for e in record["events"]], ["conflict", "comment"])

    def test_what_next_gave_to_the_starting_worker_does_not_wait(self):
        """An agent died after `route` queued the event and before it marked it, so the event comes again."""
        self.edit_state("processing.json", lambda p: p["events"].append(self.first))
        self.assertEqual(self.route(self.first), {"to": "queue", "key": key(1)})
        self.assertEqual([e["kind"] for e in self.workers()[key(1)]["events"]], ["conflict"])


class TheSameEventTwice(Agent, StackCase):
    """A claim can hold one twice, when an agent claimed pending.json while a precheck read GitHub and then died."""

    def setUp(self):
        super().setUp()
        self.baseline(pr_node(1), pr_node(2))
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2))

    def twice(self, kind):
        event = self.claim(kind)
        self.edit_state("processing.json", lambda p: p["events"].append(dict(event)))
        return event

    def test_one_route_ends_both(self):
        self.assertEqual(self.route(self.twice("conflict"))["to"], "queue")
        self.finish()

    def test_one_ack_ends_both(self):
        self.config(actions={"conflict": "notify"})
        event = self.twice("conflict")
        self.assertEqual(self.route(event)["to"], "owner")
        self.ack(event)
        self.finish()


class Refuses(Agent, StackCase):
    def test_an_event_that_is_not_claimed(self):
        self.assertIn("is not an event in processing.json", self.ack({"key": "nope"}, code=1).stderr)

    def test_a_change_for_a_worker_that_was_never_routed(self):
        self.baseline(pr_node(1), pr_node(2))
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2))
        event = self.claim("conflict")
        self.ack(event, code=1)
        self.die()
        self.assertTrue(self.comes(event))


if __name__ == "__main__":
    unittest.main()
