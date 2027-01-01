"""jobs.py, which gives the factory the work of aerosmith and starts what the factory chose. What it says there is to do,
and the batch it writes, are those of precheck.py in the same home."""
import json
import os
import shutil
import tempfile
import unittest

from github_home import ONE, branch, github_config
from test_aerosmith import A, D, REPO, base_config, base_fixture, key, pr, row
from test_issue_source import Repository
from test_told import BUNDLE, WORKER, Agent

TELL, STOP = f"aerosmith.tell/{REPO}", "aerosmith.tell/stop"


def label(name):
    return f"aerosmith.label/{REPO}/{name}"


def repair(name, n=1):
    return f"aerosmith.repair/{REPO}/{name}/b{n}"


class Factory:
    """The steps of the factory, in a BotHome."""

    def scan(self, *args):
        """{id: job} of a scan that succeeds."""
        r = self.run_script("jobs.py", "scan", *args)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        said = json.loads(r.stdout)
        self.max_workers = said["max_workers"]
        return {j["id"]: j for j in said["jobs"]}

    def states(self, *args):
        return {jid: j["state"] for jid, j in self.scan(*args).items()}

    def take(self, *ids):
        r = self.run_script("jobs.py", "take", *ids)
        self.assertEqual((r.returncode, r.stdout), (0, ""), r.stderr)

    def assert_refused(self, why, *ids):
        before = self.files()
        r = self.run_script("jobs.py", "take", *ids)
        self.assertEqual((r.returncode, r.stdout), (3, ""), r.stderr)
        self.assertIn(why, r.stderr)
        self.assertEqual(self.files(), before)

    def start_all(self):
        """What the agent does after its route: `next` until none can start. Returns the ids of the bundles."""
        return [b["bundle"] for b in iter(self.start, None)]

    def files(self):
        """{path: (content, when it was written)} of the state dir."""
        out = {}
        for folder, _, names in os.walk(os.path.join(self.home, "state")):
            for path in (os.path.join(folder, n) for n in names):
                with open(path, encoding="utf-8") as f:
                    out[path] = f.read(), os.stat(path).st_mtime_ns
        return out

    def batch_of_precheck(self):
        """The pending.json that precheck.py writes in a copy of this home, or None."""
        real = self.home
        with tempfile.TemporaryDirectory() as copy:
            self.home = os.path.join(copy, "home")
            shutil.copytree(real, self.home, symlinks=True)
            try:
                self.run_script("precheck.py")
            finally:
                self.home = real
            path = os.path.join(copy, "home", os.path.relpath(self.state, real), "pending.json")
            if not os.path.exists(path):
                return None
            with open(path, encoding="utf-8") as f:
                return json.load(f)

    def take_all(self):
        """Takes every job that can start, and checks that the batch is the one of precheck.py, which chooses no bundle to
        start first. Returns their ids."""
        expected = self.batch_of_precheck()
        ready = [jid for jid, state in self.states().items() if state == "ready"]
        if not ready:
            self.assertIsNone(expected)
            return ready
        self.assertFalse(os.path.exists(os.path.join(self.state, "pending.json")))
        self.take(*ready)
        got = self.state_file("pending.json")
        for batch in (got, expected):
            batch["generated_at"] = None
        self.assertEqual((len(got.pop("first")), expected.pop("first")), (sum("repair" in jid for jid in ready), []))
        self.assertEqual(got, expected)
        return ready


class FromGitHub(Factory, Repository):
    def labeled(self, *numbers):
        """Opens these issues, and an agent labels them and ends before its route."""
        for number in numbers:
            self.open_issue(number)
        self.scan()
        for number in numbers:
            self.ok("label", key(number), "maintenance")

    def test_an_issue_goes_from_the_scan_to_its_merged_pr(self):
        self.open_issue(1)
        self.assertEqual(self.take_all(), [label("issue-1")])
        self.assertEqual(self.states(), {label("issue-1"): "running"})
        self.assertEqual(self.agent_run()[1][0]["bundle"], f"{ONE}-b1")
        self.assertEqual(self.take_all(), [repair("issue-1")])
        self.agent_run()
        self.begin("w1")
        self.assertEqual(self.states(), {repair("issue-1"): "running"})
        self.ready_pr(pr(101), branch(1, 1), "Closes #1\n")
        self.assertEqual(self.done(f"{ONE}-b1", pr=pr(101), handled=[ONE]).returncode, 0)
        self.assertEqual(self.states(), {})
        self.merge(pr(101))
        self.assertEqual(self.states(), {})
        self.assertEqual(self.tasks(), {ONE: "merged"})

    def test_a_job_says_what_the_factory_decides_by(self):
        self.labeled(1)
        self.open_issue(2)
        jobs = self.scan()
        self.assertEqual(self.max_workers, 1)
        since = jobs[repair("issue-1")].pop("since_seconds")
        self.assertIsInstance(since, int)
        self.assertEqual(jobs[repair("issue-1")], {
            "id": repair("issue-1"), "action": "repair", "subject": {"repository": REPO, "issue": 1}, "state": "ready",
            "reason": None, "priority": 4, "needs_worker": True, "pr_access": "changes", "below": [],
            "waits_for_owner": False})
        one = jobs[label("issue-2")]
        self.assertEqual((one["action"], one["priority"], one["needs_worker"], one["pr_access"], one["subject"]),
                         ("label", 2, False, "none", {"repository": REPO, "issue": 2}))

    def test_only_the_chosen_jobs_are_in_the_batch(self):
        self.labeled(1)
        self.open_issue(2)
        self.scan()
        self.take(label("issue-2"))
        batch = self.state_file("pending.json")
        self.assertEqual(([t["ticket"]["id"] for t in batch["triage"]], batch["route"], batch["workers"]["startable"]),
                         ([key(2)], [], 0))
        self.assertEqual(self.states(), {label("issue-2"): "running", repair("issue-1"): "blocked"})
        self.assert_refused("an agent of aerosmith is at work", repair("issue-1"))

    def test_a_chosen_repair_starts_before_an_older_one_that_is_in_no_bundle_yet_either(self):
        self.labeled(1, 2)
        self.scan()
        self.take(repair("issue-2"))
        chosen = {repair("issue-1"): "blocked", repair("issue-2"): "running"}
        self.assertEqual(self.states(), chosen)
        batch = self.ok("claim")
        self.assertEqual(self.states(), chosen)
        self.ok("route")
        self.assertEqual(self.states(), chosen)
        self.assertEqual(self.start_all(), [f"{key(2)}-b1"])
        self.ok("release", batch["generated_at"])

    def test_a_chosen_repair_starts_before_an_older_one_in_the_queue_which_starts_when_it_is_chosen(self):
        self.labeled(1, 2)
        self.scan()
        self.take(repair("issue-1"))
        self.agent_run()
        self.assertEqual({b["state"] for b in self.ledger()["bundles"].values()}, {"queued"})
        self.assertEqual(self.states(), {repair("issue-1"): "ready", repair("issue-2"): "ready"})
        self.take(repair("issue-2"))
        chosen = {repair("issue-1"): "blocked", repair("issue-2"): "running"}
        self.assertEqual(self.states(), chosen)
        batch = self.ok("claim")
        self.assertEqual(self.states(), chosen)
        self.assertEqual(self.start_all(), [f"{key(2)}-b1"])
        self.ok("release", batch["generated_at"])
        self.ready_pr(pr(102), branch(2, 1), "Closes #2\n")
        self.assertEqual(self.done(f"{key(2)}-b1", pr=pr(102), handled=[key(2)]).returncode, 0)
        self.assertEqual(self.states(), {repair("issue-1"): "ready"})
        self.take(repair("issue-1"))
        self.ok("claim")
        self.assertEqual(self.start_all(), [f"{ONE}-b1"])

    def test_a_taken_repair_has_a_reason_until_its_worker_starts(self):
        self.at_once(2)
        self.labeled(1, 2)
        self.scan()
        self.take(repair("issue-1"), repair("issue-2"))
        has_it = "running", "an agent of aerosmith has it"

        def said():
            return [(j["state"], j["reason"]) for _, j in sorted(self.scan().items())]

        self.assertEqual(said(), [has_it, has_it])
        self.ok("claim")
        self.ok("route")
        self.assertEqual(said(), [has_it, has_it])
        self.assertEqual(self.start()["bundle"], f"{ONE}-b1")
        self.assertEqual(said(), [("running", None), has_it])
        self.assertEqual(self.start()["bundle"], f"{key(2)}-b1")
        self.assertEqual(said(), [("running", None), ("running", None)])

    def test_an_older_repair_starts_in_a_slot_that_the_chosen_one_leaves(self):
        self.at_once(2)
        self.labeled(1, 2, 3)
        self.scan()
        self.take(repair("issue-2"))
        self.ok("claim")
        self.ok("route")
        self.assertEqual(self.start_all(), [f"{key(2)}-b1", f"{ONE}-b1"])

    def test_what_cannot_start_any_more_is_refused_as_a_whole(self):
        self.open_issue(1)
        self.open_issue(2)
        self.scan()
        self.assert_refused("is no job any more", label("issue-2"), repair("issue-9"))
        self.take_all()
        self.agent_run()
        self.begin("w1")
        self.assertEqual(self.states(), {repair("issue-1"): "running", repair("issue-2"): "ready"})
        self.assert_refused("1 of 1 workers are at work", repair("issue-2"))

    def test_look_says_the_same_and_writes_nothing(self):
        self.open_issue(1)
        self.open_issue(2)
        before = self.files()
        looked = self.states("--look")
        self.assertEqual(self.files(), before)
        self.assertEqual(self.states(), looked)
        self.take_all()
        self.agent_run()
        self.begin("w1")
        self.write_gh(dict(self.gh, issues={}))
        before = self.files()
        self.scan("--look")
        self.assertEqual(self.files(), before)
        self.write_gh(dict(self.gh, fail=["graphql"]))
        self.assertEqual(self.states("--look")[STOP], "ready")
        self.assertEqual(self.files(), before)

    def test_what_a_scan_found_once_is_kept_for_the_agent_and_for_precheck(self):
        self.open_issue(1)
        self.take_all()
        self.agent_run()
        self.begin("w1")
        self.ready_pr(pr(101), branch(1, 1), "Closes #1\n")
        self.assertEqual(self.done(f"{ONE}-b1", pr=pr(101), handled=[ONE]).returncode, 0)
        self.edit_pr(pr(101), state="CLOSED")
        self.open_issue(2)
        jobs = self.scan()
        self.assertEqual((jobs[TELL]["state"], jobs[TELL]["priority"], jobs[TELL]["subject"]),
                         ("ready", 0, {"repository": REPO}))
        self.take(label("issue-2"))
        self.assertEqual(self.state_file("pending.json")["events"], [])
        self.assertEqual(self.states()[TELL], "blocked")
        self.agent_run()
        self.assertEqual(self.states()[TELL], "ready")
        [event] = self.batch_of_precheck()["events"]
        self.assertEqual((event["kind"], event["bundle"]), ("pr_closed", f"{ONE}-b1"))
        self.take(TELL)
        batch = self.ok("claim")
        self.assertEqual((batch["events"], batch["triage"], batch["route"]), ([event], [], []))
        self.assertEqual(self.states()[TELL], "running")
        self.ok("ack-event", batch["generated_at"], event["id"])
        self.ok("release", batch["generated_at"])
        self.assertNotIn(TELL, self.states())
        self.assertEqual((self.batch_of_precheck() or {"events": []})["events"], [])

    def test_a_stop_is_told_once_and_the_rest_waits(self):
        self.labeled(1)
        self.scan()
        self.write_gh(dict(self.gh, fail=["graphql"]))
        jobs = self.scan()
        self.assertEqual({jid: j["state"] for jid, j in jobs.items()}, {STOP: "ready", repair("issue-1"): "blocked"})
        self.assertEqual((jobs[STOP]["action"], jobs[STOP]["priority"], jobs[STOP]["subject"]),
                         ("tell", 0, {"repository": REPO}))
        self.assert_refused("aerosmith stopped meanwhile", repair("issue-1"))
        self.take(STOP)
        self.assertIsNone(self.state_file("pending.json"), "the agent looks at stop.json only without one")
        self.assertEqual(self.states()[STOP], "running")
        self.assert_refused("is running", STOP)
        self.assertEqual(self.run_script("state.py", "unreported-stop").returncode, 0)
        self.assertEqual(self.run_script("state.py", "ack-stop", self.state_file("stop.json")["since"], "7").returncode, 0)
        jobs = self.scan()
        self.assertEqual((jobs[STOP]["state"], jobs[STOP]["waits_for_owner"]), ("asking", True))
        self.write_gh(dict(self.gh, fail=[]))
        self.assertEqual(self.states(), {repair("issue-1"): "ready"})

    def test_a_config_that_cannot_be_read_is_a_job_of_no_repository(self):
        self.write_config(github_config(repository="no-repository"))
        [job] = self.scan().values()
        self.assertEqual((job["id"], job["subject"], job["state"]), (STOP, {}, "ready"))
        self.take(STOP)
        self.assertEqual(self.states(), {STOP: "running"})


class FromNotion(Factory, Agent):
    """The worker of A's bundle runs, and D and E wait in the queue."""

    def test_the_tickets_of_a_board_go_from_the_scan_to_a_worker(self):
        shutil.rmtree(self.state)
        self.write_fixture(dict(base_fixture(), rows=[]))
        self.assertEqual(self.states(), {STOP: "ready"})
        self.assertEqual(self.state_file("stop.json")["code"], 14)
        self.baseline()
        self.write_config(dict(base_config(), max_parallel_workers="2"))
        self.write_fixture(dict(base_fixture(), rows=[row(A), row(D)]))
        self.assertEqual(self.scan()[label(f"ticket-{A}")]["subject"], {"repository": REPO, "ticket": A})
        self.assertEqual(self.take_all(), [label(f"ticket-{A}"), label(f"ticket-{D}")])
        self.agent_run()
        self.assertEqual(self.take_all(), [repair(f"ticket-{A}"), repair(f"ticket-{D}")])
        self.agent_run()
        self.assertEqual(self.start()["bundle"], f"{A}-b1")
        self.assertEqual(self.states(), {repair(f"ticket-{A}"): "running", repair(f"ticket-{D}"): "ready"})

    def test_a_worker_that_adds_to_a_pr_has_its_head_and_what_it_is_stacked_on(self):
        self.edit_pr(pr(100), state="OPEN", isDraft=True, reviewDecision="", headRefName="top", baseRefName="low",
                     headRefOid="abc")
        self.edit_pr(pr(90), state="OPEN", isDraft=True, reviewDecision="", headRefName="low", baseRefName="main")
        self.add_issues(1)
        self.triage("100")
        self.ok("release", self.read("processing")["generated_at"])
        job = self.scan()[repair("pr-100")]
        self.assertEqual((job["state"], job["subject"], job["below"]),
                         ("ready", {"repository": REPO, "issue": 1, "pr": 100, "sha": "abc"}, [90]))

    def test_a_goal_pr_that_merged_is_not_the_one_its_worker_changes(self):
        self.edit_pr(pr(100), state="MERGED", headRefName="old", baseRefName="low")
        self.edit_pr(pr(90), state="OPEN", isDraft=True, reviewDecision="", headRefName="low", baseRefName="main")
        self.add_issues(1)
        self.triage("100")
        self.ok("release", self.read("processing")["generated_at"])
        job = self.scan()[repair("pr-100")]
        self.assertEqual((job["subject"], job["below"]), ({"repository": REPO, "issue": 1}, [90]))

    def test_a_question_is_told_and_then_waits_for_the_owner(self):
        self.edit_pr(pr(100), state="OPEN", isDraft=True, reviewDecision="", author="someone-else")
        self.add_issues(1)
        self.triage("100")
        self.ok("release", self.read("processing")["generated_at"])
        self.assertEqual(self.states()[TELL], "ready")
        self.take(TELL)
        self.assertEqual(self.agent_run()[0]["route"], ["pr#100"])
        jobs = self.scan()
        self.assertNotIn(TELL, jobs)
        self.assertEqual((jobs[repair("pr-100")]["state"], jobs[repair("pr-100")]["waits_for_owner"]), ("asking", True))
        self.ok("answer", "pr#100", "merge")
        self.assertEqual(self.states()[repair("pr-100")], "ready")

    def test_a_chosen_repair_starts_before_an_older_one_of_the_same_goal(self):
        """The owner wants issue 1 in a second PR, and the first worker of A ended without a report."""
        self.write_config(dict(base_config(), max_parallel_workers="1", merge={"draft": "ask"}))
        self.add_issues(1)
        self.triage("none")
        self.assertEqual(self.route(A)["to"], "ask")
        self.ok("ack-ask", A, key(1))
        self.ok("release", self.read("processing")["generated_at"])
        self.ok("answer", A, "new")
        self.ok("done", BUNDLE, "--run", "1", "--dispatch", WORKER)
        ledger = self.ledger()
        ledger["bundles"][BUNDLE]["ended_at"] = "2026-12-01T00:00:00+00:00"
        self.save("state", ledger)
        jobs = self.states()
        self.assertEqual((jobs[repair(f"ticket-{A}")], jobs[repair(f"ticket-{A}", 2)]), ("ready", "ready"))
        self.take(repair(f"ticket-{A}", 2))
        self.ok("claim")
        self.assertEqual(self.route(A)["bundle"], f"{A}-b2")
        self.assertEqual(self.states()[repair(f"ticket-{A}", 2)], "running")
        self.assertEqual(self.start_all(), [f"{A}-b2"])

    def test_the_entries_of_an_agent_that_died_go_to_the_next_one(self):
        self.edit_rows(**{A: {"status": "Done"}})
        self.assertEqual(self.states()[TELL], "ready")
        self.take(TELL)
        first = self.ok("claim")
        self.assertEqual([c["id"] for c in first["changed"]], [A])
        self.die()
        self.assertEqual(self.states()[TELL], "ready")
        self.take(TELL)
        self.assertEqual(self.ok("claim")["changed"], first["changed"])


if __name__ == "__main__":
    unittest.main()
