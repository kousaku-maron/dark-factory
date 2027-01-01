"""What test-visit.sh checks with the built command about telling the owner that a station which the server calls for each box
cannot work, and about having it take up again what it gave up."""
import json
import os
import pathlib
import signal
import subprocess
import time

import fake_world
from visit_cases import JOB, StationBox, run_of

STOP = "out, code = '{\"stop\": {\"why\": \"no login\", \"fix\": \"log in\"}}', 1"


class Outages(StationBox):
    def world(self):
        return json.loads(pathlib.Path(self.world_path).read_text())

    def rewrite(self, name, change):
        path = self.box / f"{name}.json"
        value = json.loads(path.read_text())
        change(value)
        path.write_text(json.dumps(value))

    def called(self, works=False):
        """A server that starts now calls the station, and it fails or gets through."""
        if (self.box / "jobs.json").exists():
            self.rewrite("jobs", lambda jobs: jobs["stations"][0].get("outage", {}).update(at_seconds=0))
        self.serve_until(lambda: self.visits() and (self.box / "jobs.json").exists()
                         and ("outage" not in self.station() if works else self.station().get("outage", {}).get("at_seconds")))

    def fails_for_five_minutes(self):
        self.called()
        self.rewrite("jobs", lambda jobs: jobs["stations"][0]["outage"].update(lasted_seconds=300, same_seconds=300))

    def next(self, *more):
        ran = subprocess.run([os.environ["DARK_FACTORY_BUILT"], "job", "next", "--bot", "bot:abc", *more], env=self.env, capture_output=True, text=True, check=False)
        self.assertIn(ran.returncode, (0, 1, -signal.SIGKILL), ran)
        return ran.stdout if ran.returncode == 0 else ""

    def told(self, item=1):
        return [e["data"]["text"] for e in self.world()["items"][str(item)]["events"] if e["kind"] == "commented"]

    def ten_minutes_later(self):
        self.rewrite("outages", lambda told: [t.update(tried_at_seconds=t["tried_at_seconds"] - 600) for t in told])

    def test_the_owner_hears_each_reason_once_until_it_works_again(self):
        self.settings("only_suggestions: none")
        self.called()
        self.assertIn("in this order: /moody-blues\n", self.next())
        self.assertEqual(self.world()["items"], {})
        self.fails_for_five_minutes()
        self.assertIn("to tell them about a station", self.next("--peek"))
        self.assertEqual(self.world()["items"], {})
        self.assertIn("- Told the owner on item 1 what is wrong with crazy-diamond of my-app.", self.next())
        item = self.world()["items"]["1"]["item"]
        self.assertEqual((item["title"], item["status"]), ("動けない持ち場: my-app の crazy-diamond", "needs-you"))
        self.assertIn("**理由**: its settings are wrong: only_suggestions: must be issue or fix, not \"none\"\n", self.told()[0])
        self.assertIn(f"**直し方**: correct them in {self.box}/config.yaml\n", self.told()[0])

        self.fails_for_five_minutes()
        self.assertEqual((self.next("--peek"), self.next(), len(self.told())), ("", "", 1))

        self.settings("only_suggestions: none, other: 1")
        self.called()
        self.assertEqual(self.next(), "")
        self.fails_for_five_minutes()
        self.assertIn("Told the owner on item 1", self.next())
        self.assertIn("other: there is no such item", self.told()[1])

        self.settings("")
        self.called(works=True)
        self.assertIn("Ended what the owner was told about crazy-diamond of my-app", self.next())
        self.assertIsNotNone(self.world()["items"]["1"]["item"]["closedAt"])
        self.assertEqual(self.next(), "")
        self.settings("only_suggestions: none")
        self.fails_for_five_minutes()
        self.assertIn("Told the owner on item 2", self.next())

    def test_failures_of_a_paused_box_that_went_away_do_not_add_up(self):
        self.run_it("pause", "my-app")
        for _ in range(2):
            self.settings("only_suggestions: none")
            self.called()
            self.settings("")
            self.serve_until(lambda: self.station()["failure"] is None)
        self.assertEqual(set(self.visits()), {"settings", "scan"})
        self.run_it("resume", "my-app")
        self.settings("only_suggestions: none")
        self.called()
        self.assertNotIn("Told the owner", self.next())
        self.assertEqual(self.world()["items"], {})
        self.fails_for_five_minutes()
        self.assertIn("Told the owner on item 1", self.next())

    def test_every_way_to_fail_is_told(self):
        ways = {"scan": {"no login\n": STOP, "jobs.py scan ended with exit code 1: it died\n": "sys.exit('it died')",
                         "what it prints is not a list of jobs": "out = '[]'", "did not end within 5 s\n": "import time; time.sleep(8)"},
                "publish": {"no login\n": STOP}}
        self.settings("timeout: 5s")
        for command, kinds in ways.items():
            for number, (why, code) in enumerate(kinds.items(), 1 if command == "scan" else 5):
                with self.subTest(command=command, why=why):
                    always = self.folder / f"{command}.always"
                    always.write_text(code)
                    self.fails_for_five_minutes()
                    said = self.next()
                    always.unlink()
                    self.assertIn(f"Told the owner on item {number} ", said)
                    self.assertNotIn("did not answer within", said)
                    self.assertIn(why, self.told(number)[0])
                    self.assertIn("仕事は続きます" if command == "publish" else "仕事は始まりません", self.told(number)[0])
                    self.called(works=True)
                    self.assertIn("Ended", self.next())

    def test_without_orca_the_jobs_still_go_out_and_it_is_told_later(self):
        self.settings("only_suggestions: none")
        self.fails_for_five_minutes()
        with fake_world.changing(self.world_path) as world:
            world["orca_is_down"] = True
        self.assertIn("in this order: /moody-blues\n", self.next())
        with fake_world.changing(self.world_path) as world:
            world["orca_is_down"] = False
        self.assertEqual(self.next(), "")
        for call in ("orca add", "orca set"):
            with fake_world.changing(self.world_path) as world:
                world["hooks"].append({"at": [call], "kill": True})
            self.ten_minutes_later()
            self.next()
        self.ten_minutes_later()
        self.assertIn("Told the owner on item 1", self.next())
        self.assertEqual((len(self.world()["items"]), len(self.told())), (1, 1))

    def test_retry_calls_the_installed_script_with_what_a_scan_gets(self):
        self.record(run_of(42, "r2", "ci:sha42:test"))
        self.serve_until(lambda: "publish" in self.visits() and self.station()["read_at_seconds"]
                         and json.loads((self.box / "jobs.json").read_text())["stations"][1]["read_at_seconds"])
        memory = json.loads(self.saved.read_text())
        memory["pulls"]["41"] = {"handled": [], "rounds": 3, "gave_up": 1, "told": None}
        self.saved.write_text(json.dumps(memory))
        stuck = {"id": f"{JOB}41", "subject": {"repository": "OWNER/my-app", "issue": 5}, "version": "1", "reason": "3 rounds"}
        self.rewrite("jobs", lambda jobs: jobs["stations"][0].update(stuck=[stuck]))
        given_up = {"station": "crazy-diamond", "bot": "bot:abc", "id": stuck["id"]}
        about = {"repository": "OWNER/my-app", "number": 5, "kind": "issue", "given_up": given_up, "version": "1", "title": "", "why": ["3 rounds"],
                 "choices": ["retry", "close", "leave"], "runs": []}
        looked = {"repository": "OWNER/my-app", "looked_at_seconds": int(time.time()), "watched": [{"stuck": about, "quiet_seconds": 3600}],
                  "decided": [], "over": [], "answered": []}
        (self.box / "stuck.json").write_text(json.dumps(looked))
        self.assertIn("Asked on item 1 about OWNER/my-app#5", self.next())
        with fake_world.changing(self.world_path) as world:
            fake_world.add_event(world, 1, "owner", "もう一度直させる")
        (self.box / "stuck.json").write_text(json.dumps({**looked, "answered": [{"item": 1, "choice": "retry"}]}))
        self.assertIn("Closed item 1 about OWNER/my-app#5", self.next())
        [given] = self.visits(f"retry {JOB}41")
        self.assertEqual({k: v for k, v in given.items() if k != "work"}, {k: v for k, v in self.visits("scan")[0].items() if k != "work"})
        self.assertEqual([w for w in given["work"] if w["id"] != f"{JOB}41"], [{"id": f"{JOB}42", "run": "r2", "state": "working", "inputs": ["ci:sha42:test"]}])
        self.assertIsNone(json.loads(self.saved.read_text())["pulls"]["41"]["gave_up"])
