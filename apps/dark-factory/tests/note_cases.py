"""What test-visit.sh checks with the built command about the notes that a job leaves for the stations that are called for
each box."""
import json
import time

import fake_world
from github_read_cases import ago, pull
from visit_cases import JOB, StationBox, done, run_of

BLOCKS, CLEAN = {"findings": [{"severity": "blocking"}]}, {"findings": []}


def kept(pr, data, repository="OWNER/my-app", at_seconds=1798787000):
    return {"repository": repository, "pr": pr, "sha": f"sha{pr}", "kind": "verification", "at_seconds": at_seconds, "data": data}


class Notes(StationBox):
    def setUp(self):
        super().setUp()
        self.notes = self.box / "notes.json"

    def told(self, command="scan", station="crazy-diamond"):
        return [[(n["pr"], n["data"]) for n in said["notes"]] for said in self.visits(command) if said["memory"].endswith(station)]

    def kept_now(self):
        return [(n["repository"], n["pr"], n["data"]) for n in json.loads(self.notes.read_text())] if self.notes.exists() else []

    def note_run(self, pr, run, data, **more):
        return run_of(pr, run, "i", state=done("i", notes=[{"kind": "verification", "data": data}], **more))

    def asked(self):
        return [call[len("state of "):] for call in self.calls() if call.startswith("state of ")]

    def test_a_note_reaches_every_station_that_is_called_for_each_box(self):
        (self.box / "config.yaml").write_text("repository: OWNER/my-app\nsource: github\nbot: bot:abc\nstations:\n  crazy-diamond:\n  sticky-fingers:\n")
        self.record(run_of(41, "r1", "i"))
        (self.folder / "note.json").write_text(json.dumps(BLOCKS))
        with self.serving():
            self.wait_for(lambda: self.told() and self.told(station="sticky-fingers"))
            self.assertEqual((self.told()[0], self.told(station="sticky-fingers")[0]), ([], []))
            self.run_it("job", "report", f"{JOB}41", "done", "--run", "r1", "--inputs", "i", "--note", f"verification={self.folder}/note.json")
            self.wait_for(lambda: self.recorded() == ([], []) and all(
                [(41, BLOCKS)] in self.told(station=s) for s in ("crazy-diamond", "sticky-fingers")))
        scan = next(said for said in self.visits("scan") if said["notes"])
        self.assertEqual({k: v for k, v in scan["notes"][0].items() if k != "at"}, {"kind": "verification", "pr": 41, "sha": "sha41", "data": BLOCKS})
        self.assertRegex(scan["notes"][0]["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

        before = len(self.told())
        self.serve_until(lambda: len(self.told()) > before and self.told("publish")[-1:] == [[(41, BLOCKS)]])
        self.assertEqual(self.told()[-1], [(41, BLOCKS)])
        jobs = {j["subject"]["pr"]: [i["kind"] for i in j["inputs"]] for j in self.station()["jobs"]}
        self.assertEqual(jobs, {41: ["ci_failed", "verification"], 42: ["ci_failed"]})

    def test_a_scan_that_dies_loses_no_note(self):
        self.record(self.note_run(41, "r1", BLOCKS))
        before = self.work.read_bytes()
        self.hook("scan", "sys.exit('it died')")
        self.serve_until(lambda: (self.box / "jobs.json").exists() and self.station().get("failure"))
        self.assertEqual((self.work.read_bytes(), self.kept_now()), (before, []))
        self.serve_until(lambda: self.recorded() == ([], []))
        self.assertEqual(self.told()[:2], [[(41, BLOCKS)]] * 2)
        self.assertEqual(self.kept_now(), [("OWNER/my-app", 41, BLOCKS)])

    def test_a_server_that_dies_between_the_two_writes_loses_no_note_and_tells_none_twice(self):
        now = int(time.time())
        self.record(self.note_run(41, "r1", BLOCKS, at_seconds=now))
        self.notes.write_text(json.dumps([kept(41, BLOCKS, at_seconds=now)]))
        self.serve_until(lambda: self.recorded() == ([], []) and self.told("publish"))
        self.assertEqual([r["run"] for r in self.visits("scan")[0]["finished"]], ["r1"])
        self.assertEqual((self.told()[0], self.told("publish")[0], self.kept_now()),
                         ([(41, BLOCKS)], [(41, BLOCKS)], [("OWNER/my-app", 41, BLOCKS)]))

    def test_the_newer_note_takes_the_place_of_the_older_one(self):
        self.notes.write_text(json.dumps([kept(41, CLEAN), kept(42, CLEAN)]))
        self.record(self.note_run(41, "r1", BLOCKS))
        self.serve_until(lambda: self.recorded() == ([], []))
        self.assertEqual(self.told()[0], [(41, BLOCKS), (42, CLEAN)])
        self.assertEqual(self.kept_now(), [("OWNER/my-app", 41, BLOCKS), ("OWNER/my-app", 42, CLEAN)])

    def test_a_broken_file_stops_the_station_and_takes_nothing_out_of_the_record(self):
        self.notes.write_text("{")
        self.record(self.note_run(41, "r1", BLOCKS))
        before = self.work.read_bytes()
        self.serve_until(lambda: (self.box / "jobs.json").exists() and self.station().get("failure"))
        self.assertEqual((self.work.read_bytes(), self.visits()), (before, []))
        self.assertRegex(self.run_it("status"), r"the jobs of crazy-diamond cannot be read: \S*/notes\.json is broken, .*\n  Fix: delete the file")
        self.notes.unlink()
        self.serve_until(lambda: self.recorded() == ([], []))
        self.assertEqual(self.kept_now(), [("OWNER/my-app", 41, BLOCKS)])

    def test_the_notes_of_a_pull_request_go_when_github_says_that_it_is_closed(self):
        self.write_world([pull(41), pull(42, "MERGED", updatedAt=ago(hours=1))], [])
        self.read_once()
        with fake_world.changing(self.world_path) as world:
            world["state_of"] = {"owner/my-app#78": "OPEN", "owner/my-app#77": "MERGED", "owner/old#41": "CLOSED"}
        self.notes.write_text(json.dumps([*(kept(n, CLEAN) for n in (41, 42, 79, 78, 77)), kept(41, CLEAN, "OWNER/old")]))
        self.run_it("pause", "my-app")
        before = len(self.visits("scan"))
        self.serve_until(lambda: len(self.visits("scan")) > before)
        time.sleep(1)
        self.assertEqual((self.asked(), len(self.kept_now())), ([], 6))

        self.run_it("resume", "my-app")
        self.serve_until(lambda: len(self.kept_now()) != 6)
        self.assertEqual(self.kept_now(), [("OWNER/my-app", n, CLEAN) for n in (41, 42, 79, 78)])
        self.assertEqual(self.asked(), ["owner/my-app#79", "owner/my-app#78", "owner/my-app#77", "owner/old#41"])
        self.assertIn("whether the notes of my-app about PR #79 of owner/my-app can go: gh: ", (self.folder / "log").read_text())

    def test_nothing_is_asked_about_the_notes_before_github_was_read(self):
        self.red(41, fails=["viewer { login }"])
        self.notes.write_text(json.dumps([kept(77, CLEAN)]))
        with self.serving():
            self.wait_for(self.failed.exists)
            time.sleep(2)
        self.assertEqual((self.asked(), len(self.kept_now())), ([], 1))
