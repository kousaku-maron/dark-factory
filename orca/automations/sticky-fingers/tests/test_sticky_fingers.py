"""The contract with dark-factory (orca/lib/station_jobs.py), the stops, and the precheck."""
import json
import os
import subprocess
import sys
import unittest

from bot_home import FOLDER, REPO, BotHome

sys.path.insert(0, os.path.join(FOLDER, "..", "..", "lib", "tests"))
import fake_items  # noqa: E402


class Station(BotHome):
    def files(self):
        return sorted(name for name in os.listdir(self.state) if name.endswith(".json")) if os.path.isdir(self.state) else []

    def test_look_writes_nothing_and_prints_the_same(self):
        self.configure(wait_minutes=10)
        self.pr(41)
        seen = self.jobs("--look")
        self.assertFalse(os.path.exists(self.state))
        self.assertEqual(self.jobs(), seen)

    def test_take_hands_out_only_what_can_start(self):
        self.pr(41)
        self.pr(42)
        self.pr(43, isDraft=True)
        self.jobs()
        ids = {j["subject"]["pr"]: j["id"] for j in self.scanned}
        for wrong in (ids[41].replace("41", "43"), "sticky-fingers.merge/" + ids[41].split("/", 1)[1]):
            r = self.run_script("jobs", "take", ids[41], wrong)
            self.assertEqual((r.returncode, self.files()), (3, ["ledger.json"]), r.stderr)
            self.assertIn("is no job any more", r.stderr)
        self.ok("jobs", "take", ids[41])
        with open(os.path.join(self.state, "pending.json"), encoding="utf-8") as f:
            self.assertEqual([j["pr"] for j in json.load(f)["jobs"]], [f"{REPO}#41"])
        self.assertEqual(self.jobs(), {"ask 41": "running", "ask 42": "blocked"})
        self.assertEqual(self.run_script("jobs", "take", ids[42]).returncode, 3)

    def test_the_jobs_of_a_dead_agent_come_back(self):
        self.pr(41)
        self.jobs()
        self.ok("jobs", "take", self.scanned[0]["id"])
        old = json.loads(self.ok("state", "claim"))["generated_at"]
        self.assertEqual(self.run_script("state", "claim").returncode, 1)
        self.assertEqual(self.jobs(), {"ask 41": "running"})
        self.hours_ago("processing.json", minutes=61)
        self.later()
        self.assertEqual(self.jobs(), {"ask 41": "ready"})
        self.ok("jobs", "take", self.scanned[0]["id"])
        path = os.path.join(self.state, "pending.json")
        with open(path, encoding="utf-8") as f:
            batch = json.load(f)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(dict(batch, generated_at="2030-01-01T00:00:00+00:00"), f)
        self.ok("state", "claim")
        self.assertEqual(self.run_script("state", "release", old).returncode, 1)
        self.ok("state", "release", "2030-01-01T00:00:00+00:00")

    def test_the_owner_hears_once_of_a_wrong_config(self):
        self.pr(41)
        self.configure(repositories=("no-slash",))
        self.assertEqual(self.jobs("--look"), {"tell -": "ready"})
        self.assertEqual(self.files(), [])
        self.assertEqual(self.jobs(), {"tell -": "ready"})
        self.assertEqual((self.scanned[0]["subject"], self.scanned[0]["priority"]), ({}, 0))
        self.assertIn("'no-slash' is not OWNER/REPO", self.scanned[0]["reason"])
        self.ok("jobs", "take", self.scanned[0]["id"])
        self.assertEqual(self.jobs(), {"tell -": "running"})
        self.assertEqual(self.run_script("state", "claim").returncode, 1)
        self.ok("state", "unreported-stop")
        with open(os.path.join(self.state, "stop.json"), encoding="utf-8") as f:
            since = json.load(f)["since"]
        self.assertEqual(self.run_script("state", "ack-stop", "another", "7").returncode, 1)
        self.ok("state", "ack-stop", since, "7")
        self.assertEqual(self.jobs(), {"tell -": "asking"})
        self.configure(wait_minutes=0)
        self.assertEqual(self.jobs(), {"ask 41": "ready"})
        self.assertEqual(self.files(), ["ledger.json"])

    def test_a_wrong_config_comes_back_once_a_day_until_it_is_fixed(self):
        self.configure(repositories=("no-slash",))
        self.assertEqual(self.jobs(), {"tell -": "ready"})
        stop = os.path.join(self.state, "stop.json")
        self.orca("add", "--title", "stopped", "--done-means", "it runs", "--link", stop)
        self.orca("set", 1, "--status", "needs-you", "--comment-file", "-", "--ask", "直りましたか？", "--option", "はい", text="x")
        with open(stop, encoding="utf-8") as f:
            self.ok("state", "ack-stop", json.load(f)["since"], "1")
        for day in (1, 2):
            fake_items.a_day_passes(self.state)
            self.assertEqual(self.jobs(), {"tell -": "ready"})
            self.ok("jobs", "take", self.scanned[0]["id"])
            self.assertEqual(self.jobs(), {"tell -": "running"})
            self.ok("state", "remind")
            self.ok("state", "remind")
            self.assertEqual(self.jobs(), {"tell -": "asking"})
            comments = [e["data"]["text"] for e in self.item(1)["events"] if e["kind"] == "commented"]
            self.assertEqual(len(comments), 1 + day)
            self.assertIn("'no-slash' is not OWNER/REPO", comments[-1])
        self.assertEqual(self.questions(), [(1, "直りましたか？")])
        fake_items.a_day_passes(self.state)
        self.configure(wait_minutes=0)
        self.assertEqual(self.jobs(), {})
        self.ok("state", "remind")
        self.assertEqual(len([e for e in self.item(1)["events"] if e["kind"] == "commented"]), 3)

    def test_a_missing_login_is_told_and_an_outage_fails_the_scan(self):
        self.set(fail={"gh read": "gh: To get started with GitHub CLI, please run:  gh auth login"})
        self.assertEqual(self.jobs(), {"tell -": "ready"})
        self.assertEqual(self.scanned[0]["subject"], {"repository": REPO})
        self.set(fail={"gh read": "gh: HTTP 502"})
        r = self.run_script("jobs", "scan")
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertIn("HTTP 502", r.stderr)

    def test_an_item_that_cannot_be_read_stops_nothing_else(self):
        self.pr(41)
        self.turn()
        self.pr(42)
        self.set(fail={"orca show": "no answer"})
        self.assertEqual(self.jobs(), {"ask 41": "asking", "ask 42": "ready"})

    def test_two_agents_do_not_act_at_once(self):
        self.pr(41)
        self.jobs()
        import fcntl
        with open(os.path.join(self.state, "outside.lock"), "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            self.assertEqual(self.act("ask", 41).returncode, 1)
        self.assertEqual(self.questions(), [])

    def test_the_automation_alone_starts_no_work(self):
        self.pr(41)
        command = os.path.join(FOLDER, "scripts", "automation-precheck.sh")
        r = subprocess.run([command, self.home], capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("dark-factory starts the work", r.stdout)
        self.assertFalse(os.path.exists(self.state))
        self.configure(wait_minutes="soon")
        r = self.run_script("precheck")
        self.assertEqual(r.returncode, 10)
        self.assertIn("wait_minutes: must be a whole number of 0 or more, not soon", r.stderr)

    def test_a_text_that_cannot_be_used(self):
        self.pr(41)
        with open(self.text, "w", encoding="utf-8") as f:
            json.dump({"changes": "x", "before": " ", "after": "y", "notes": "z" * 601}, f)
        r = self.act("ask", 41)
        self.assertEqual(r.returncode, 2)
        self.assertIn("before, notes must be a text of 1 to 600 characters", r.stderr)


if __name__ == "__main__":
    unittest.main()
