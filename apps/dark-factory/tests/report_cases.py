"""What test-stuck.sh checks with the built command about the reports of the bots. No server runs."""
import json
import os
import shutil
import tempfile
import time
import unittest

from stuck_cases import Factory, job, read, write

INPUTS = ["ci:1", "comment:2"]


def run_of(**changes):
    return {"id": "fix-7", "run": "aaaaaaaaaaaa", "station": "moody-blues", "bot": "bot:abc",
            "subject": {"repository": "OWNER/my-app", "pr": 7, "sha": "1e85841"}, "needs_worker": True, "pr_access": "changes",
            "handed_at_seconds": int(time.time()), "started_at_seconds": None, "chat": None, "dispatch": None,
            "inputs": ["ci:1"], "tried": ["ci:1"], "failures": 0, "before": [], "state": "handed", **changes}


class Reports(unittest.TestCase):
    def factory(self, *runs):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        f = Factory(folder)
        f.env["ORCA_AGENT_SESSION_ID"] = "chat-1"
        f.work = f"{f.box}/work.json"
        write(f.work, json.dumps({"runs": list(runs) or [run_of()], "questions": []}))
        return f

    def report(self, f, code, state, *more, run="aaaaaaaaaaaa", job_id="fix-7"):
        ran = f.run("job", "report", job_id, state, "--run", run, *more)
        self.assertEqual(ran.returncode, code, ran)
        return ran.stderr

    def assert_unchanged(self, f, code, *args, **more):
        """The report gets this code, and the file keeps its bytes."""
        before = bytes_of(f.work)
        said = self.report(f, code, *args, **more)
        self.assertEqual(bytes_of(f.work), before)
        return said

    def test_each_state_is_recorded_for_the_commands_after_it(self):
        f = self.factory()
        self.report(f, 0, "started", "--dispatch", "ctx_1")
        del f.env["ORCA_AGENT_SESSION_ID"]
        self.report(f, 0, "working", "--inputs", "comment:2")
        run = f.file("work")["runs"][0]
        self.assertEqual((list(run["state"]), run["chat"], run["dispatch"], run["inputs"]), (["working"], "chat-1", "ctx_1", INPUTS))
        for name, value in {"result": {"verdict": "ok", "n": 1.50}, "note": [None, "é"]}.items():
            write(f"{f.folder}/{name}.json", json.dumps(value))
        self.report(f, 0, "done", "--inputs", ",".join(INPUTS), "--result", f"{f.folder}/result.json",
                    "--note", f"verification={f.folder}/note.json")
        done = f.file("work")["runs"][0]["state"]["done"]
        self.assertEqual((done["inputs"], done["result"], done["notes"]),
                         (INPUTS, {"verdict": "ok", "n": 1.5}, [{"kind": "verification", "data": [None, "é"]}]))
        self.assert_unchanged(f, 0, "done", "--inputs", "ci:1")
        said = self.assert_unchanged(f, 3, "failed", "--why", "x")
        self.assertIn("this run is done", said)
        self.assertIn("stop", said)
        self.assertEqual(len(said.splitlines()), 1)

        f = self.factory()
        self.report(f, 0, "failed", "--why", "no room")
        self.assertEqual(f.file("work")["runs"][0]["state"]["failed"]["why"], "no room")
        f = self.factory()
        self.report(f, 0, "asking", "--item", "88", "--inputs", "ci:1")
        self.assertEqual((f.file("work")["runs"], f.file("work")["questions"][0]["item"]), ([], 88))

    def test_a_note_about_no_commit_is_refused(self):
        for subject in ({"repository": "OWNER/my-app", "pr": 7}, {"repository": "OWNER/my-app", "issue": 7}):
            f = self.factory(run_of(subject=subject))
            write(f"{f.folder}/note.json", "{}")
            note = ["--note", f"verification={f.folder}/note.json"]
            self.assertIn("nothing was recorded, because a note is about a commit", self.assert_unchanged(f, 1, "done", "--inputs", "ci:1", *note))
            self.assert_unchanged(f, 3, "done", "--inputs", "ci:1", *note, run="cccccccccccc")
            self.report(f, 0, "done", "--inputs", "ci:1")

    def test_an_old_run_is_told_to_stop(self):
        f = self.factory(run_of(run="bbbbbbbbbbbb", before=[{"run": "aaaaaaaaaaaa", "ended": "lost", "why": "x"}]))
        self.assertIn("bbbbbbbbbbbb", self.assert_unchanged(f, 3, "working"))
        self.assert_unchanged(f, 3, "working", run="cccccccccccc")

    def test_a_lost_run_is_told_to_stop_when_another_job_got_its_pull_request(self):
        f = self.factory(run_of(state={"lost": {"at_seconds": 1, "why": "x"}}), run_of(id="reply-7", run="bbbbbbbbbbbb"))
        self.assertIn("reply-7", self.assert_unchanged(f, 3, "working"))
        self.report(f, 0, "done", "--inputs", "ci:1")

    def test_what_cannot_be_recorded_is_no_reason_to_stop(self):
        f = self.factory()
        write(f"{f.folder}/broken.json", "{} x")
        # Blood can read it, but not once it is some levels deeper in work.json.
        write(f"{f.folder}/deep.json", "[" * 127 + "]" * 127)
        with open(f"{f.folder}/binary.json", "wb") as file:
            file.write(b'"\xff"')
        for name in ("missing", "broken", "deep", "binary"):
            self.assertIn(f"{name}.json", self.assert_unchanged(f, 1, "done", "--inputs", "ci:1", "--result", f"{f.folder}/{name}.json"))
        for args in (["done"], ["paused"], ["working", "--loud", "x"]):
            self.assert_unchanged(f, 2, *args)

    def test_a_broken_file_hides_no_run_of_another_box_and_is_no_reason_to_stop(self):
        f = self.factory()
        other = f"{f.folder}/dark-factory/factories/a-broken-one"
        os.makedirs(other)
        write(f"{other}/work.json", "{")
        self.assertIn("a-broken-one/work.json is broken", self.assert_unchanged(f, 1, "working", run="cccccccccccc"))
        self.report(f, 0, "working")

    def test_show_prints_what_is_known_and_writes_nothing(self):
        f = self.factory(run_of(handed_at_seconds=int(time.time()) - 15 * 60), run_of(id="fix-8", run="bbbbbbbbbbbb"))
        before = bytes_of(f.work)
        shown = json.loads(f.run("job", "show", "fix-7").stdout)
        self.assertEqual([(box["box"], [r["run"] for r in box["runs"]], box["questions"]) for box in shown], [("my-app", ["aaaaaaaaaaaa"], [])])
        self.assertIn("lost", shown[0]["runs"][0]["state"])
        self.assertEqual(bytes_of(f.work), before)
        ran = f.run("job", "show", "fix-9")
        self.assertEqual((ran.returncode, ran.stdout), (1, ""))
        self.assertIn("fix-9", ran.stderr)

    def test_job_next_hands_out_as_before(self):
        f = self.factory()
        os.remove(f.work)
        with f.change() as world:
            world["stations"]["moody-blues"]["jobs"] = [job(7)]
        f.ask_stations()
        self.assertIn("/moody-blues", f.next())
        self.assertFalse(os.path.exists(f.work))
        self.assertEqual([(h["id"], h["phase"]) for h in read(f"{f.folder}/dark-factory/handed.json")], [("fix-7", "taken")])


def bytes_of(path):
    with open(path, "rb") as file:
        return file.read()
