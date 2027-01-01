"""What test-visit.sh checks with the built command about `job next` and `job report` for a station that the server calls for
each box, from the first hand-out until its next `scan` gets the result."""
import json
import os
import pathlib
import signal
import subprocess
import time

import fake_world
from github_read_cases import ago, check_run, pull
from visit_cases import JOB, StationBox

QUARTER = 15 * 60


class Handouts(StationBox):
    def setUp(self):
        super().setUp()
        for name in ("ORCA_AGENT_SESSION_ID", "DARK_FACTORY_GATE"):  # the second one is set when the tests waited for their turn
            self.env.pop(name, None)
        self.handed = self.box.parent.parent / "handed.json"

    def scanned(self):
        """Until both stations answered a server that starts now."""
        at, before = int(time.time()), self.visits().count("publish")
        self.serve_until(lambda: self.visits().count("publish") > before and all(
            s["asked_at_seconds"] >= at and s["read_at_seconds"] for s in json.loads((self.box / "jobs.json").read_text())["stations"]))

    def without_old_jobs(self):
        with fake_world.changing(self.world_path) as world:
            world["stations"]["moody-blues"]["jobs"] = []

    def next(self, *more, code=0, **env):
        ran = subprocess.run([os.environ["DARK_FACTORY_BUILT"], "job", "next", "--bot", "bot:abc", *more], env={**self.env, **env}, capture_output=True, text=True, check=False)
        self.assertEqual(ran.returncode, code, ran)
        return ran.stdout

    def given(self, **env):
        return json.loads(self.next(**env).splitlines()[-1])

    def report(self, job, state, *more, code=0, **env):
        ran = subprocess.run([os.environ["DARK_FACTORY_BUILT"], "job", "report", job["id"], state, "--run", job["run"], *more], env={**self.env, **env}, capture_output=True, text=True, check=False)
        self.assertEqual(ran.returncode, code, ran)

    def runs(self):
        return json.loads(self.work.read_text())["runs"]

    def later(self, seconds):
        work = json.loads(self.work.read_text())
        for r in work["runs"]:
            r["handed_at_seconds"] -= seconds
            for state in r["state"].values() if isinstance(r["state"], dict) else ():
                for name in state.keys() & {"at_seconds", "heard_at_seconds"}:
                    state[name] -= seconds
        self.work.write_text(json.dumps(work))
        ended = {r["run"] for r in work["runs"] if "failed" in r["state"] or (r["state"] == "handed" and r["handed_at_seconds"] <= time.time() - QUARTER)}
        # None of these jobs goes out before the server looked in Orca for a question of its last run.
        self.serve_until(lambda: {r["run"] for r in self.runs() if r["left_no_question"]} >= ended)

    def assert_nothing(self):
        self.assertEqual(self.next(code=1), "No job may start now.\n")

    def test_from_the_hand_out_to_the_next_scan(self):
        self.scanned()
        before = self.next("--peek")
        self.assertEqual(before, f"Run these skills one at a time, in this order: /moody-blues\nThese jobs may start now: {JOB}42, {JOB}41\n")
        self.assertFalse(self.work.exists() or json.loads(self.handed.read_text()))

        text = self.next()
        lines = text.splitlines()
        self.assertEqual(lines[0], "Run these skills one at a time, in this order: /moody-blues")
        self.assertEqual([h["id"] for h in json.loads(self.handed.read_text())], ["verify-43"])
        said = json.loads(lines[-1])
        first, second = said["jobs"]
        self.assertEqual(said["more"], [])
        self.assertEqual(first, {
            "id": f"{JOB}42", "run": first["run"], "box": "my-app", "action": "fix",
            "subject": {"repository": "OWNER/my-app", "pr": 42, "sha": "sha42", "issue": None, "ticket": None},
            "skill": str(self.folder / "home/.dark-factory/current/stations/crazy-diamond/skills/crazy-diamond/SKILL.md"),
            "link": f"{self.work}#{first['run']}", "needs_worker": True,
            "inputs": [{"id": "ci:sha42:test", "kind": "ci_failed", "data": {"check": "test"}}], "before": []})
        self.assertRegex(first["run"], r"^[0-9a-f]{12}$")
        self.assertEqual((second["id"], second["run"] != first["run"]), (f"{JOB}41", True))
        for words in ("always add that item with `--link '<link>'`", "`<folder of its box>/work.json#<run>`", "ends with exit code 3", "write, push, and answer nothing more for it, and stop"):
            self.assertIn(words, text)
        self.assert_nothing()
        self.assertRegex(self.rows()[42], r" running .* handed to bot:abc, not started yet$")
        self.assertEqual([json.loads(line)["id"] for line in (self.box / "log.jsonl").read_text().splitlines()], ["verify-43", first["id"], second["id"]])

        self.report(first, "started", "--dispatch", "ctx_1")
        self.report(first, "done", "--inputs", "ci:sha42:test")
        self.report(first, "working", code=3)
        self.assert_nothing()
        self.serve_until(lambda: [r["run"] for r in self.runs()] == [second["run"]])
        heard = [r for said in self.visits("scan") for r in said["finished"]]
        self.assertEqual(heard[0], {"id": first["id"], "run": first["run"], "state": "done", "inputs": ["ci:sha42:test"], "result": None})
        self.assertEqual(list(self.rows()), [41, 43])

    def test_new_inputs_of_a_job_at_work_come_until_they_are_taken(self):
        self.without_old_jobs()
        self.scanned()
        first, second = self.given()["jobs"]
        self.report(first, "started", "--dispatch", "ctx_1")
        self.report(second, "started", ORCA_AGENT_SESSION_ID="chat-1")
        self.write_world([pull(n) for n in (41, 42)], [], {n: [check_run(name, n, startedAt=ago(hours=n)) for name in ("test", "lint")] for n in (41, 42)})
        with fake_world.changing(self.world_path) as world:
            world.update(stations={"moody-blues": {"max_workers": 4, "jobs": []}}, items={}, orca_is_down=False)
        self.serve_until(lambda: len(self.station()["jobs"][0]["inputs"]) == 2)

        self.assertEqual(self.next("--peek"), f"There are new inputs for these jobs at work: {first['id']}\n")
        text = self.next()
        self.assertIn("job report <id> working --run <run> --inputs <id,...>`, or they come again", text)
        lint = [{"id": "ci:sha42:lint", "kind": "ci_failed", "data": {"check": "lint"}}]
        new = {"jobs": [], "more": [{"id": first["id"], "run": first["run"], "dispatch": "ctx_1", "inputs": lint}]}
        self.assertEqual(json.loads(text.splitlines()[-1]), new)
        self.assertEqual(self.given(), new)
        self.report(first, "working", "--inputs", "ci:sha42:lint")
        self.assert_nothing()
        [own] = self.given(ORCA_AGENT_SESSION_ID="chat-1")["more"]
        self.assertEqual((own["id"], own["dispatch"], [i["id"] for i in own["inputs"]]), (second["id"], None, ["ci:sha41:lint"]))

    def test_a_job_that_failed_or_was_asked_about(self):
        self.without_old_jobs()
        self.scanned()
        first, second = self.given()["jobs"]
        self.report(first, "failed", "--why", "no disk")
        with fake_world.changing(self.world_path) as world:
            world["items"]["88"] = {"item": {"number": 88, "title": "?", "status": "needs_you", "closedAt": None, "links": [second["link"]]}, "events": [
                {"id": "e1", "kind": "made", "actor": {"kind": "bot"}, "data": None}]}
        self.report(second, "asking", "--item", "88", "--inputs", "ci:sha41:test")
        self.assert_nothing()
        self.later(600)
        [again] = self.given()["jobs"]
        self.assertEqual((again["id"], again["run"] != first["run"]), (first["id"], True))
        self.assertEqual(again["before"], [{"run": first["run"], "ended": "failed", "why": "no disk", "dispatch": None, "result": None}])
        self.report(first, "working", code=3)

    def test_a_command_that_dies_loses_no_job_and_gives_none_to_two(self):
        with fake_world.changing(self.world_path) as world:
            world["hooks"] = [{"at": ["moody-blues take"], "kill": True}]
        self.scanned()
        self.next(code=-signal.SIGKILL)
        self.assertFalse(self.work.exists())
        self.without_old_jobs()

        # It dies with the jobs in the record, before the bot hears of them.
        with open("/dev/full", "w") as full:
            ran = subprocess.run([os.environ["DARK_FACTORY_BUILT"], "job", "next", "--bot", "bot:abc"], env=self.env, stdout=full, stderr=subprocess.PIPE, text=True, check=False)
        self.assertEqual(ran.returncode, 1, ran.stderr)
        unheard = {r["id"]: r["run"] for r in self.runs()}
        self.assertEqual(list(unheard), [f"{JOB}42", f"{JOB}41"])
        self.assert_nothing()
        self.later(QUARTER)
        jobs = self.given()["jobs"]
        self.assertEqual({j["id"]: [b["run"] for b in j["before"]] for j in jobs}, {i: [run] for i, run in unheard.items()})
        self.assertEqual({j["before"][0]["ended"] for j in jobs}, {"lost"})

    def test_two_at_once_get_each_job_once(self):
        self.without_old_jobs()
        self.scanned()
        asked = [subprocess.Popen([os.environ["DARK_FACTORY_BUILT"], "job", "next", "--bot", "bot:abc"], env=self.env, stdout=subprocess.PIPE, text=True) for _ in range(4)]
        said = [p.communicate()[0] for p in asked]
        self.assertEqual(sorted(p.returncode for p in asked), [0, 1, 1, 1])
        [text] = [s for s in said if s != "No job may start now.\n"]
        self.assertEqual(len(json.loads(text.splitlines()[-1])["jobs"]), 2)

    def test_one_job_on_a_pull_request_also_beside_a_station_of_the_other_kind(self):
        with fake_world.changing(self.world_path) as world:
            world["stations"]["moody-blues"]["jobs"][0].update(id="merge-42", action="merge", subject={"repository": "OWNER/my-app", "pr": 42}, pr_access="changes")
        self.scanned()
        [job, other] = self.given()["jobs"]
        self.assertEqual((job["id"], other["id"], json.loads(self.handed.read_text())), (f"{JOB}42", f"{JOB}41", []))
        self.report(job, "started")
        self.assert_nothing()
        self.report(job, "failed", "--why", "x")
        self.assertEqual(self.next(), "Run these skills one at a time, in this order: /moody-blues\n")
        self.later(600)
        self.assert_nothing()

    def test_a_lost_run_does_not_come_back_beside_a_station_of_the_other_kind(self):
        self.without_old_jobs()
        self.scanned()
        job = self.given()["jobs"][0]
        self.later(QUARTER)
        merge = {"id": "merge-42", "action": "merge", "subject": {"repository": "OWNER/my-app", "pr": 42}, "state": "ready", "priority": 0,
                 "needs_worker": False, "pr_access": "changes", "waits_for_owner": False}
        with fake_world.changing(self.world_path) as world:
            world["stations"]["moody-blues"]["jobs"] = [merge]
        self.scanned()
        self.assertIn("/moody-blues\n", self.next())
        self.assertEqual([h["id"] for h in json.loads(self.handed.read_text())], ["merge-42"])
        self.report(job, "started", code=3)
        self.report(job, "working", code=3)

    def test_the_most_workers_and_the_room_on_the_pc(self):
        self.without_old_jobs()
        self.settings("max_workers: 1")
        self.scanned()
        [job] = self.given()["jobs"]
        self.assertIn("crazy-diamond has 1 of 1 workers", self.rows()[41])
        self.assert_nothing()
        self.settings("")
        self.scanned()

        gigabytes = pathlib.Path(self.env["DARK_FACTORY_GATE_PROC"]) / "meminfo"
        gigabytes.write_text(f"MemAvailable: {5 * 1024 * 1024} kB\n")
        self.assert_nothing()
        self.report(job, "started")
        self.assert_nothing()
        # By now the memory of its worker is no longer in what is free.
        work = json.loads(self.work.read_text())
        work["runs"][0]["started_at_seconds"] -= 120
        self.work.write_text(json.dumps(work))
        self.assertEqual([j["id"] for j in self.given()["jobs"]], [f"{JOB}41"])

    def test_a_record_that_cannot_be_written_keeps_no_other_job_back(self):
        self.scanned()
        self.box.chmod(0o500)
        self.addCleanup(self.box.chmod, 0o700)
        self.assertEqual(self.next(), "Run these skills one at a time, in this order: /moody-blues\n")
        self.box.chmod(0o700)
        self.assertEqual(len(self.given()["jobs"]), 2)
