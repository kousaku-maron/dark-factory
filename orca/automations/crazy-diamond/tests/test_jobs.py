"""What jobs.py tells dark-factory, and that the agent and the precheck go on from what it leaves.

Runs the real scripts against tests/fake_gh.py and tests/fake_orca.py, as test_crazy_diamond.py does.
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

from die_before import KILLED
from test_crazy_diamond import HERE, OTHER_REPO, REPO, base_config, check, comment, minutes_ago, pr_node, running
from test_commit_statuses import HEAD, NEXT_HEAD, ONE_COMMENT, WAITS, StatusCase
from test_merged_suggestions import MergedHome
from test_stack_order import CONFLICT, StackCase, key, stack
from test_suggestion_issues import IDEAS
from test_verifier_questions import SHA1, question

import jobs
import pr_search

DATABASE = "00000000-0000-4000-8000-000000000001"


def fix(number):
    return f"crazy-diamond.fix/{REPO}/pr-{number}"


def tell(what):
    return f"crazy-diamond.tell/{REPO}/{what}"


STOP, COLUMNS = "crazy-diamond.tell/stop", "crazy-diamond.tell/columns"


class JobCase(StackCase):
    def scan(self, *flags):
        r = self.run_script("jobs.py", "scan", *flags)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.answer = json.loads(r.stdout)
        return {j["id"]: j for j in self.answer["jobs"]}

    def states(self, *flags):
        return {name: job["state"] for name, job in self.scan(*flags).items()}

    def take(self, *ids, code=0):
        r = self.run_script("jobs.py", "take", *ids)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r.stderr

    def agent_run(self):
        """The agent does what SKILL.md says from the claim to the finish. Returns the keys that started, and what the owner
        and running workers heard."""
        routes = self.route_all()
        return ([r["key"] for r in self.start_all()], [r["event"]["kind"] for r in routes if r["to"] == "owner"],
                [r["event"]["kind"] for r in routes if r["to"] == "worker"])

    def saved(self):
        """Everything in the state folder, with the time of its last change."""
        found = {}
        for folder, _, names in os.walk(self.state):
            for name in names:
                path = os.path.join(folder, name)
                with open(path, "rb") as f:
                    found[path] = (f.read(), os.stat(path).st_mtime_ns)
        return found


class Scan(JobCase):
    def test_the_shape_of_a_job(self):
        self.set_prs(*stack(1, 2, pr2=CONFLICT))
        job = self.scan()[fix(2)]
        self.assertIsInstance(job.pop("since_seconds"), int)
        self.assertEqual(job, {
            "id": fix(2), "action": "fix", "subject": {"repository": REPO, "pr": 2, "sha": "sha1"}, "state": "ready",
            "reason": None, "priority": 1, "needs_worker": True, "pr_access": "changes", "below": [1],
            "waits_for_owner": False})
        self.assertEqual(self.answer["max_workers"], 4)

    def test_no_work_is_no_job(self):
        self.assertEqual(self.scan(), {})

    def test_the_first_scan_records_what_is_there(self):
        self.set_prs(pr_node(1, **CONFLICT))
        for name in os.listdir(self.state):
            os.remove(os.path.join(self.state, name))
        self.assertEqual((self.scan("--look"), os.listdir(self.state)), ({}, []))
        self.assertEqual((self.scan(), self.scan()), ({}, {}))

    def test_a_look_says_the_same_and_saves_nothing(self):
        self.set_prs(*stack(1, 2, pr1=CONFLICT, pr2={"comments": [comment("C1")]}))
        before = self.saved()
        looked = self.states("--look")
        self.assertEqual(self.saved(), before)
        self.assertEqual(self.states(), looked)
        self.assertEqual(looked, {fix(1): "ready", fix(2): "blocked"})

    def test_a_job_stays_until_somebody_takes_it_and_keeps_its_time(self):
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2))
        self.scan()
        self.edit_state("heads.json", lambda h: h["prs"][key(1)].update(work_since="2026-12-14T00:00:00+00:00"))
        for _ in range(2):
            self.assertEqual(self.scan()[fix(1)]["since_seconds"], 1797206400)
        self.set_prs(pr_node(1), pr_node(2))
        self.assertEqual(self.scan(), {}, "the conflict is gone")

    def test_a_stack_goes_from_the_bottom_up(self):
        self.set_prs(*stack(1, 2, 3, pr1=CONFLICT, pr2=CONFLICT, pr3=CONFLICT))
        jobs = self.scan()
        self.assertEqual([jobs[fix(n)]["state"] for n in (1, 2, 3)], ["ready", "blocked", "blocked"])
        self.assertIn("stacked: waits for", jobs[fix(3)]["reason"])
        self.assertEqual(jobs[fix(3)]["below"], [1, 2])
        self.assertFalse(jobs[fix(3)]["waits_for_owner"])

    def test_a_failure_waits_for_the_other_checks(self):
        self.set_prs(pr_node(1, checks=[check("lint"), running("test")]), pr_node(2, checks=[running("test")]))
        jobs = self.scan()
        self.assertEqual({k: j["state"] for k, j in jobs.items()}, {fix(1): "blocked"})
        self.assertIn("other checks", jobs[fix(1)]["reason"])
        self.set_prs(pr_node(1, checks=[check("lint"), check("test", "SUCCESS")]), pr_node(2))
        self.assertEqual(self.states(), {fix(1): "ready"})

    def test_a_held_pr_waits_for_a_person_and_its_expired_hold_is_told(self):
        self.assertEqual(self.run_script("state.py", "hold", REPO, "1", "--for", "2h").returncode, 0)
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2))
        job = self.scan()[fix(1)]
        self.assertEqual((job["state"], job["waits_for_owner"]), ("blocked", True))
        self.assertIn("held:", job["reason"])
        self.edit_state("holds.json", lambda h: h["holds"][f"{REPO} 1"].update(until=minutes_ago(1)))
        self.assertEqual(self.states(), {fix(1): "ready", tell("holds"): "ready"})
        self.take(tell("holds"))
        self.assertEqual(self.agent_run(), ([], ["hold_expired"], []))
        self.assertEqual(self.states(), {fix(1): "ready"})

    def hold(self, target):
        """Holds the target for 2 hours, and returns what jobs.py says of a PR under it."""
        r = self.run_script("state.py", "hold", REPO, target, "--for", "2h")
        self.assertEqual(r.returncode, 0, r.stderr)
        return f"held: {REPO} {target} until {json.loads(r.stdout)['until']}"

    def test_a_held_pr_without_a_change_is_blocked_until_its_hold_is_over(self):
        for target in ("1", "feature/1"):
            for end in ("release", "expire"):
                with self.subTest(target=target, end=end):
                    held = self.hold(target)
                    for flags in ((), ("--look",)):
                        jobs = self.scan(*flags)
                        self.assertEqual(list(jobs), [fix(1)])
                        self.assertEqual([jobs[fix(1)][k] for k in ("state", "waits_for_owner", "reason")],
                                         ["blocked", True, held])
                    self.assertIn(held, self.take(fix(1), code=3))
                    if end == "expire":
                        self.edit_state("holds.json", lambda h: h["holds"][f"{REPO} {target}"].update(until=minutes_ago(1)))
                        self.assertEqual(self.states(), {tell("holds"): "ready"})
                    self.assertEqual(self.run_script("state.py", "release", REPO, target).returncode, 0)
                    self.assertEqual(self.scan(), {})

    def test_the_job_of_a_held_pr_is_as_old_as_its_hold(self):
        self.hold("1")
        self.edit_state("holds.json", lambda h: h["holds"][f"{REPO} 1"].update(held_at="2026-12-14T00:00:00+00:00"))
        self.assertEqual(self.scan()[fix(1)]["since_seconds"], 1797206400)

    def test_a_held_pr_that_exclude_matches_is_blocked_too(self):
        self.config(exclude={"labels": ["wip"]})
        self.set_prs(pr_node(1, labels=["wip"]), pr_node(2, labels=["wip"]))
        self.hold("1")
        self.assertEqual(self.states(), {fix(1): "blocked"})

    def test_a_held_pr_without_a_change_holds_up_no_other_pr(self):
        self.write_config(dict(base_config(), max_parallel_workers="1"))
        self.set_prs(*stack(1, 2, 3, pr2=CONFLICT))
        self.hold("1")
        self.hold("3")
        self.assertEqual(self.states(), {fix(1): "blocked", fix(2): "ready", fix(3): "blocked"})
        self.take(fix(2))
        self.assertEqual(self.agent_run()[0], [key(2)])
        self.assertEqual(self.states(), {fix(1): "blocked", fix(2): "running", fix(3): "blocked"})

    def test_a_round_limit_is_told_once_and_waits_for_the_owner(self):
        self.config(round_limits={"total": "1"})
        self.write_json("state/crazy-diamond/rounds.json", {"prs": {key(1): {
            "rounds": {"total": 1, "conflict": 1}, "last_worker_head_sha": "sha1", "limit_notified": {}}}})
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2))
        for _ in range(2):
            job = self.scan()[tell("pr-1")]
            self.assertEqual((job["priority"], job["needs_worker"], job["pr_access"]), (0, False, "none"))
        self.take(tell("pr-1"))
        self.assertEqual(self.agent_run(), ([], ["limit_reached"], []))
        self.assertEqual(self.scan(), {})

    def test_an_open_question_is_asking(self):
        asked = {"schema_version": 1, "type": "asked", "recorded_at": "2026-12-21T11:00:00+00:00", "repo": REPO,
                 "pr_number": 1, "id": "Q1", "target_sha": "sha1", "artifact": "a.json", **question("It breaks")}
        asked["examples"][1]["findings"] = ["a" * 24]
        with open(os.path.join(self.state, "verifier-questions.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(asked) + "\n")
        job = self.scan()[fix(1)]
        self.assertEqual((job["state"], job["waits_for_owner"], job["reason"]),
                         ("asking", True, "1 question to the owner"))

    def test_a_repository_that_left_the_config_has_no_job(self):
        self.set_prs(pr_node(1, repo=OTHER_REPO, **CONFLICT))
        self.assertEqual([j["subject"]["repository"] for j in self.scan().values()], [OTHER_REPO])
        self.write_config(base_config())
        self.assertEqual(self.scan(), {})


class Asked(JobCase):
    """The agent asked the owner on the Orca item of a PR, in words that no script wrote."""

    def ask(self, number, sha="sha1", item=7, code=0):
        r = self.run_script("state.py", "asked", key(number), "--item", str(item), "--head-sha", sha)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r.stderr

    def owner_answers(self, item=7):
        r = self.run_script("state.py", "answered", str(item))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def leave_the_failure(self):
        """CI fails on PR 1, and its worker reports that the PR did not cause it."""
        self.set_prs(pr_node(1, checks=[check("lint")]), pr_node(2))
        self.scan()
        self.take(fix(1))
        self.assertEqual(self.agent_run()[0], [key(1)])
        self.done(1)

    def test_a_pr_waits_for_the_owner_until_they_answer(self):
        self.leave_the_failure()
        self.assertEqual(self.scan(), {}, "nobody was asked")
        self.ask(1)
        for flags in ((), ("--look",)):
            job = self.scan(*flags)[fix(1)]
            # dark-factory asks no second time after a job that needs no worker, and here it may have to.
            self.assertEqual((job["state"], job["waits_for_owner"], job["needs_worker"], job["reason"]),
                             ("asking", True, True, "1 question to the owner"))
        self.assertEqual(list(self.scan()), [fix(1)])
        self.assertIn("is asking", self.take(fix(1), code=3))
        self.owner_answers(8)
        self.assertEqual(self.states(), {fix(1): "asking"}, "the answer was on another item")
        self.owner_answers()
        self.assertEqual(self.scan(), {})
        self.owner_answers()

    def test_a_hold_does_not_hide_the_question(self):
        self.leave_the_failure()
        self.ask(1)
        self.assertEqual(self.run_script("state.py", "hold", REPO, "1", "--for", "2h").returncode, 0)
        self.assertEqual(self.states(), {fix(1): "asking"})
        self.owner_answers()
        self.assertEqual(self.states(), {fix(1): "blocked"})

    def test_a_new_commit_ends_it(self):
        self.leave_the_failure()
        self.ask(1)
        self.set_prs(pr_node(1, sha="sha2"), pr_node(2))
        self.assertEqual(self.scan(), {})
        self.ask(1, sha="sha2")
        self.assertEqual(self.states(), {fix(1): "asking"})

    def test_the_end_of_the_pr_ends_it(self):
        self.leave_the_failure()
        self.ask(1)
        self.set_prs(pr_node(2), states={key(1): "CLOSED"})
        self.assertEqual(self.scan(), {})
        self.ask(2, item=8)
        self.assertEqual(list(self.state_file("asked.json")["prs"]), [key(2)], "the closed one is forgotten")

    def test_work_on_the_pr_goes_first(self):
        self.leave_the_failure()
        self.ask(1)
        self.set_prs(pr_node(1, checks=[check("lint")], comments=[comment("C1")]), pr_node(2))
        self.assertEqual(self.states(), {fix(1): "ready"})
        self.take(fix(1))
        self.agent_run()
        self.assertEqual(self.states(), {fix(1): "running"})
        self.done(1)
        self.assertEqual(self.states(), {fix(1): "asking"}, "nobody answered meanwhile")

    def test_the_arguments(self):
        self.assertIn("all 40 digits", self.ask(1, sha="abc1234", code=2))
        for args in (("asked",), ("asked", "1", "--item", "7", "--head-sha", "sha1"), ("asked", key(1), "--item", "7"),
                     ("asked", key(1), "--item", "x", "--head-sha", "sha1"), ("answered",), ("answered", key(1))):
            self.assertEqual(self.run_script("state.py", *args).returncode, 2, args)
        self.assertIsNone(self.state_file("asked.json"))


class AfterTheMerge(JobCase, MergedHome):
    def setUp(self):
        super().setUp()
        self.on()

    def test_the_suggestions_left_are_one_job_that_touches_no_pr(self):
        self.merge(*IDEAS)
        name = f"crazy-diamond.triage/{REPO}/pr-1"
        for _ in range(2):
            job = self.scan()[name]
            self.assertEqual({k: job[k] for k in ("action", "subject", "state", "priority", "needs_worker", "pr_access")}, {
                "action": "triage", "subject": {"repository": REPO, "pr": 1, "sha": SHA1}, "state": "ready", "priority": 3,
                "needs_worker": True, "pr_access": "none"})
        self.take(name)
        self.assertEqual(self.agent_run()[0], [key(1)])
        self.assertEqual(self.states(), {name: "running"})


def scan_while(case, act, where):
    """The states that a scan answers in which act runs right after the function of pr_search with the name where."""
    real, out = getattr(pr_search, where), io.StringIO()

    def slow(*args):
        found = real(*args)
        act()
        return found
    with mock.patch.object(pr_search, where, slow), mock.patch.dict(os.environ, case.script_env()), \
            contextlib.redirect_stdout(out):
        case.assertEqual(jobs.main(["--home", case.home, "scan"]), 0)
    return {j["id"]: j["state"] for j in json.loads(out.getvalue())["jobs"]}


class CommitStatuses(JobCase, StatusCase):
    def test_a_scan_writes_them_and_a_look_does_not(self):
        self.set_prs(pr_node(1, sha=HEAD, **CONFLICT), pr_node(2, sha=SHA1))
        self.scan("--look")
        self.assertEqual(self.statuses(), {})
        self.scan()
        self.scan()
        by_scan = self.statuses()
        self.assertEqual(sorted(by_scan), [1, 2])
        self.precheck()
        self.assertEqual(self.statuses(), by_scan, "the precheck says the same")

    def test_a_pr_that_a_take_found_closed_after_the_save_stops_no_other(self):
        conflict, talked = pr_node(1, sha=HEAD, **CONFLICT), pr_node(2, sha=SHA1, comments=[comment("C2")])
        self.baseline(conflict, talked, pr_node(3, sha=NEXT_HEAD))
        self.set_prs(pr_node(1, sha=HEAD, comments=[comment("C1")], **CONFLICT), talked, pr_node(3, sha=NEXT_HEAD))

        def close_and_take():
            self.assertIn(key(3), self.state_file("seen.json")["prs"], "the scan has saved")
            self.set_prs(*self.nodes()[:2], states={key(3): "CLOSED"})
            self.take(fix(1))
            self.assertEqual(sorted(self.state_file("seen.json")["prs"]), [key(1), key(2)])
        self.assertEqual(scan_while(self, close_and_take, "complete_talk"), {fix(1): "ready"})
        saved = self.state_file("seen.json")["prs"]
        self.assertEqual({k: list(entry["open_comments"]) for k, entry in saved.items()}, {key(1): ["C1"], key(2): ["C2"]})
        self.assertEqual(self.statuses(), {1: WAITS, 2: ONE_COMMENT})


class Take(JobCase):
    def test_only_the_chosen_pr_starts(self):
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2, comments=[comment("C1")]))
        self.scan()
        self.take(fix(1))
        self.assertEqual([e["pr"]["number"] for e in self.state_file("pending.json")["events"]], [1])
        self.assertEqual(self.agent_run(), ([key(1)], [], []))
        self.assertEqual(self.states(), {fix(1): "running", fix(2): "ready"})
        self.take(fix(2))
        self.assertEqual(self.agent_run(), ([key(2)], [], []))

    def test_a_worker_that_ends_starts_no_pr_that_was_not_chosen(self):
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2, **CONFLICT))
        self.tick()  # the precheck started both before dark-factory came
        for number in (1, 2):
            self.done(number)
        self.set_prs(pr_node(1, comments=[comment("C1")]), pr_node(2, comments=[comment("C2")]))
        self.scan()
        self.take(fix(1), fix(2))
        self.edit_state("chosen.json", lambda c: c.update(prs=[key(1)]))
        self.assertEqual(self.agent_run()[0], [key(1)])
        self.done(1)
        r = self.run_script("state.py", "next")
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"{key(2)}: ready: waits until dark-factory chooses it", r.stderr)
        self.assertEqual(self.states(), {fix(2): "ready"})
        self.take(fix(2))
        self.assertEqual(self.agent_run()[0], [key(2)], "it was queued, so no event is left for it")

    def lose_the_worker(self, number):
        """It ended a minute ago without a report, so the next look queues its PR again."""
        r = self.run_script("state.py", "done", key(number), "--run", self.workers()[key(number)]["run"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.age(number, "ended_at", 1)

    def assert_waits_to_be_chosen_again(self, number):
        r = self.run_script("state.py", "next")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn(f"{key(number)}: ready: waits until dark-factory chooses it", r.stderr)
        self.assertEqual(self.states(), {fix(number): "ready"})
        self.take(fix(number))
        self.assertEqual(self.agent_run()[0], [key(number)])

    def test_a_chosen_pr_that_lost_its_worker_waits_to_be_chosen_again(self):
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2, **CONFLICT))
        self.scan()
        self.take(fix(1), fix(2))
        self.assertEqual(self.agent_run()[0], [key(1), key(2)])
        self.lose_the_worker(1)
        self.assertEqual(self.states(), {fix(1): "ready", fix(2): "running"})
        self.done(2)
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2))
        self.assert_waits_to_be_chosen_again(1)

    def test_a_chosen_pr_whose_worker_met_a_push_waits_to_be_chosen_again(self):
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2))
        self.scan()
        self.take(fix(1))
        self.agent_run()
        self.done(1, "sha1", "--moved")
        self.set_prs(pr_node(1, sha="sha2", **CONFLICT), pr_node(2))
        self.assertEqual(self.states(), {fix(1): "ready"})
        self.assert_waits_to_be_chosen_again(1)

    def test_a_next_that_died_never_leaves_a_worker_on_a_pr_that_may_still_start(self):
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2))
        self.scan()
        for n in range(1, 10):  # it dies before its n-th write, until the worker is saved
            self.take(fix(1))
            self.route_all()
            died = subprocess.run([sys.executable, os.path.join(HERE, "die_before.py"), str(n), "state.py", "--home",
                                   self.home, "next"], env=self.script_env(), capture_output=True, text=True, timeout=60)
            if self.state_of(1) == "running":
                break
            self.assertEqual((died.returncode, self.states()), (KILLED, {fix(1): "ready"}), died.stderr)
        self.lose_the_worker(1)
        self.assertEqual(self.states(), {fix(1): "ready"})
        self.assert_waits_to_be_chosen_again(1)

    def test_while_the_agent_is_at_work_its_jobs_run_and_the_others_wait(self):
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2, **CONFLICT))
        self.scan()
        self.take(fix(1))
        before = self.saved()
        self.assertEqual(self.states(), {fix(1): "running", fix(2): "blocked"})
        self.assertEqual(self.saved(), before)
        self.assertIn("at work", self.take(fix(2), code=3))
        self.assertEqual(self.saved(), before)
        self.run_script("state.py", "claim")
        self.assertEqual(self.states(), {fix(1): "running", fix(2): "blocked"})

    def test_news_for_a_running_worker(self):
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2))
        self.scan()
        self.take(fix(1))
        self.agent_run()
        self.set_prs(pr_node(1, comments=[comment("C1")], **CONFLICT), pr_node(2))
        job = self.scan()[f"{fix(1)}/more"]
        self.assertEqual((job["state"], job["needs_worker"], job["pr_access"]), ("ready", False, "none"))
        self.take(job["id"])
        self.assertEqual(self.agent_run(), ([], [], ["comment"]))
        self.assertEqual(self.states(), {fix(1): "running"})

    def test_a_job_that_cannot_start_any_more_writes_nothing(self):
        self.write_config(dict(base_config(), max_parallel_workers="1"))
        self.set_prs(*stack(1, 2, pr1=CONFLICT, pr2=CONFLICT), pr_node(3, **CONFLICT))
        self.scan()
        before = self.saved()
        self.assertIn("blocked: stacked", self.take(fix(1), fix(2), code=3))
        self.assertIn("no job any more", self.take(fix(1), fix(9), code=3))
        self.assertIn("0 of 1 workers run", self.take(fix(1), fix(3), code=3))
        self.assertEqual({k: v[0] for k, v in self.saved().items()}, {k: v[0] for k, v in before.items()})
        self.set_prs(*stack(1, 2, pr2=CONFLICT))
        self.assertIn("no job any more", self.take(fix(1), code=3))

    def test_the_events_of_an_agent_that_died_go_to_the_next_take(self):
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2, **CONFLICT))
        self.scan()
        self.take(fix(1))
        self.run_script("state.py", "claim")
        path = os.path.join(self.state, "processing.json")
        os.utime(path, (1, 1))
        self.assertEqual(self.states(), {fix(1): "ready", fix(2): "ready"})
        self.take(fix(2))
        self.assertEqual(self.agent_run()[0], [key(2)])
        self.assertEqual(self.states(), {fix(1): "ready", fix(2): "running"})

    def test_a_lost_worker_is_told_once(self):
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2))
        self.tick()
        lost = [{"dispatch": "d", "at": minutes_ago(3), "why": "x"}] * 3
        self.edit_state("workers.json", lambda w: w[key(1)].update(state="queued", lost=lost, queued_at=minutes_ago(3)))
        for _ in range(2):
            self.assertEqual(self.states(), {tell("pr-1"): "ready"})
        self.take(tell("pr-1"))
        self.assertEqual(self.agent_run(), ([], ["worker_lost"], []))
        self.assertEqual(self.scan(), {})


class ATakeWhileAScanReads(JobCase):
    """dark-factory's server runs scan, and `job next` runs take in another process."""

    def setUp(self):
        super().setUp()
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2))
        self.scan()

    def scan_while(self, act):
        """scan_while, once the scan has read GitHub and the files, and before it saves."""
        return scan_while(self, act, "confirm_missing")

    def test_work_that_was_handed_over_is_no_job_again(self):
        def take():
            self.take(fix(1))
            self.assertEqual(self.agent_run()[0], [key(1)])
        answer = self.scan_while(take)
        self.assertEqual(self.states(), {fix(1): "running"})
        self.done(1)
        self.assertEqual(self.scan(), {})
        self.assertNotIn("ready", answer.values())

    def test_the_worker_starts_on_the_head_that_the_take_read(self):
        def push_and_take():
            self.set_prs(pr_node(1, sha="sha2", **CONFLICT), pr_node(2))
            self.take(fix(1))
        answer = self.scan_while(push_and_take)
        self.route_all()
        self.assertEqual([r["head_sha"] for r in self.start_all()], ["sha2"])
        self.assertEqual(answer, {fix(1): "running"})

    def test_a_worker_that_met_a_push_is_not_started_on_the_old_head_again(self):
        self.take(fix(1))
        path = os.path.join(self.state, "pending.json")
        os.utime(path, (time.time() - 20 * 60,) * 2)

        def start_push_stop_and_take():
            self.agent_run()
            self.set_prs(pr_node(1, sha="sha2", **CONFLICT), pr_node(2))
            self.done(1, "sha1", "--moved")
            self.take(fix(1))
        self.scan_while(start_push_stop_and_take)
        self.route_all()
        self.assertEqual([r["head_sha"] for r in self.start_all()], ["sha2"])


class BackToThePrecheck(JobCase):
    def test_the_precheck_goes_on_with_what_nobody_took(self):
        nodes = [pr_node(1, comments=[comment("C1")], **CONFLICT), pr_node(2, checks=[check("lint")]),
                 pr_node(3, **CONFLICT)]
        self.set_prs(*nodes)
        self.scan()
        self.take(fix(3))
        self.agent_run()
        self.scan()
        started, _ = self.tick()
        self.assertEqual(sorted(started), [key(1), key(2)])
        self.assertEqual({k: [e["kind"] for e in r["events"]] for k, r in self.workers().items()},
                         {key(1): ["conflict", "comment"], key(2): ["ci_failed"], key(3): ["conflict"]})
        self.assertIsNone(self.state_file("chosen.json"))
        self.assertEqual(self.tick(), ([], []))

    def test_a_conflict_that_went_away_untaken_is_news_the_next_time(self):
        self.set_prs(pr_node(1, comments=[comment("C1")], **CONFLICT), pr_node(2))
        self.scan()
        self.set_prs(pr_node(1, comments=[comment("C1")]), pr_node(2))
        self.scan()
        self.set_prs(pr_node(1, comments=[comment("C1")], **CONFLICT), pr_node(2))
        self.assertEqual([e["kind"] for e in self.events()], ["conflict", "comment"])

    def test_the_outlook_names_the_work_that_nobody_took(self):
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2))
        self.scan()
        outlook = self.state_file("outlook.json")["prs"]
        self.assertEqual([bool(outlook[key(n)]["work"]) for n in (1, 2)], [True, False])


class Stops(JobCase):
    def test_a_stop_is_told_by_an_agent_without_a_pending_json(self):
        self.write_fixture(dict(self.fx, fail={"exit": 1, "stderr": "HTTP 502"}))
        self.assertEqual(self.states("--look"), {STOP: "ready"})
        self.assertIsNone(self.state_file("stop.json"))
        self.assertEqual(self.states(), {STOP: "ready"})
        self.take(STOP)
        self.assertIsNone(self.state_file("pending.json"))
        self.assertEqual(self.states(), {STOP: "running"})
        self.assertEqual(self.run_script("state.py", "ack-stop", self.state_file("stop.json")["since"], "7").returncode, 0)
        for flags in ((), ("--look",)):
            self.assertIn("HTTP 502", self.scan(*flags)[STOP]["reason"])
            self.assertEqual(self.states(*flags), {STOP: "asking"})
        self.assertIn("is asking", self.take(STOP, code=3))

    def test_a_worker_still_runs_while_crazy_diamond_cannot_look(self):
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2))
        self.scan()
        self.take(fix(1))
        self.agent_run()
        self.write_fixture(dict(self.fx, fail={"exit": 1, "stderr": "HTTP 502"}))
        jobs = self.scan()
        self.assertEqual({name: job["state"] for name, job in jobs.items()}, {STOP: "ready", fix(1): "running"})
        self.assertEqual((jobs[fix(1)]["pr_access"], jobs[fix(1)]["subject"]["sha"]), ("changes", "sha1"))

    def test_a_config_nobody_can_read_has_no_repository(self):
        with open(os.path.join(self.home, "config", "automations", "crazy-diamond.yaml"), "w", encoding="utf-8") as f:
            f.write("bogus: 1\n")
        [job] = self.scan().values()
        self.assertEqual((job["id"], job["subject"], job["action"]), (STOP, {}, "tell"))

    def test_columns_are_told_when_no_other_job_goes_first(self):
        self.config(report_to="notion", notion={"link_name": "Work", "data_source": f"collection://{DATABASE}"})
        self.write_json("state/crazy-diamond/columns.json", {
            "data_source": DATABASE, "problems": ["x"], "message": "列が違います。", "since": minutes_ago(3),
            "checked_at": minutes_ago(0), "error": None, "reported": False})
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2))
        self.assertEqual(self.states(), {COLUMNS: "ready", fix(1): "ready"})
        self.take(COLUMNS, fix(1))
        self.assertEqual(self.states(), {COLUMNS: "blocked", fix(1): "running"})
        self.assertEqual(self.agent_run()[0], [key(1)])
        self.assertEqual(self.states(), {COLUMNS: "ready", fix(1): "running"})
        self.take(COLUMNS)
        self.assertIsNone(self.state_file("pending.json"))
        self.assertEqual(self.states(), {COLUMNS: "running", fix(1): "running"})

    def leave(self, number, name, minutes):
        """An agent that was handed the conflict of this PR died and left the event in this file, so many minutes ago."""
        self.take(fix(number))
        if name == "processing.json":
            self.assertEqual(self.run_script("state.py", "claim").returncode, 0)
        path = os.path.join(self.state, name)
        os.utime(path, (time.time() - minutes * 60,) * 2)
        return path

    def three_conflicts(self):
        self.set_prs(pr_node(1, **CONFLICT), pr_node(2, **CONFLICT), pr_node(3, **CONFLICT))
        self.scan()

    def break_github(self):
        self.write_fixture(dict(self.fx, fail={"exit": 1, "stderr": "HTTP 502"}))
        self.assertEqual(self.states()[STOP], "ready")

    def tell_of_the_stop(self):
        """Takes the stop alone, and does what an agent that wakes without a pending.json does."""
        calls = self.calls()
        self.take(STOP)
        self.assertEqual(self.calls(), calls, "it asks GitHub nothing")
        self.assertIsNone(self.state_file("pending.json"))
        self.assertEqual(self.states()[STOP], "running")
        self.assertEqual(self.run_script("state.py", "ack-stop", self.state_file("stop.json")["since"], "7").returncode, 0)

    def assert_the_next_take_hands_over(self, *left):
        """The stop is over, and the agent that is handed PR 3 gets the events that were left too."""
        self.write_fixture({k: v for k, v in self.fx.items() if k != "fail"})
        self.assertEqual(self.states(), {fix(1): "ready", fix(2): "ready", fix(3): "ready"})
        self.take(fix(3))
        self.assertEqual({e["pr"]["number"] for e in self.state_file("pending.json")["events"]}, {*left, 3})
        self.assertEqual(self.agent_run()[0], [key(3)])
        self.assertEqual(sorted(self.workers()), [key(n) for n in (*left, 3)])
        self.assertEqual({k: [e["kind"] for e in r["events"]] for k, r in self.workers().items()},
                         {key(n): ["conflict"] for n in (*left, 3)})

    def test_a_stop_is_told_before_events_that_no_agent_claimed(self):
        self.three_conflicts()
        self.leave(1, "pending.json", 20)
        self.break_github()
        self.tell_of_the_stop()
        self.assert_the_next_take_hands_over(1)

    def test_a_stop_is_told_before_the_events_of_an_agent_that_died(self):
        self.three_conflicts()
        self.leave(1, "processing.json", 61)
        self.break_github()
        self.tell_of_the_stop()
        self.assert_the_next_take_hands_over(1)

    def test_a_stop_is_told_before_events_left_in_both_files(self):
        self.three_conflicts()
        claimed = self.leave(1, "processing.json", 61)
        os.rename(claimed, claimed + ".aside")
        self.leave(2, "pending.json", 20)
        os.rename(claimed + ".aside", claimed)
        self.break_github()
        self.tell_of_the_stop()
        self.assert_the_next_take_hands_over(1, 2)

    def test_a_config_error_is_told_before_events_that_were_left(self):
        self.three_conflicts()
        self.leave(1, "pending.json", 20)
        config = os.path.join(self.home, "config", "automations", "crazy-diamond.yaml")
        with open(config, encoding="utf-8") as f:
            good = f.read()
        with open(config, "w", encoding="utf-8") as f:
            f.write("bogus: 1\n")
        self.assertEqual(self.states(), {STOP: "ready"})
        self.tell_of_the_stop()
        with open(config, "w", encoding="utf-8") as f:
            f.write(good)
        self.assert_the_next_take_hands_over(1)

    def test_a_take_of_a_stop_that_dies_loses_no_event_and_can_be_done_again(self):
        self.three_conflicts()
        self.leave(1, "pending.json", 20)
        self.break_github()
        died = subprocess.run([sys.executable, os.path.join(HERE, "die_before.py"), "2", "jobs.py", "--home", self.home,
                               "take", STOP], env=self.script_env(), capture_output=True, text=True)
        self.assertEqual(died.returncode, KILLED, died.stderr)
        self.tell_of_the_stop()
        self.assert_the_next_take_hands_over(1)

    def test_the_arguments(self):
        self.assertEqual(self.run_script("jobs.py", "scan", "--bogus").returncode, 2)
        self.assertEqual(self.run_script("jobs.py", "take").returncode, 2)


if __name__ == "__main__":
    unittest.main()
