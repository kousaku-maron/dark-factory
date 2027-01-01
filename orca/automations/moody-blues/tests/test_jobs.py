"""What jobs.py tells dark-factory, and that the agent and the precheck go on from what it leaves.

Runs the real scripts against tests/fake_gh.py and tests/fake_orca.py, as test_stack_order.py does.
"""
import json
import os
import sys
import unittest

import test_stack_order
from test_moody_blues import OTHER_REPO, REPO, make_finding, pr_node
from test_stack_order import CI_FAILED, CI_RUNS, SETTLED, TurnCase, ago, key, sha, stack
from verification_artifacts import finding_fingerprint

sys.path.insert(0, os.path.join(test_stack_order.HERE, "..", "..", "..", "lib", "tests"))
import fake_items  # noqa: E402


def verify(number):
    return f"moody-blues.verify/{REPO}/pr-{number}"


def tell(what):
    return f"moody-blues.tell/{what}"


class JobCase(TurnCase):
    def jobs_py(self, *args, code=0):
        r = self.run_script("jobs.py", *args)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r

    def scan(self, *nodes, flags=()):
        if nodes:
            self.gh["prs"] = list(nodes)
        with open(self.fixture, "w", encoding="utf-8") as f:
            json.dump({"viewer": "alice", "repos": [REPO, OTHER_REPO], **self.gh}, f)
        r = self.jobs_py("scan", *flags)
        self.answer = json.loads(r.stdout)
        return {j["id"]: j for j in self.answer["jobs"]}

    def states(self, *nodes, **more):
        return {name: job["state"] for name, job in self.scan(*nodes, **more).items()}

    def take(self, *ids, code=0):
        return self.jobs_py("take", *ids, code=code).stderr

    def agent_run(self):
        return [self.numbered(record["key"]) for record in self.start_all()]

    def saved(self):
        """Everything under state/, with the time of its last change."""
        found = {}
        for folder, _, names in os.walk(os.path.join(self.home, "state")):
            for name in names:
                path = os.path.join(folder, name)
                with open(path, "rb") as f:
                    found[path] = (f.read(), os.stat(path).st_mtime_ns)
        return found

    def pending(self):
        return os.path.exists(os.path.join(self.home, "state", "moody-blues", "pending.json"))


class Scan(JobCase):
    def test_the_shape_of_a_job(self):
        job = self.scan(*stack(1, 2))[verify(2)]
        self.assertIsInstance(job.pop("since_seconds"), int)
        self.assertEqual(job, {
            "id": verify(2), "action": "verify", "subject": {"repository": REPO, "pr": 2, "sha": sha(2)}, "state": "blocked",
            "reason": f"stacked: waits for {key(1)} below it: it is verified first", "priority": 2, "needs_worker": True,
            "pr_access": "reads", "below": [1], "waits_for_owner": False})
        self.assertEqual(self.answer["max_workers"], 4)

    def test_a_look_says_the_same_and_saves_nothing(self):
        before = self.saved()
        looked = self.states(*stack(1, 2), pr_node(3, sha=sha(3), **CI_RUNS), flags=("--look",))
        self.assertEqual(self.saved(), before)
        self.assertEqual(looked, {verify(1): "ready", verify(2): "blocked", verify(3): "blocked"})
        self.assertEqual(self.states(), looked)

    def test_only_what_can_still_be_verified_is_a_job(self):
        self.tick(pr_node(1, sha=sha(1)))
        self.verify(1)
        jobs = self.scan(pr_node(1, sha=sha(1)), pr_node(2, sha=sha(2), **CI_RUNS), pr_node(3, sha=sha(3), **CI_FAILED))
        self.assertEqual({k: (j["state"], j["reason"]) for k, j in jobs.items()},
                         {verify(2): ("blocked", "its checks still run")})

    def test_the_first_scan_records_the_baseline(self):
        os.remove(os.path.join(self.home, "state", "moody-blues", "seen.json"))
        self.assertEqual(self.scan(pr_node(1, sha=sha(1))), {})
        self.assertEqual(self.states(pr_node(1, sha=sha(1)), pr_node(2, sha=sha(2))), {verify(2): "ready"})

    def test_it_waits_for_no_other_automation(self):
        self.crazy({1: "a worker runs on it"})
        nodes = [pr_node(1, sha=sha(1)), pr_node(2, sha=sha(2), base="feature/1")]
        self.tick(*nodes)
        self.verify(1)
        self.assertEqual(self.tick(), [], "the precheck waits for crazy-diamond")
        self.assertEqual(self.states(), {verify(2): "ready"})
        self.write_outlook(None)
        self.assertEqual(self.states(), {verify(2): "ready"})

    def test_the_result_of_a_lost_worker_is_verified_again(self):
        self.tick(pr_node(1, sha=sha(1)))
        [record] = self.workers().values()
        self.orca(**{record["dispatch"]: SETTLED})
        self.edit_state("workers.json", lambda w: w[key(1)].update(
            started_at=ago(hours=1), asked_at=ago(minutes=6), ended_at=ago(minutes=20)))
        self.assertEqual(self.states(), {verify(1): "ready"})


class CarriedOver(JobCase):
    """The PRs of CarryOver, without its tests."""
    BASE = test_stack_order.CarryOver.BASE
    move, first_head = test_stack_order.CarryOver.move, test_stack_order.CarryOver.first_head

    def setUp(self):
        super().setUp()
        self.config("report_to: github")

    def test_a_pr_that_needs_no_worker_is_no_job(self):
        self.first_head(1)
        self.assertEqual(self.scan(self.move(), flags=("--look",)), {})
        self.assertIsNone(self.artifact(1, 2))
        self.assertEqual(self.scan(), {})
        self.assertIsNotNone(self.artifact(1, 2))

    def test_what_the_owner_decided_counts_when_crazy_diamond_says_it(self):
        self.crazy({1: None})
        self.first_head(1, findings=[make_finding()])
        node = self.move()
        self.write_outlook(None)
        self.assertEqual(self.states(node, flags=("--look",)), {verify(1): "ready"}, "nobody can say it")
        self.crazy({1: "a worker runs on it"}, decided={key(1): {finding_fingerprint(make_finding()): "blocking"}})
        self.assertEqual(self.scan(), {})
        self.assertIsNotNone(self.artifact(1, 2))


class Take(JobCase):
    def test_only_the_chosen_pr_starts(self):
        self.scan(pr_node(1, sha=sha(1)), pr_node(2, sha=sha(2)))
        self.take(verify(2))
        before = self.saved()
        self.assertEqual(self.states(), {verify(1): "blocked", verify(2): "running"})
        self.assertIn("at work", self.take(verify(1), code=3))
        self.assertEqual(self.saved(), before)
        self.assertEqual(self.agent_run(), [2])
        self.assertEqual(self.states(), {verify(1): "ready", verify(2): "running"})
        self.verify(2)
        self.assertEqual(self.states(), {verify(1): "ready"})

    def test_the_agent_gets_the_pending_json_of_a_precheck(self):
        self.precheck(pr_node(1, sha=sha(1)))
        by_precheck = self.state_json("pending.json")
        os.remove(os.path.join(self.home, "state", "moody-blues", "pending.json"))
        self.scan()
        self.take(verify(1))
        self.assertEqual({**self.state_json("pending.json"), "generated_at": None}, {**by_precheck, "generated_at": None})

    def test_a_job_that_cannot_start_any_more_writes_nothing(self):
        self.config("max_parallel_workers: 1")
        self.scan(*stack(1, 2), pr_node(3, sha=sha(3)))
        before = self.saved()
        self.assertIn("blocked: stacked", self.take(verify(1), verify(2), code=3))
        self.assertIn("no job any more", self.take(verify(1), verify(9), code=3))
        self.assertIn("0 of 1 workers run", self.take(verify(1), verify(3), code=3))
        self.assertEqual(self.saved(), before)

    def test_the_precheck_goes_on_with_what_nobody_took(self):
        self.scan(pr_node(1, sha=sha(1)), pr_node(2, sha=sha(2)))
        self.take(verify(1))
        self.agent_run()
        self.scan()
        self.assertEqual(self.tick(), [2])
        self.assertEqual(self.running(), [1, 2])


class Stops(JobCase):
    def test_a_stop_is_told_by_an_agent_without_a_pending_json(self):
        self.gh["fail"] = {"exit": 1, "stderr": "HTTP 502"}
        self.assertEqual(self.states(flags=("--look",)), {tell("stop"): "ready"})
        self.assertEqual(self.states(), {tell("stop"): "ready"})
        self.take(tell("stop"))
        self.assertFalse(self.pending())
        self.assertEqual(self.states(), {tell("stop"): "running"})
        self.assertEqual(self.run_script("state.py", "ack-stop", self.state_json("stop.json")["since"], "7").returncode, 0)
        self.assertEqual(self.states(), {tell("stop"): "asking"})
        self.assertIn("HTTP 502", self.take(tell("stop"), code=3))
        self.assert_comes_back_each_day("stop", "HTTP 502")

    def test_a_worker_still_runs_while_moody_blues_cannot_look(self):
        self.tick(pr_node(1, sha=sha(1)))
        self.gh["fail"] = {"exit": 1, "stderr": "HTTP 502"}
        self.assertEqual(self.states(), {tell("stop"): "ready", verify(1): "running"})

    def test_a_config_nobody_can_read_has_no_repository(self):
        self.write_config("bogus: 1\n")
        [job] = self.scan().values()
        self.assertEqual((job["id"], job["subject"], self.answer["max_workers"]), (tell("stop"), {}, 0))

    def test_missing_skills_are_told_once_and_nothing_is_verified(self):
        self.config("checks:\n  pstack_interrogate: true")
        with open(os.path.join(self.home, "bot.json"), "w", encoding="utf-8") as f:
            json.dump({"agent": "claude"}, f)
        os.environ["MOODY_BLUES_SKILLS_HOME"] = self.skills_home.name
        self.addCleanup(os.environ.pop, "MOODY_BLUES_SKILLS_HOME")
        for flags in (("--look",), ()):
            self.assertEqual(self.states(pr_node(1, sha=sha(1)), flags=flags), {tell("missing-skills"): "ready"})
        self.take(tell("missing-skills"))
        r = self.run_script("state.py", "next")
        self.assertEqual(json.loads(r.stdout)["missing_skills"]["skills"], ["interrogate"])
        self.assertEqual(self.run_script("state.py", "ack-missing-skills", "7").returncode, 0)
        self.assertEqual(self.states(), {tell("missing-skills"): "asking"})
        self.assert_comes_back_each_day("missing-skills", "interrogate")
        fake_items.a_day_passes(os.path.join(self.home, "state", "moody-blues"))
        self.config()
        self.assertEqual(self.states(), {verify(1): "ready"})
        self.assertEqual(self.run_script("state.py", "reminder-due").returncode, 1)

    def assert_comes_back_each_day(self, what, says):
        """The owner was told of it on item 7, and it is still so."""
        items = fake_items.Items(self.orca_file)
        items.asks(7, "直りましたか？")
        for day in (1, 2):
            self.assertEqual(self.run_script("automation-precheck.sh").returncode, 1)
            fake_items.a_day_passes(os.path.join(self.home, "state", "moody-blues"))
            self.assertEqual(self.run_script("automation-precheck.sh").returncode, 0)
            self.assertEqual(self.states(), {tell(what): "ready"})
            self.take(tell(what))
            self.assertFalse(self.pending())
            self.assertEqual(self.states(), {tell(what): "running"})
            self.assertEqual(self.run_script("state.py", "remind").returncode, 0)
            self.assertEqual(self.states(), {tell(what): "asking"})
            self.assertEqual(len(items.reminders(7)), day)
            self.assertIn(says, items.reminders(7)[-1])


if __name__ == "__main__":
    unittest.main()
