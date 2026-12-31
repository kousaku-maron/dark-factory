"""jobs.py, which gives the factory the work of harvest and starts what the factory chose. What it says there is to do, and
the batch it writes, are those of precheck.py in the same home."""
import json
import os
import shutil
import tempfile
import unittest

from test_harvest import (MERGED, OTHER, REPO, T1, BotHome, FixStatusHome, HookHome, HookSteps, gh_url, issue, pr,
                          ticket, tracker_url, write_skills)

STOP = "harvest.tell/stop"


def settle(name):
    return f"harvest.settle/{REPO}/{name}"


class Factory:
    """The steps of the factory, in a BotHome."""

    def scan(self, *args):
        """{id: job} of a scan that succeeds."""
        r = self.script("jobs.py", "scan", *args)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return {j["id"]: j for j in json.loads(r.stdout)["jobs"]}

    def states(self, *args):
        return {jid: j["state"] for jid, j in self.scan(*args).items()}

    def take(self, *ids):
        r = self.script("jobs.py", "take", *ids)
        self.assertEqual((r.returncode, r.stdout), (0, ""), r.stderr)

    def assert_refused(self, why, *ids):
        before = self.files()
        r = self.script("jobs.py", "take", *ids)
        self.assertEqual((r.returncode, r.stdout), (3, ""), r.stderr)
        self.assertIn(why, r.stderr)
        self.assertEqual(self.files(), before)

    def assert_gone(self, *ids):
        """No scan names these jobs any more, --look says so before one that writes, and none can start."""
        before = self.files()
        self.assertFalse(set(ids) & set(self.states("--look")))
        self.assertEqual(self.files(), before)
        self.assertFalse(set(ids) & set(self.states()))
        for jid in ids:
            self.assert_refused("is no job any more", jid)

    def files(self):
        """{path: (content, when it was written)} of the state dir."""
        out = {}
        for folder, _, names in os.walk(self.state):
            for path in (os.path.join(folder, n) for n in names):
                with open(path, encoding="utf-8") as f:
                    out[path] = f.read(), os.stat(path).st_mtime_ns
        return out

    def told_by_precheck(self):
        """{key: event} that precheck.py tells in a copy of this home."""
        home, state = self.home, self.state
        with tempfile.TemporaryDirectory() as copy:
            self.home, self.state = os.path.join(copy, "home"), os.path.join(copy, "home", os.path.relpath(state, home))
            shutil.copytree(home, self.home, symlinks=True)
            try:
                self.precheck()
                return {e["key"]: e for e in (self.read("pending") or {"events": []})["events"]}
            finally:
                self.home, self.state = home, state


class Cases(Factory, HookSteps, BotHome):
    def setUp(self):
        super().setUp()
        self.baseline()

    def test_each_case_is_a_job_until_an_agent_settled_it(self):
        self.gh["items"] = [issue(3), pr(4)]
        expected = self.told_by_precheck()
        jobs = self.scan()
        self.assertIsNone(self.read("pending"))
        self.assertIsInstance(jobs[settle("pr-4")].pop("since_seconds"), int)
        self.assertEqual(jobs[settle("pr-4")], {
            "id": settle("pr-4"), "action": "settle", "subject": {"repository": REPO, "pr": 4, "sha": "sha4"},
            "state": "ready", "reason": None, "priority": 2, "needs_worker": False, "pr_access": "none", "below": [],
            "waits_for_owner": False})
        self.assertEqual(jobs[settle("issue-3")]["subject"], {"repository": REPO, "issue": 3})
        self.assertEqual(set(jobs), {settle("issue-3"), settle("pr-4")})
        self.assertEqual(self.states(), {settle("issue-3"): "ready", settle("pr-4"): "ready"}, "a later scan keeps them")

        self.take(settle("pr-4"))
        self.assertEqual(self.states(), {settle("issue-3"): "blocked", settle("pr-4"): "running"})
        self.assert_refused("an agent of harvest is at work", settle("issue-3"))
        first = self.claim()
        self.assertEqual(self.states()[settle("pr-4")], "running")
        self.release()
        self.assertEqual(self.states(), {settle("issue-3"): "ready"})
        self.take(settle("issue-3"))
        second = self.claim()
        self.release()
        self.assertEqual({**first, **second}, expected)
        self.assertEqual(self.states(), {})
        self.assertEqual(self.events(), {})

    def test_precheck_goes_on_from_what_a_scan_left(self):
        self.gh["items"] = [issue(3)]
        self.scan()
        self.gh["items"].append(issue(4))
        self.assertEqual(set(self.events()), {f"ticket_missing:{REPO}#3", f"ticket_missing:{REPO}#4"})
        self.assertEqual(self.states(), {})
        self.assertEqual(self.events(), {})

    def test_two_events_about_one_ticket_are_one_job(self):
        self.gh["items"] = [pr(2, body=tracker_url(T1))]
        self.tracker["tickets"] = [ticket(T1, "Not started")]
        jobs = self.scan()
        self.assertEqual({jid: j["subject"] for jid, j in jobs.items()},
                         {settle(f"ticket-{T1}"): {"repository": REPO, "ticket": T1}})
        self.take(*jobs)
        self.assertEqual({e["kind"] for e in self.claim().values()}, {"status_mismatch", "pr_link_missing"})

    def test_the_events_of_an_agent_that_died_can_start_again(self):
        self.gh["items"] = [issue(3)]
        self.scan()
        self.take(settle("issue-3"))
        first = self.claim()
        self.age("processing")
        self.assertEqual(self.states(), {settle("issue-3"): "ready"})
        self.take(settle("issue-3"))
        self.assertEqual(self.claim(), first)

    def test_a_drift_that_goes_away_before_an_agent_has_it_is_no_job(self):
        self.gh["items"] = [issue(3), issue(4)]
        self.scan()
        self.gh["items"] = [issue(4)]
        self.assert_gone(settle("issue-3"))
        self.assertEqual(self.states(), {settle("issue-4"): "ready"})
        self.gh["items"] = []
        self.assert_gone(settle("issue-4"))
        self.gh["items"] = [issue(3)]
        self.assertEqual(self.states(), {settle("issue-3"): "ready"}, "a drift that comes back is a new job")
        self.take(settle("issue-3"))
        self.assertEqual(list(self.claim()), [f"ticket_missing:{REPO}#3"])

    def test_a_drift_that_goes_away_after_its_agent_died_is_no_job(self):
        for batch in ("processing", "pending"):
            with self.subTest(left_in=batch):
                self.setUp()
                self.gh["items"] = [issue(3), issue(4)]
                self.take(*self.scan())
                if batch == "processing":
                    self.claim()
                self.age(batch)
                self.gh["items"] = [issue(4)]
                self.assert_gone(settle("issue-3"))
                self.assertEqual(self.states(), {settle("issue-4"): "ready"})
                self.take(settle("issue-4"))
                self.assertEqual(list(self.claim()), [f"ticket_missing:{REPO}#4"])

    def test_a_drift_that_goes_away_while_its_agent_works_stays_with_the_agent(self):
        self.gh["items"] = [issue(3)]
        self.take(*self.scan())
        batch = self.claim()
        self.gh["items"] = []
        self.assertEqual(self.states(), {settle("issue-3"): "running"})
        self.assertEqual({e["key"]: e for e in self.read("processing")["events"]}, batch)

    def test_what_is_no_job_is_refused_as_a_whole(self):
        self.gh["items"] = [issue(3)]
        self.scan()
        self.assert_refused("is no job any more", settle("issue-3"), settle("issue-9"))

    def test_a_scan_that_dies_loses_no_event(self):
        for name in ("untold.json", "seen.json:2"):
            with self.subTest(after=name):
                self.setUp()
                self.gh["items"] = [issue(3)]
                self.extra_env = {"PYTHONPATH": os.path.join(os.path.dirname(__file__), "crash_hook"),
                                  "HARVEST_DIE_AFTER": name}
                self.assertLess(self.script("jobs.py", "scan").returncode, 0)
                self.extra_env = {}
                self.assertEqual(self.states(), {settle("issue-3"): "ready"})
                self.take(settle("issue-3"))
                self.assertEqual(list(self.claim()), [f"ticket_missing:{REPO}#3"])

    def test_a_drift_that_comes_back_after_a_scan_that_died_is_a_job(self):
        for name in ("seen.json", "untold.json", "seen.json:2"):
            with self.subTest(after=name):
                self.setUp()
                self.gh["items"] = [issue(3), issue(4)]
                self.scan()
                self.gh["items"] = [issue(4)]
                self.extra_env = {"PYTHONPATH": os.path.join(os.path.dirname(__file__), "crash_hook"),
                                  "HARVEST_DIE_AFTER": name}
                self.assertLess(self.script("jobs.py", "scan").returncode, 0)
                self.extra_env = {}
                self.gh["items"] = [issue(3), issue(4)]
                self.assertEqual(self.states(), {settle("issue-3"): "ready", settle("issue-4"): "ready"})

    def test_a_stop_is_told_once_and_the_rest_waits(self):
        self.gh["items"] = [issue(3)]
        self.scan()
        self.tracker["accounts"] = []
        jobs = self.scan()
        self.assertEqual({jid: j["state"] for jid, j in jobs.items()}, {STOP: "ready", settle("issue-3"): "blocked"})
        self.assertEqual((jobs[STOP]["action"], jobs[STOP]["priority"], jobs[STOP]["subject"]),
                         ("tell", 0, {"repository": REPO}))
        self.assert_refused("harvest stopped meanwhile", settle("issue-3"))
        self.take(STOP)
        self.assertIsNone(self.read("pending"), "the agent looks at stop.json only without one")
        self.assertEqual(self.states()[STOP], "running")
        self.assertEqual(self.script("state.py", "ack-stop", self.read("stop")["since"]).returncode, 0)
        self.assertEqual(self.scan()[STOP]["waits_for_owner"], True)
        self.tracker["accounts"] = [{"name": "Example", "workspace": "Example Inc."}]
        self.assertEqual(self.states(), {settle("issue-3"): "ready"})
        self.assertIsNone(self.read("stop"))

    def test_a_config_that_cannot_be_read_is_a_job_of_no_repository(self):
        self.write_config("repositories:\n")
        [job] = self.scan().values()
        self.assertEqual((job["id"], job["subject"], job["state"]), (STOP, {}, "ready"))


class NoBaseline(Factory, BotHome):
    def test_the_first_scan_is_the_baseline(self):
        self.gh["items"] = [issue(3)]
        self.assertEqual(self.states("--look"), {})
        self.assertEqual(self.files(), {})
        self.assertEqual(self.states(), {})
        self.gh["items"].append(issue(4))
        self.assertEqual(self.states(), {settle("issue-4"): "ready"})


class NoTracker(Factory, HookSteps, BotHome):
    def test_an_issue_left_open_runs_its_detect_hook(self):
        write_skills(self.home, "example-close-issue")
        self.config["hooks"] = {"close-issue": {"when": "detect", "kinds": ["issue_left_open"],
                                                "skill": "example-close-issue"}}
        del self.config["tracker"], self.config["status_map"]
        self.write_config()
        self.gh["items"] = [issue(9), pr(10, body="Closes #9")]
        self.baseline()
        self.gh["items"][1] = pr(10, state="MERGED", merged_at=MERGED, body="Closes #9")
        self.assertEqual(self.states(), {settle("issue-9"): "ready"})
        self.assertEqual(self.states(), {settle("issue-9"): "ready"})
        self.take(settle("issue-9"))
        [ev] = self.claim().values()
        self.assertEqual((ev["kind"], ev["subject"]), ("hook_due", gh_url(9, "issues")))
        self.run_hook(ev["run"], ok=True, summary="closed the issue")
        self.release()
        self.gh["items"][0] = issue(9, state="CLOSED", reason="COMPLETED")
        self.assertEqual(self.states(), {})
        self.assertEqual(self.calls(self.tr_log), [])


class Status(Factory, HookSteps, FixStatusHome):
    def test_a_scan_writes_a_status_and_look_does_not(self):
        self.gh["items"] = [pr(2, state="MERGED", merged_at=MERGED)]
        before = self.files()
        self.assertEqual(self.states("--look"), {})
        self.assertEqual((self.files(), self.written()), (before, []))
        self.assertEqual(self.states(), {})
        self.assertEqual(self.written(), [{"id": T1, "status": "Done"}])
        self.landed("Done")
        self.assertEqual(self.states(), {})

    def test_a_question_waits_for_the_owner_until_they_answer(self):
        self.edit("In review", OTHER)
        job = settle(f"ticket-{T1}")
        self.assertEqual(self.states(), {job: "ready"})
        self.take(job)
        [key] = self.claim()
        self.release()
        self.assertEqual((self.scan()[job]["state"], self.scan()[job]["waits_for_owner"]), ("asking", True))
        self.assertEqual(self.ledger("fix", key).returncode, 0)
        self.assertEqual(self.states(), {})
        self.assertEqual(self.written(), [{"id": T1, "status": "In progress"}])

    def test_a_question_goes_away_once_a_scan_of_the_whole_view_finds_the_status_right(self):
        self.edit("In review", OTHER)
        job = settle(f"ticket-{T1}")
        self.assertEqual(self.states(), {job: "ready"})
        self.edit("In progress", OTHER)
        for reads_t1 in (False, True):
            with self.subTest(reads_t1=reads_t1), self.view_read_in_part(reads_t1):
                self.assertEqual(self.states("--look"), {job: "ready"})
                self.assertEqual(self.states(), {job: "ready"})
        self.assert_gone(job)
        self.edit("In review", OTHER)
        self.assertEqual(self.states(), {job: "ready"})


class Answered(Factory, HookHome):
    def test_a_hook_the_owner_chose_is_a_job_of_its_case(self):
        self.assertEqual(self.states(), {settle("issue-3"): "ready"})
        self.take(settle("issue-3"))
        self.claim()
        self.release()
        run = self.answer(self.key, "create-ticket")
        self.assertEqual(self.states(), {settle("issue-3"): "ready"})
        self.take(settle("issue-3"))
        self.assertEqual(list(self.claim()), [f"hook_due:{run}"])

    def test_what_the_owner_answered_stays_a_job_when_its_drift_goes_away(self):
        for kind in ("hook_due", "hook_outdated"):
            with self.subTest(kind=kind):
                self.setUp()
                self.take(*self.scan())
                self.claim()
                self.release()
                run = self.answer(self.key, "create-ticket")
                if kind == "hook_due":
                    self.scan()
                self.gh["items"] = []
                self.scan()
                self.assertEqual(self.states("--look"), {settle("issue-3"): "ready"})
                self.assertEqual(self.states(), {settle("issue-3"): "ready"})
                self.take(settle("issue-3"))
                self.assertEqual(list(self.claim()), [f"{kind}:{run}"])


if __name__ == "__main__":
    unittest.main()
