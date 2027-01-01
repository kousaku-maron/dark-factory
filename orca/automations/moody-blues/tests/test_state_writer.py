"""What two commands of moody-blues save when they run at the same time, and what one does when it cannot get the lock.

orca/lib/tests/races.py runs the real scripts in an order that is the same in every run.
"""
import contextlib
import fcntl
import io
import json
import os
import sys
import time
import unittest
from unittest import mock

from test_moody_blues import HERE, REPO, SCRIPTS, SHA1, SHA2, make_artifact, make_finding, make_past, pr_node
from test_refusals import CONFIG, INTERROGATE, KEY, ScriptCase
import precheck
import state as state_command
import state_files
import state_writer

sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "lib", "tests"))
import races

LONG_AGO = "2026-01-01T00:00:00+00:00"


class RaceCase(ScriptCase):
    def setUp(self):
        super().setUp()
        self.write_config(CONFIG + INTERROGATE)
        self.seed_seen()
        self.github(pr_node(1))

    def save(self, name, data, *, minutes_old=0):
        path = self.write_state(name, json.dumps(data))
        then = time.time() - minutes_old * 60
        os.utime(path, (then, then))

    def saved(self, name):
        path = os.path.join(self.home, "state", "moody-blues", name)
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def race(self, first, file, second):
        """Runs second while first is about to write the file. Returns the exit code of each."""
        def command(script, *args):
            stdin = [{"stdin": args[-1]}] if args[:1] == ("write-artifact",) else []
            return [os.path.join(SCRIPTS, script), "--home", self.home, *args[:len(args) - len(stdin)], *stdin]

        env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ["PATH"], FAKE_GH_FIXTURE=self.fixture,
                   FAKE_GH_LOG=self.log, ORCA_BOTS_ROOT=self.bots_root.name)
        return tuple(p.returncode for p in races.race(self, command(*first), file, command(*second), env=env))


def stop(message, **more):
    return {"code": 12, "kind": "api", "message": message, "since": LONG_AGO, "reported": False, **more}


class Races(RaceCase):
    def test_ack_stop_does_not_overwrite_the_next_stop(self):
        self.save("stop.json", stop("the old stop"))
        self.github(fail={"exit": 1, "stderr": "the new stop"})
        self.race(("state.py", "ack-stop", LONG_AGO, "7"), "stop.json", ("precheck.py",))
        found = self.saved("stop.json")
        self.assertEqual((found["message"], found["reported"]), ("gh exited 1: the new stop", False))

    def test_a_precheck_that_stops_again_does_not_undo_ack_stop(self):
        self.github(fail={"exit": 1, "stderr": "down"})
        self.run_script("precheck.py")
        ack = ("state.py", "ack-stop", self.saved("stop.json")["since"], "7")
        self.assertEqual(self.race(("precheck.py",), "stop.json", ack), (12, 0))
        self.assertIs(self.saved("stop.json")["reported"], True)

    def test_ack_stop_does_not_bring_back_a_stop_that_is_over(self):
        self.save("stop.json", stop("over"))
        self.race(("state.py", "ack-stop", LONG_AGO, "7"), "stop.json", ("precheck.py",))
        self.assertIsNone(self.saved("stop.json"))

    def test_ack_stop_does_not_mark_a_stop_the_agent_has_not_read(self):
        self.save("stop.json", stop("the old stop"))
        self.github(fail={"exit": 1, "stderr": "the new stop"})
        self.assertEqual(self.run_script("precheck.py").returncode, 12)
        ack = self.run_script("state.py", "ack-stop", LONG_AGO, "7")  # the agent read and told the old stop
        found = self.saved("stop.json")
        self.assertEqual((found["message"], found["reported"]), ("gh exited 1: the new stop", False))
        self.assert_run(ack, 1, "", f"stop.json is about another stop, since {found['since']}: {found['message']}; "
                                    "nothing was acknowledged\n")
        self.assertEqual(self.run_script("state.py", "ack-stop", found["since"], "7").returncode, 0)
        told = self.saved("stop.json")
        self.assertEqual(told, dict(found, reported=True, told={"item": 7, "at": told["told"]["at"]}))

    def missing(self, *skills):
        self.save("missing_skills.json", {"agent": "claude", "skills": list(skills), "searched": [], "since": LONG_AGO,
                                          "reported": False})
        self.save("pending.json", {"prs": [], "missing_skills": {"skills": list(skills)}}, minutes_old=20)

    def test_ack_missing_skills_does_not_overwrite_what_the_next_precheck_misses(self):
        self.missing("thermos")
        self.race(("state.py", "ack-missing-skills", "7"), "missing_skills.json", ("precheck.py", "--agent", "claude"))
        found = self.saved("missing_skills.json")
        self.assertEqual((found["skills"], found["reported"]), (["interrogate"], False))
        self.assertEqual(self.saved("pending.json")["missing_skills"]["skills"], ["interrogate"])

    def test_a_precheck_that_misses_the_same_skills_does_not_undo_the_ack(self):
        self.missing("interrogate")
        self.race(("precheck.py", "--agent", "claude"), "missing_skills.json", ("state.py", "ack-missing-skills", "7"))
        self.assertIs(self.saved("missing_skills.json")["reported"], True)
        self.assertIsNone(self.saved("pending.json"))

    def pending(self, **more):
        pr = {"key": KEY, "repo": REPO, "number": 1, "head_sha": SHA1, "base_sha": "b", "url": "u"}
        self.save("pending.json", {"prs": [pr, dict(pr, key=f"{REPO}#2", number=2)], "max_parallel_workers": 4, **more},
                  minutes_old=20)

    def test_next_does_not_overwrite_the_list_of_a_precheck(self):
        self.pending()
        self.assertEqual(self.race(("state.py", "next"), "pending.json", ("precheck.py", "--agent", "claude")), (0, 0))
        self.assertEqual(self.saved("pending.json")["missing_skills"]["skills"], ["interrogate"])
        self.assertEqual(list(self.saved("workers.json")), [KEY])

    def test_ack_outlook_unreadable_does_not_overwrite_the_list_of_a_precheck(self):
        self.save("outlook_unreadable.json", {"since": LONG_AGO, "why": "w", "path": "p", "reported": False})
        self.pending(outlook_unreadable={"since": LONG_AGO})
        self.race(("state.py", "ack-outlook-unreadable", "7"), "pending.json", ("precheck.py", "--agent", "claude"))
        self.assertEqual(self.saved("pending.json")["missing_skills"]["skills"], ["interrogate"])

    def test_a_precheck_does_not_undo_ack_outlook_unreadable(self):
        self.write_config(CONFIG + "crazy_diamond_outlook: state/outlook.json\n")
        self.save("outlook_unreadable.json", {"since": LONG_AGO, "why": "w", "path": "p", "reported": False})
        self.race(("precheck.py",), "pending.json", ("state.py", "ack-outlook-unreadable", "7"))
        found = self.saved("outlook_unreadable.json")
        self.assertEqual((found["reported"], found["told"]["item"]), (True, 7))
        self.assertNotIn("outlook_unreadable", self.saved("pending.json"))

    def test_a_precheck_keeps_what_a_worker_and_the_agent_record(self):
        running = {"state": "running", "run": "r", "head_sha": SHA1, "base_sha": "b", "url": "u", "item": None,
                   "dispatch": None, "failures": 0, "started_at": state_files.now_iso()}
        self.save("workers.json", {KEY: running})
        started = ("state.py", "started", KEY, "--run", "r", "--dispatch", "d", "--item", "3")
        self.race(("precheck.py",), "workers.json", started)
        self.assertEqual([self.saved("workers.json")[KEY][k] for k in ("dispatch", "item")], ["d", 3])

    def test_an_artifact_is_never_replaced(self):
        def write(title):
            return "state.py", "write-artifact", json.dumps(make_artifact(pr_title=title))
        name = f"example-org__example-app__12__{SHA1}.json"
        codes = self.race(write("first"), name, write("second"))
        with open(os.path.join(self.home, "state", "verifications", name), encoding="utf-8") as f:
            self.assertEqual((codes, json.load(f)["pr_title"]), ((0, 3), "first"))

    def test_an_original_is_never_replaced(self):
        def write(text):
            return "state.py", "write-original", REPO, "12", SHA1, "codex-review", "--input-file", self.write_state(
                f"{text}.json", json.dumps(text))
        name = f"example-org__example-app__12__{SHA1}__codex-review.json"
        codes = self.race(write("first"), name, write("second"))
        with open(os.path.join(self.home, "state", "verification-originals", name), encoding="utf-8") as f:
            self.assertEqual((codes, json.load(f)), ((0, 3), "first"))

    def test_two_findings_never_get_the_same_number(self):
        def write(sha, summary, **more):
            return "state.py", "write-artifact", json.dumps(make_artifact(
                target_sha=sha, findings=[make_finding(summary=summary)], **more))
        self.race(write(SHA1, "One"), f"example-org__example-app__12__{SHA1}.json",
                  write(SHA2, "Two", past_findings=[make_past("F1")]))
        artifacts = json.loads(self.run_script("state.py", "list-artifacts").stdout)
        self.assertEqual({f["summary"]: f["id"] for a in artifacts for f in a["findings"]}, {"One": "F1", "Two": "F2"})


class Waiting(RaceCase):
    def test_a_command_gives_up_when_the_lock_never_gets_free_and_writes_nothing(self):
        self.save("stop.json", stop("x"))
        saved = os.path.join(self.home, "in.json")
        with open(saved, "w", encoding="utf-8") as f:
            json.dump(make_artifact(), f)
        gh = {"PATH": self.bin + os.pathsep + os.environ["PATH"], "FAKE_GH_FIXTURE": self.fixture}
        with open(self.write_state("state.lock", ""), "a", encoding="utf-8") as held, \
                mock.patch.object(state_writer, "LOCK_SECONDS", 0.1), mock.patch.dict(os.environ, gh):
            fcntl.flock(held, fcntl.LOCK_EX)
            before = self.state_files()
            for run, args in (
                    (state_command, ("next",)), (state_command, ("ack-stop", LONG_AGO, "7")),
                    (state_command, ("ack-columns", LONG_AGO, "7")), (state_command, ("recheck-columns",)),
                    (state_command, ("ack-missing-skills", "7",)), (state_command, ("ack-outlook-unreadable", "7")),
                    (state_command, ("started", KEY, "--run", "r", "--dispatch", "d")),
                    (state_command, ("done", KEY, "--run", "r")),
                    (state_command, ("write-artifact", "--input-file", saved)),
                    (state_command, ("write-original", REPO, "1", SHA1, "codex-review", "--input-file", saved)),
                    (precheck, ())):
                out, err = io.StringIO(), io.StringIO()
                with self.subTest(command=(run.__name__, *args)), contextlib.redirect_stdout(out), \
                        contextlib.redirect_stderr(err):
                    self.assertEqual(run.main(["--home", self.home, *args]), 1)
                    self.assertIn("another process holds", (out if run is precheck else err).getvalue())
            self.assertEqual((self.state_files(), self.saved("stop.json")), (before, stop("x")))
            self.assertEqual(os.listdir(os.path.join(self.home, "state")), ["moody-blues"])

    def test_nobody_waits_while_an_artifact_is_published(self):
        self.write_config(CONFIG + "report_to: github\n")
        lock = os.path.join(self.home, "state", "moody-blues", "state.lock")
        self.write_gh(f"exec {sys.executable} - '{lock}' <<'PY'",
                      "import fcntl, sys", "fcntl.flock(open(sys.argv[1], 'a'), fcntl.LOCK_EX | fcntl.LOCK_NB)",
                      '''print('{"data": {"r0": {"visibility": "PRIVATE"}}}')''', "PY")
        r = self.run_script("state.py", "write-artifact", stdin_text=json.dumps(make_artifact()))
        self.assertIs(json.loads(r.stdout)["pr_artifact_published"], True, r.stderr)

    def test_a_writer_is_of_no_use_after_its_lock(self):
        state = state_files.State.from_dir(os.path.join(self.home, "state", "moody-blues"))
        with state_writer.locked(state) as writer:
            pass
        with self.assertRaisesRegex(RuntimeError, "written after the lock was released"):
            writer.write_seen({})


if __name__ == "__main__":
    unittest.main()
