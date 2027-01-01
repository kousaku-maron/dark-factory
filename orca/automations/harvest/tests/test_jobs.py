"""jobs.py, which gives the factory the work of harvest and starts what the factory chose. What it says there is to do, and
the batch it writes, are those of precheck.py in the same home."""
import itertools
import json
import os
import shutil
import tempfile
import time
import unittest

from test_harvest import (MERGED, OTHER, OWNER, REPO, T1, T2, T3, BotHome, FixStatusHome, HookHome, HookSteps, gh_url,
                          issue, pr, stamp, ticket, tracker_url, write_skills)

STOP = "harvest.tell/stop"
T0 = "0" * 32
SECOND = "example-org/another-app"  # the config names it after REPO; its item keys sort before those of REPO


def settle(name, repo=REPO):
    return f"harvest.settle/{repo}/{name}"


def in_second(node):
    """This issue or PR, or this URL, in SECOND."""
    return json.loads(json.dumps(node).replace(REPO, SECOND))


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

    def test_a_merged_pr_past_its_window_is_a_job_until_an_agent_has_it(self):
        self.gh["items"] = [pr(2, state="MERGED", merged_at=MERGED), pr(4, state="MERGED", merged_at=MERGED)]
        jobs = {settle("pr-2"): "ready", settle("pr-4"): "ready"}
        self.assertEqual(self.states(), jobs)
        self.gh["hidden"] = [f"{REPO}#2", f"{REPO}#4"]
        for _ in range(2):
            self.assertEqual(self.states("--look"), jobs)
            self.assertEqual(self.states(), jobs)
        self.take(settle("pr-2"))
        self.assertEqual(list(self.claim()), [f"merged_without_ticket:{REPO}#2"])
        self.release()
        self.assertEqual(self.states(), {settle("pr-4"): "ready"})

    def test_a_merged_pr_past_its_window_that_gets_a_ticket_is_no_job(self):
        for named_by in ("the ticket", "the PR"):
            with self.subTest(named_by=named_by):
                self.setUp()
                self.gh["items"] = [pr(2, state="MERGED", merged_at=MERGED)]
                self.scan()
                self.gh["hidden"] = [f"{REPO}#2"]
                self.assertEqual(self.states(), {settle("pr-2"): "ready"})
                self.tracker["tickets"] = [ticket(T1, "Done", urls=[gh_url(2)])]
                if named_by == "the PR":
                    self.tracker["tickets"][0]["in_view"] = False
                    self.gh["items"][0]["body"] = tracker_url(T1)
                self.assert_gone(settle("pr-2"))

    def test_a_merged_pr_past_its_window_whose_ticket_is_gone_is_a_job_until_an_agent_has_it(self):
        for reason, tickets in (("missing", []),
                                ("left the data source", [ticket(T3, in_view=False, in_data_source=False)])):
            with self.subTest(reason=reason):
                self.setUp()
                self.tracker["tickets"] = tickets
                self.gh["items"] = [pr(2, state="MERGED", merged_at=MERGED)]
                self.assertEqual(self.ledger("link", f"{REPO}#2", T3).returncode, 0)
                self.assert_waits_past_its_window(f"ticket_gone:{REPO}#2:{T3}")

    def test_a_merged_pr_past_its_window_with_a_ticket_outside_the_view_and_another_is_a_job_until_an_agent_has_it(self):
        self.tracker["tickets"] = [ticket(T1, "Done", urls=[gh_url(2)]), ticket(T2, "Done", in_view=False)]
        self.gh["items"] = [pr(2, state="MERGED", merged_at=MERGED, body=tracker_url(T2))]
        self.assert_waits_past_its_window(f"link_conflict:{REPO}#2:{T1},{T2}")

    def test_a_merged_pr_past_its_window_that_the_owner_gave_no_ticket_and_a_ticket_names_is_a_job(self):
        self.tracker.update(tickets=[ticket(T1, "Done", in_view=False)], find={gh_url(2): [T1]})
        self.gh["items"] = [pr(2, state="MERGED", merged_at=MERGED)]
        self.assertEqual(self.states(), {}, "the PR has a ticket")
        self.assertEqual(self.ledger("none", f"{REPO}#2").returncode, 0)
        self.assert_waits_past_its_window(f"link_conflict:{REPO}#2:{T1}")

    def test_a_conflict_with_a_ticket_outside_the_view_that_the_owner_linked_is_a_job_until_an_agent_has_it(self):
        self.tracker["tickets"] = [ticket(T1, "Done", urls=[gh_url(2)]), ticket(T2, "Done", in_view=False)]
        self.gh["items"] = [pr(2, state="MERGED", merged_at=MERGED)]
        self.assertEqual(self.ledger("link", f"{REPO}#2", T2).returncode, 0)
        self.assert_waits_past_its_window(f"link_conflict:{REPO}#2:{T1},{T2}")

    def test_a_conflict_with_a_ticket_outside_the_view_that_a_pr_of_the_same_issue_names_is_a_job(self):
        self.tracker["tickets"] = [ticket(T1, "Done", urls=[gh_url(2)]), ticket(T0, "Done", in_view=False)]
        self.gh["items"] = [pr(2, state="MERGED", merged_at=MERGED, closes=[3]),
                            pr(4, state="MERGED", merged_at=MERGED, closes=[3], body=tracker_url(T0)),
                            issue(3, state="CLOSED", reason="COMPLETED", closers=[(2, "MERGED"), (4, "MERGED")])]
        self.assertEqual(self.states(), {settle("issue-3"): "ready", settle("pr-2"): "ready"})
        self.gh["hidden"] = [f"{REPO}#{n}" for n in (2, 3, 4)]
        self.take(settle("issue-3"))
        self.claim()
        self.release()
        for _ in range(2):
            self.assertEqual(self.states(), {settle("pr-2"): "ready"})

    def assert_waits_past_its_window(self, key):
        """The event `key` of PR 2, the only one, stays a job after the searches stop returning the PR, until an agent has
        it."""
        [(jid, found)] = self.scan().items()
        self.gh["hidden"] = [f"{REPO}#2"]
        for args in (["--look"], []) * 2:
            [(waits, job)] = self.scan(*args).items()
            self.assertEqual((waits, job["state"], job["subject"]), (jid, "ready", found["subject"]))
        self.take(jid)
        self.assertEqual(list(self.claim()), [key])
        self.release()
        self.assertEqual(self.states(), {})

    def test_a_merged_pr_past_its_window_linked_to_another_ticket_is_no_job(self):
        for in_view in (True, False):
            with self.subTest(in_view=in_view):
                self.setUp()
                self.gh["items"] = [pr(2, state="MERGED", merged_at=MERGED)]
                self.assertEqual(self.ledger("link", f"{REPO}#2", T3).returncode, 0)
                [jid] = self.scan()
                self.gh["hidden"] = [f"{REPO}#2"]
                self.assertEqual(self.states(), {jid: "ready"})
                self.tracker["tickets"] = [ticket(T1, "Done", urls=[gh_url(2)], in_view=in_view)]
                self.assertEqual(self.ledger("link", f"{REPO}#2", T1).returncode, 0)
                self.assert_gone(jid)

    def test_an_issue_past_githubs_result_cap_is_a_job_until_it_is_deleted(self):
        self.gh["items"] = [issue(3)]
        self.scan()
        self.gh.update(hidden=[f"{REPO}#3"], issue_count=1001)
        self.assertEqual(self.states("--look"), {settle("issue-3"): "ready"})
        self.assertEqual(self.states(), {settle("issue-3"): "ready"})
        self.gh["items"] = []
        self.assert_gone(settle("issue-3"))

    def test_what_the_searches_no_longer_match_is_no_job(self):
        items = {settle("issue-3"): issue(3), settle("pr-4"): pr(4, state="MERGED", merged_at=stamp())}
        for job, item in items.items():
            with self.subTest(job=job):
                self.setUp()
                self.gh["items"] = [item]
                self.scan()
                self.gh["hidden"] = [f"{REPO}#{item['number']}"]
                self.assert_gone(job)

    def test_an_issue_the_search_no_longer_matches_is_no_job_while_there_are_more_than_the_cap(self):
        self.gh["items"] = [dict(issue(3), updatedAt="2026-12-10T00:00:00Z"),
                            dict(issue(4), updatedAt="2026-12-11T00:00:00Z")]
        self.scan()
        self.gh.update(hidden=[f"{REPO}#3"], issue_count=1001)
        self.assertEqual(self.states(), {settle("issue-3"): "ready", settle("issue-4"): "ready"})
        self.gh["items"][0]["updatedAt"] = "2026-12-12T00:00:00Z"  # as an edit of its assignee does
        self.assert_gone(settle("issue-3"))
        self.assertEqual(self.states(), {settle("issue-4"): "ready"})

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

    def tries_when_it_comes_back(self, body=""):
        """Whether the event of issue 3 asks the agent to look for its ticket, after a scan that found it a ticket."""
        self.ticket_names(issue(3))
        self.assert_gone(settle("issue-3"))
        self.ticket_names()
        self.gh["items"] = [issue(3, body=body)]
        self.take(*self.scan())
        [ev] = self.claim().values()
        return ev.get("ai_try", False)

    def test_a_ticket_that_no_agent_looked_for_is_looked_for_when_the_drift_comes_back(self):
        for left_in in ("untold", "pending"):
            with self.subTest(left_in=left_in):
                self.setUp()
                self.gh["items"] = [issue(3)]
                self.scan()
                if left_in == "pending":
                    self.take(settle("issue-3"))
                    self.age("pending")
                self.assertTrue(self.tries_when_it_comes_back())

    def test_a_ticket_that_an_agent_looked_for_is_looked_for_again_only_with_another_body(self):
        for body, again in (("", False), ("changed", True)):
            for ended in (True, False):
                with self.subTest(body=body, the_agent_ended=ended):
                    self.setUp()
                    self.gh["items"] = [issue(3)]
                    self.take(*self.scan())
                    self.assertTrue(self.claim()[f"ticket_missing:{REPO}#3"]["ai_try"])
                    if ended:
                        self.release()
                    else:
                        self.age("processing")
                    self.assertEqual(self.tries_when_it_comes_back(body), again)

    def test_a_ticket_is_looked_for_again_after_a_claim_that_died_before_its_agent_had_the_events(self):
        self.gh["items"] = [issue(3)]
        self.take(*self.scan())
        self.extra_env = {"PYTHONPATH": os.path.join(os.path.dirname(__file__), "crash_hook"),
                          "HARVEST_DIE_AFTER": "processing.json"}
        self.assertLess(self.script("state.py", "claim").returncode, 0)
        self.extra_env = {}
        self.age("processing")
        self.assertTrue(self.tries_when_it_comes_back())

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
        self.assertEqual(self.script("state.py", "ack-stop", self.read("stop")["since"], "7").returncode, 0)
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

    def test_an_issue_left_open_stays_a_job_past_the_window_of_its_pr_until_it_is_closed(self):
        del self.config["tracker"], self.config["status_map"]
        self.write_config()
        self.baseline()
        self.gh["items"] = [issue(9), pr(10, state="MERGED", merged_at=MERGED, body="Closes #9")]
        self.assertEqual(self.states(), {settle("issue-9"): "ready"})
        self.gh["hidden"] = [f"{REPO}#10"]
        self.assertEqual(self.states("--look"), {settle("issue-9"): "ready"})
        self.assertEqual(self.states(), {settle("issue-9"): "ready"})
        self.gh["items"][0] = issue(9, state="CLOSED", reason="COMPLETED")
        self.assert_gone(settle("issue-9"))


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

    def past_its_window(self, *tickets, **modes):
        """PR 2 merged, too long ago for the searches. Its body names T2, which is outside the view, and T1 has its URL."""
        self.setUp()
        self.set_fix(owner_changed="ask", other_changed="ask", **modes)
        self.gh.update(items=[pr(2, state="MERGED", merged_at=MERGED, body=tracker_url(T2))], hidden=[f"{REPO}#2"])
        self.tracker["tickets"] = [ticket(T1, "Done", urls=[gh_url(2)]), ticket(T2, "Done", in_view=False), *tickets]

    def assert_asks_about_the_owners_edit(self, jid):
        """The owner's edit of T1 waits for an agent as the owner's, and nothing writes over it before the owner answers."""
        key = f"status_mismatch:{T1}:landed:In progress"
        for args in (["--look"], []) * 2:
            self.assertEqual(self.states(*args).get(jid), "ready")
        self.take(jid)
        ev = self.claim()[key]
        self.assertEqual((ev["action"], ev["cause"]), ("ask", "owner_changed"))
        self.release()
        for _ in range(2):
            self.assertEqual(self.states(), {jid: "asking"})
        self.assertEqual(self.written(), [])

    def test_a_status_the_owner_set_back_keeps_its_cause_past_the_window_of_its_pr(self):
        for github_moved in ("auto", "ask"):
            with self.subTest(github_moved=github_moved):
                self.past_its_window(github_moved=github_moved)
                self.assertEqual(self.states(), {})
                self.edit("In progress", OWNER)
                self.assertEqual(self.states(), {settle(f"ticket-{T1}"): "ready"})
                self.assert_asks_about_the_owners_edit(settle(f"ticket-{T1}"))

    def test_a_status_the_owner_set_back_keeps_its_cause_while_a_conflict_of_the_same_pr_waits(self):
        for github_moved in ("auto", "ask"):
            with self.subTest(github_moved=github_moved):
                self.past_its_window(ticket(T3, "Done", urls=[gh_url(2)]), github_moved=github_moved)
                self.assertEqual(self.states(), {settle("pr-2"): "ready"})
                self.edit("In progress", OWNER)
                for _ in range(2):
                    self.assertEqual(self.states(), {settle("pr-2"): "ready", settle(f"ticket-{T1}"): "ready"})
                self.take(settle("pr-2"))
                self.assertEqual(list(self.claim()), [f"link_conflict:{REPO}#2:{T1},{T3}"])
                self.release()
                self.assert_asks_about_the_owners_edit(settle(f"ticket-{T1}"))

    def test_a_conflict_is_no_job_once_the_owner_takes_one_of_its_tickets_out_of_the_view(self):
        for out, past_its_window in itertools.product((T0, T3), (False, True)):  # T0 comes before T1, T3 after it
            with self.subTest(out=out, past_its_window=past_its_window):
                self.setUp()
                self.gh["items"] = [pr(2, state="MERGED", merged_at=MERGED)]
                self.tracker["tickets"] = [ticket(tid, "Done", urls=[gh_url(2)]) for tid in (T1, out)]
                self.assertEqual(self.states(), {settle("pr-2"): "ready"})
                if past_its_window:
                    self.gh["hidden"] = [f"{REPO}#2"]
                self.assertEqual(self.states(), {settle("pr-2"): "ready"})
                self.tracker["tickets"][1]["in_view"] = False
                self.assert_gone(settle("pr-2"))
                self.edit("In progress", OWNER)
                self.assert_asks_about_the_owners_edit(settle(f"ticket-{T1}"))


class TwoRepositories(Factory, HookSteps, FixStatusHome):
    """The ticket is linked to the draft PR 2 of the second repository in the config."""

    def setUp(self):
        super().setUp()
        self.tid = self.TICKET.replace("-", "")  # as harvest writes it
        self.config["repositories"][SECOND] = self.config["repositories"][REPO]
        self.write_config()
        self.gh["repos"].append(SECOND)
        self.gh["items"] = [in_second(pr(2, draft=True))]
        self.set_urls(in_second(gh_url(2)))
        self.assertEqual(self.states(), {})

    def set_urls(self, *urls):
        """The ticket names these URLs, in an edit that makes harvest read its body again."""
        self.tracker["tickets"][0].update(urls=list(urls), updated_at=stamp())

    def assert_one_job_until_answered(self, repo):
        """A status that somebody else sets is one job of this repository from when it is found until the owner answers.
        Returns the key of the drift."""
        job = settle(f"ticket-{self.tid}", repo)
        self.edit("In review", OTHER)
        self.assertEqual({jid: (j["state"], j["subject"]) for jid, j in self.scan().items()},
                         {job: ("ready", {"repository": repo, "ticket": self.tid})})
        self.take(job)
        self.assertEqual(self.states(), {job: "running"})
        [key] = self.claim()
        self.assertEqual(self.states(), {job: "running"})
        self.release()
        self.assertEqual({jid: (j["state"], j["subject"]) for jid, j in self.scan().items()},
                         {job: ("asking", {"repository": repo, "ticket": self.tid})})
        return key

    def test_a_ticket_is_one_job_of_the_repository_of_its_pr(self):
        self.assert_one_job_until_answered(SECOND)

    def test_a_ticket_with_prs_in_both_is_one_job_of_the_first_in_the_config(self):
        self.gh["items"].append(pr(2, draft=True))
        self.set_urls(gh_url(2), in_second(gh_url(2)))
        self.assert_one_job_until_answered(REPO)

    def test_a_link_of_the_owner_counts_and_a_url_link_it_replaces_does_not(self):
        self.gh["items"].append(pr(2, draft=True))
        self.set_urls(gh_url(2), in_second(gh_url(2)))
        self.assertEqual(self.ledger("link", in_second(gh_url(2)), self.TICKET).returncode, 0)
        self.assertEqual(self.ledger("none", gh_url(2)).returncode, 0)
        self.assertEqual(self.states(), {settle("pr-2"): "ready"}, "the ticket still names the PR")
        self.take(settle("pr-2"))
        self.claim()
        self.release()
        self.assert_one_job_until_answered(SECOND)

    def test_events_about_prs_in_both_are_one_job(self):
        self.set_urls()
        self.gh["items"] = [pr(2, draft=True, body=tracker_url(self.TICKET)),
                            in_second(pr(2, draft=True, body=tracker_url(self.TICKET)))]
        job = settle(f"ticket-{self.tid}")
        self.assertEqual(self.states(), {job: "ready"})
        self.take(job)
        self.assertEqual(set(self.claim()), {f"pr_link_missing:{self.tid}:{REPO}#2",
                                              f"pr_link_missing:{self.tid}:{SECOND}#2"})

    def test_an_event_about_one_pr_is_a_job_of_the_repository_of_all_of_them(self):
        self.set_urls(gh_url(2))
        self.gh["items"] = [pr(2, draft=True), in_second(pr(2, draft=True, body=tracker_url(self.TICKET)))]
        self.assertEqual(self.states(), {settle(f"ticket-{self.tid}"): "ready"})
        self.take(settle(f"ticket-{self.tid}"))
        self.assertEqual(set(self.claim()), {f"pr_link_missing:{self.tid}:{SECOND}#2"})

    def test_the_job_of_an_agent_at_work_stays_when_a_link_changes(self):
        first, second = pr(2, draft=True), in_second(pr(2, draft=True))
        with self.subTest("one of two that URLs make"):
            self.set_urls()
            first["body"] = second["body"] = tracker_url(self.TICKET)
            self.gh["items"] = [first, second]
            self.assert_stays_at_work(REPO, "none", first["url"])
        self.setUp()
        with self.subTest("the only one, which the owner made"):
            self.set_urls()
            self.assertEqual(self.ledger("link", second["url"], self.TICKET).returncode, 0)
            self.assert_stays_at_work(SECOND, "unlink", second["url"])
        self.setUp()
        with self.subTest("a new one, to an issue of the first repository"):
            self.gh["items"].append(issue(5))
            self.scan()
            self.edit("In review", OTHER)
            self.assert_stays_at_work(SECOND, "ai-link", gh_url(5, "issues"), self.TICKET, "same change")
            self.release()
            self.assertIn(settle(f"ticket-{self.tid}"), self.states(), "the next scan counts it")
        self.setUp()
        with self.subTest("one to an issue of the first repository, which had another ticket"):
            self.gh["items"].append(issue(5))
            self.tracker["tickets"].append(ticket(T2))
            self.assertEqual(self.ledger("link", gh_url(5, "issues"), T2).returncode, 0)
            self.scan()
            self.edit("In review", OTHER)
            self.assert_stays_at_work(SECOND, "link", gh_url(5, "issues"), self.TICKET)
            self.release()
            self.assertIn(settle(f"ticket-{self.tid}"), self.states(), "the next scan counts it")

    def test_the_job_of_an_agent_at_work_stays_when_a_link_is_recorded_again(self):
        link = {"type": "link", "item": f"{REPO}#5", "ticket": self.tid, "by": "owner"}
        path = os.path.join(self.home, "links.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps(link) + "\n")
        for decision in (("link", gh_url(5, "issues"), self.TICKET),
                         ("ai-link", gh_url(5, "issues"), self.TICKET, "same change"),
                         ("import", path)):
            with self.subTest(decision[0]):
                self.setUp()
                self.gh["items"].append(issue(5))
                self.assertEqual(self.ledger("ai-link", gh_url(5, "issues"), self.TICKET, "same change").returncode, 0)
                self.scan()
                self.edit("In review", OTHER)
                self.assert_stays_at_work(REPO, *decision)

    def test_a_question_stays_when_the_owner_confirms_its_ai_link_while_an_agent_works_on_another_case(self):
        self.set_urls()
        self.assertEqual(self.ledger("ai-link", in_second(gh_url(2)), self.TICKET, "same change").returncode, 0)
        self.take(*self.scan())
        self.claim()
        self.release()
        self.assert_one_job_until_answered(SECOND)
        self.gh["items"].append(issue(7))
        self.assertEqual(self.states()[settle("issue-7")], "ready")
        self.take(settle("issue-7"))
        self.claim()
        before = self.scan()
        self.assertEqual(before[settle(f"ticket-{self.tid}", SECOND)]["state"], "asking")
        time.sleep(1)  # decisions.json has the time of a link to the second
        self.assertEqual(self.ledger("link", in_second(gh_url(2)), self.TICKET).returncode, 0)
        self.assertEqual(self.scan(), before)

    def test_the_job_of_a_hook_stays_when_its_result_has_the_link_there_is(self):
        self.offer_note()
        self.gh["items"].append(issue(5))
        self.assertEqual(self.ledger("ai-link", gh_url(5, "issues"), self.TICKET, "same change").returncode, 0)
        self.take(*self.scan())
        self.claim()
        self.release()
        run = self.answer(self.assert_one_job_until_answered(REPO), "note")
        job = settle(f"ticket-{self.tid}")
        self.assertEqual(self.states(), {job: "ready"})
        self.take(job)
        self.claim()
        time.sleep(1)  # decisions.json has the time of a link to the second
        self.run_hook(run, ok=True, link={"item": gh_url(5, "issues"), "ticket": self.tid})
        self.assertEqual(self.states(), {job: "running"})

    def assert_stays_at_work(self, repo, *decision):
        job = settle(f"ticket-{self.tid}", repo)
        def of_ticket():
            return {jid: state for jid, state in self.states().items() if "/ticket-" in jid}
        self.assertEqual(of_ticket(), {job: "ready"})
        self.take(job)
        self.claim()
        time.sleep(1)  # decisions.json has the time of a link to the second
        self.assertEqual(self.ledger(*decision).returncode, 0)
        self.assertEqual(of_ticket(), {job: "running"})

    def offer_note(self):
        write_skills(self.home, "example-note")
        self.config["hooks"] = {"note": {"when": "answer", "kinds": ["status_mismatch"], "option": "Leave a note",
                                         "skill": "example-note"}}
        self.write_config()

    def test_a_hook_that_is_due_or_outdated_is_a_job_of_the_same_case(self):
        self.offer_note()
        job = settle(f"ticket-{self.tid}", SECOND)
        run = self.answer(self.assert_one_job_until_answered(SECOND), "note")
        self.assertEqual(self.states(), {job: "ready"})
        self.take(job)
        self.assertEqual(list(self.claim()), [f"hook_due:{run}"])
        self.release()

        self.edit("In progress", OTHER)
        self.assertEqual(self.states(), {})
        run = self.answer(self.assert_one_job_until_answered(SECOND), "note")
        self.edit("In progress", OTHER)
        self.assertEqual(self.states(), {job: "ready"})
        self.take(job)
        self.assertEqual(list(self.claim()), [f"hook_outdated:{run}"])

    def test_a_hook_after_a_write_is_a_job_of_the_same_case(self):
        write_skills(self.home, "example-tell")
        self.config["hooks"] = {"tell": {"when": "after_write", "kinds": ["status_mismatch"], "skill": "example-tell"}}
        self.write_config()
        self.gh["items"] = [in_second(pr(2, state="MERGED", merged_at=MERGED))]
        job = settle(f"ticket-{self.tid}", SECOND)
        self.assertEqual(self.states(), {job: "ready"})
        self.assertEqual(self.written(), [{"id": self.tid, "status": "Done"}])
        self.take(job)
        self.assertEqual([e["kind"] for e in self.claim().values()], ["hook_due"])


class TwoRepositoriesOtherTracker(TwoRepositories):
    """The same with a ticket id that is not Notion's."""

    TICKET = "eng-123"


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
