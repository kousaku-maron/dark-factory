"""What test-visit.sh checks with the built command about a station that the server calls for each box: the sample station,
which stands in for crazy-diamond, beside moody-blues, which is asked as all stations of today."""
import json
import os
import pathlib
import shutil
import subprocess
import time

import fake_world
from github_read_cases import HERE, Box, ago, check_run, pull

JOB = "crazy-diamond.fix/OWNER/my-app/pr-"
# Writes down each call, and then does what the file <command>.always says, and <command>.hook, once. That can change what the
# sample printed.
WRAPPER = """
import json, os, subprocess, sys
folder, command, said = os.environ["VISITS"], sys.argv[1], sys.stdin.read()
with open(f"{folder}/calls", "a") as calls:
    print(json.dumps([" ".join(sys.argv[1:]), json.loads(said)]), file=calls)
sample = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "sample.py"), *sys.argv[1:]], input=said, stdout=subprocess.PIPE, text=True)
out, code, hook = sample.stdout, sample.returncode, f"{folder}/{command}.hook"
if os.path.exists(f"{folder}/{command}.always"):
    with open(f"{folder}/{command}.always") as f:
        exec(f.read())
if os.path.exists(hook):
    os.rename(hook, hook + ".done")
    with open(hook + ".done") as f:
        exec(f.read())
print(out, end="")
sys.exit(code)
"""


def run_of(pr, run, *inputs, state=None, **changes):
    now = int(time.time())
    return {"id": f"{JOB}{pr}", "run": run, "station": "crazy-diamond", "bot": "bot:abc", "subject": {"repository": "OWNER/my-app", "pr": pr, "sha": f"sha{pr}"},
            "needs_worker": True, "pr_access": "changes", "handed_at_seconds": now, "started_at_seconds": now, "chat": None, "dispatch": None,
            "inputs": list(inputs), "tried": list(inputs), "failures": 0, "before": [], "state": state or {"working": {"heard_at_seconds": now}}, **changes}


def done(*inputs, notes=(), at_seconds=None):
    return {"done": {"at_seconds": at_seconds or int(time.time()), "inputs": list(inputs), "result": {"n": 1}, "notes": list(notes)}}


class StationBox(Box):
    """The box with the sample as crazy-diamond, and as sticky-fingers once the settings have it."""

    def setUp(self):
        super().setUp()
        bot = self.folder / "home/.orca/bots/a"
        (bot / "scripts/moody-blues").mkdir(parents=True)
        (bot / "bot.json").write_text('{"id": "abc"}')
        # A copy that can be run, because without one the command would find the real orca.
        shutil.copy(HERE / "fake_orca.py", self.folder / "bin/orca")
        (self.folder / "bin/orca").chmod(0o755)
        shutil.copy(HERE / "fake_station.py", bot / "scripts/moody-blues/jobs.py")
        shutil.copytree(os.environ["STATION_RELEASE"], self.folder / "home/.dark-factory/current")
        for scripts in (self.folder / "home/.dark-factory/current/stations").glob("*/scripts"):
            (scripts / "jobs.py").rename(scripts / "sample.py")
            (scripts / "jobs.py").write_text(WRAPPER)
        proc = self.folder / "proc"
        proc.mkdir()
        (proc / "meminfo").write_text("MemAvailable: 67108864 kB\n")
        (proc / "loadavg").write_text("0.10 0.10 0.10 1/100 100\n")
        self.env.update(VISITS=str(self.folder), PYTHONPATH=str(HERE), PYTHONDONTWRITEBYTECODE="1",
                        DARK_FACTORY_GATE_PROC=str(proc))
        self.memory = bot / "state/crazy-diamond"
        self.saved = self.memory / "owner/my-app/memory.json"
        self.work = self.box / "work.json"
        self.settings("")
        self.run_it("resume", "my-app")
        self.red(41, 42)

    def settings(self, own):
        (self.box / "config.yaml").write_text(
            f"repository: OWNER/my-app\nsource: github\nbot: bot:abc\nstations:\n  crazy-diamond: {{{own}}}\n  moody-blues:\n")

    def red(self, *numbers, **more):
        """These pull requests are open, and the check `test` failed on each. It started first on the last one."""
        self.write_world([pull(n) for n in numbers], [], {n: [check_run("test", n, startedAt=ago(hours=n))] for n in numbers}, **more)
        job = {"id": "verify-43", "action": "verify", "subject": {"repository": "OWNER/my-app", "pr": 43}, "state": "ready", "priority": 2,
               "needs_worker": True, "pr_access": "reads", "waits_for_owner": False}
        with fake_world.changing(self.world_path) as world:
            world.update(stations={"moody-blues": {"max_workers": 4, "jobs": [job]}}, items={}, orca_is_down=False)

    def record(self, *runs, questions=()):
        self.work.write_text(json.dumps({"runs": runs, "questions": list(questions)}))

    def recorded(self):
        work = json.loads(self.work.read_text())
        return [r["run"] for r in work["runs"]], [q["item"] for q in work["questions"]]

    def hook(self, command, code):
        (self.folder / f"{command}.hook").write_text(code)

    def visits(self, command=None):
        path = pathlib.Path(self.folder / "calls")
        calls = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [said for name, said in calls if name == command] if command else [name for name, _ in calls]

    def serve_until(self, done):
        with self.serving():
            self.wait_for(done)

    def rows(self):
        """{number of the PR: the rest of its line in the status}, in the order of the status."""
        lines = [line for line in self.run_it("status").splitlines() if " PR #" in line]
        return {int(line.split("PR #")[1].split()[0]): " ".join(line.split()) for line in lines}

    def assert_nothing_goes_out(self):
        p = subprocess.run([os.environ["DARK_FACTORY_BUILT"], "job", "next", "--bot", "bot:abc"], env=self.env, capture_output=True, text=True, check=False)
        self.assertEqual((p.returncode, p.stdout), (1, "No job may start now.\n"), p.stderr)

    def station(self):
        return json.loads((self.box / "jobs.json").read_text())["stations"][0]


class Visits(StationBox):
    def test_the_server_calls_it_and_its_jobs_are_in_the_order(self):
        self.serve_until(lambda: "publish" in self.visits() and json.loads((self.box / "jobs.json").read_text())["stations"][1]["read_at_seconds"])
        self.assertEqual(self.visits()[:3], ["settings", "scan", "publish"])
        scan, publish = self.visits("scan")[0], self.visits("publish")[0]
        self.assertEqual({k: scan[k] for k in ("box", "repository", "look", "settings", "memory", "outside", "work", "finished", "questions", "notes")}, {
            "box": "my-app", "repository": "OWNER/my-app", "look": False, "settings": {}, "memory": str(self.memory),
            "outside": {"github": {"path": str(self.file)}, "tickets": None}, "work": [], "finished": [], "questions": [], "notes": []})
        self.assertEqual(publish, {k: v for k, v in scan.items() if k not in ("look", "finished")})
        rows = self.rows()
        self.assertEqual(list(rows), [42, 41, 43])
        for place, (number, row) in enumerate(rows.items(), 1):
            self.assertRegex(row, rf"^{place} (crazy-diamond fix|moody-blues verify) PR #{number} next ")
        self.assertEqual([i["id"] for i in self.station()["jobs"][0]["inputs"]], ["ci:sha41:test"])

        # Its jobs are only shown, and the others go out as before.
        self.assertIn("in this order: /moody-blues\n", self.run_it("job", "next", "--bot", "bot:abc"))
        self.assertEqual([h["id"] for h in json.loads((self.box.parent.parent / "handed.json").read_text())], ["verify-43"])
        self.assertFalse(self.work.exists())

    def test_a_result_is_given_to_one_scan_and_goes(self):
        question = {"id": f"{JOB}41", "run": "r0", "bot": "bot:abc", "item": 88, "subject": {"pr": 41}, "inputs": ["ci:sha41:test"],
                    "is_open": True, "said": []}
        self.record(run_of(41, "r1", "ci:sha41:test", state=done("ci:sha41:test")), run_of(42, "r2", "ci:sha42:test"),
                    questions=[question, dict(question, id=f"{JOB}42", item=89)])
        with fake_world.changing(self.world_path) as world:
            world["items"] = {str(n): {"item": {"number": n, "title": "?", "status": "needs_you", "closedAt": None}, "events": [
                {"id": "e1", "kind": "made", "actor": {"kind": "bot"}, "data": None}]} for n in (88, 89)}
        self.serve_until(lambda: self.recorded()[0] == ["r2"] and self.visits("publish"))
        first = self.visits("scan")[0]
        self.assertEqual(first["finished"], [{"id": f"{JOB}41", "run": "r1", "state": "done", "inputs": ["ci:sha41:test"], "result": {"n": 1}}])
        self.assertEqual(first["work"], [{"id": f"{JOB}42", "run": "r2", "state": "working", "inputs": ["ci:sha42:test"]}])
        self.assertEqual([(q["item"], q["open"], q["events"]) for q in first["questions"]], [(88, True, []), (89, True, [])])
        rows = self.rows()
        self.assertEqual(list(rows), [43, 42])
        self.assertIn("running", rows[42])
        # Nobody has to answer item 88 any more, and it is open until a bot comes.
        self.assertEqual([(q["item"], q["inputs"]) for q in json.loads(self.work.read_text())["questions"]], [(88, []), (89, ["ci:sha41:test"])])
        self.assertIn("- Closed item 88, ", self.run_it("job", "next", "--bot", "bot:abc"))
        self.assertEqual(self.recorded(), (["r2"], [89]))

    def test_a_result_that_comes_while_it_scans_is_given_to_the_next_scan(self):
        self.record(run_of(41, "r1", "ci:sha41:test", state=done("ci:sha41:test")), run_of(42, "r2", "ci:sha42:test"))
        self.hook("scan", f"subprocess.run([{os.environ['DARK_FACTORY_BUILT']!r}, 'job', 'report', '{JOB}42', 'done', '--run', 'r2', "
                          "'--inputs', 'ci:sha42:test'], check=True)")
        self.serve_until(lambda: self.recorded() == ([], []))
        heard = [[r["run"] for r in said["finished"]] for said in self.visits("scan")]
        self.assertEqual(heard[:2], [["r1"], ["r2"]])
        self.assertEqual(list(self.rows()), [43])

    def test_a_scan_that_dies_after_it_wrote_its_memory_loses_nothing_and_counts_nothing_twice(self):
        self.record(run_of(41, "r1", "ci:sha41:test", state=done("ci:sha41:test")))
        before = self.work.read_bytes()
        self.hook("scan", "sys.exit('it died')")
        self.serve_until(lambda: (self.box / "jobs.json").exists() and self.station().get("failure"))
        self.assertEqual(self.work.read_bytes(), before)
        self.assertEqual(self.visits(), ["settings", "scan"])
        self.assertRegex(self.run_it("status"), r"- my-app: the jobs of crazy-diamond cannot be read: \S*/jobs.py scan ended with exit code 1: it died\.\n  Fix: ")
        self.serve_until(lambda: self.recorded() == ([], []))
        self.assertEqual([[r["run"] for r in said["finished"]] for said in self.visits("scan")][:2], [["r1"], ["r1"]])
        self.assertEqual(json.loads(self.saved.read_text())["pulls"]["41"]["rounds"], 1)
        self.assertEqual(list(self.rows()), [42, 43])

    def test_wrong_settings_stop_it_until_they_are_right(self):
        self.settings("only_suggestions: none")
        self.record(run_of(41, "r1", "ci:sha41:test", state=done("ci:sha41:test")))
        with self.serving():
            self.wait_for(lambda: (self.box / "jobs.json").exists() and self.station().get("failure"))
            self.assertEqual((self.visits(), self.recorded()), (["settings"], (["r1"], [])))
            self.assertRegex(self.run_it("status"), r"crazy-diamond cannot be read: its settings are wrong: only_suggestions: must be issue or fix, not \"none\"\.\n"
                                                    rf"  Fix: correct them in {self.box}/config.yaml")
            self.settings("only_suggestions: fix, max_workers: 2")
            self.wait_for(lambda: self.recorded() == ([], []))
        self.assertEqual((self.station()["failure"], self.station()["max_workers"]), (None, 2))

    def test_a_broken_record_keeps_every_station_off_the_pull_requests_until_it_can_be_read(self):
        with fake_world.changing(self.world_path) as world:
            world["stations"]["moody-blues"]["jobs"][0].update(id="merge-41", action="merge", subject={"repository": "OWNER/my-app", "pr": 41}, pr_access="changes")
        self.work.write_text("{")
        self.serve_until(lambda: (self.box / "jobs.json").exists() and json.loads((self.box / "jobs.json").read_text())["stations"][1]["read_at_seconds"])
        status = self.run_it("status")
        self.assertRegex(status, r"moody-blues +merge +PR #41 +waiting .* work\.json of the box my-app cannot be read, so another job may be at work on PR #41\n")
        self.assertRegex(status, r"- my-app: the jobs of crazy-diamond cannot be read: \S*/work\.json is broken")
        self.assert_nothing_goes_out()

        self.record(run_of(41, "r1", "ci:sha41:test"))
        self.assertRegex(self.run_it("status"), r"moody-blues +merge +PR #41 +waiting .* is at work on PR #41\n")
        self.assert_nothing_goes_out()
        self.record()
        self.assertIn("in this order: /moody-blues\n", self.run_it("job", "next", "--bot", "bot:abc"))

    def test_a_paused_box_only_looks(self):
        self.run_it("pause", "my-app")
        self.record(run_of(41, "r1", "ci:sha41:test", state=done("ci:sha41:test")))
        with self.serving():
            self.wait_for(lambda: (self.box / "jobs.json").exists() and self.station()["read_at_seconds"])
            self.assertEqual((self.visits(), self.visits("scan")[0]["look"]), (["settings", "scan"], True))
            self.assertEqual((self.recorded(), self.memory.exists()), ((["r1"], []), False))
            self.run_it("resume", "my-app")
            self.wait_for(lambda: self.recorded() == ([], []))
        self.assertFalse(self.visits("scan")[1]["look"])

    def test_publish_can_ask_for_one_more_scan(self):
        self.hook("publish", "out = '{\"again\": true}'")
        self.serve_until(lambda: len(self.visits("scan")) == 2)
        self.assertEqual(self.visits(), ["settings", "scan", "publish", "settings", "scan"])

    def test_a_publish_that_fails_shows_and_holds_up_no_job(self):
        self.hook("publish", "out, code = '{\"stop\": {\"why\": \"gh is not logged in\", \"fix\": \"run `gh auth login`\"}}', 1")
        self.serve_until(lambda: (self.box / "jobs.json").exists() and self.station().get("publish_failure"))
        self.assertIn("- my-app: crazy-diamond could not write to the outside: gh is not logged in.\n  Fix: run `gh auth login`", self.run_it("status"))
        self.assertIn(" next ", self.rows()[42])
        before = self.station()["asked_at_seconds"]
        self.serve_until(lambda: not self.station().get("publish_failure"))
        self.assertGreaterEqual(self.station()["asked_at_seconds"], before)

    def test_what_was_read_of_another_repository_is_not_used(self):
        self.red(41, fails=["viewer { login }"])
        self.file.parent.mkdir()
        self.file.write_text(json.dumps({"repository": "OWNER/old", "read_at": ago(), "viewer": "owner", "pulls": [], "issues": []}))
        with self.serving():
            self.wait_for(lambda: self.failed.exists() and (self.box / "jobs.json").exists())
            time.sleep(2)
        self.assertEqual(self.visits(), [])
        self.assertEqual(self.station()["asked_at_seconds"], 0)
