"""The trial of the Blood program: what it saves, and that it changes nothing else in a run of the precheck.

Runs the real scripts with a stand-in for the program, at the path that blood/build.sh --target prints.
"""
import contextlib
import datetime
import fcntl
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from test_moody_blues import REPO, SCRIPTS, check_run, pr_node
from test_refusals import CONFIG, KEY, ScriptCase
import blood_trial

BUILD = os.path.join(os.path.dirname(SCRIPTS), "blood", "build.sh")
LIB = os.path.normpath(os.path.join(SCRIPTS, "..", "..", "..", "lib"))
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00")
CI_FAILED = {"contexts": [check_run("ci", "FAILURE")], "rollup_state": "FAILURE"}
WAKES, NOTHING_TO_DO, STOPS = 0, 1, 13


def python(*lines):
    """A program that decides as turns.decide, and then runs the lines on its answer."""
    return "\n".join([f"#!{sys.executable}", "import json, sys", f"sys.path[:0] = [{SCRIPTS!r}, {LIB!r}]", "import turns",
                      "facts = json.load(sys.stdin)", "answer = turns.decide(facts)", *lines,
                      "print(json.dumps(answer, sort_keys=True))", ""])


def shell(*lines):
    return "\n".join(["#!/bin/sh", *lines, ""])


AGREES = python()
WAITS_FOR_ANOTHER = python(f"if answer['do'] == 'finish': answer['heads'][{KEY!r}]['waiting'] = 'something else'")
CRASHES = shell("cat >/dev/null", "echo boom >&2", "echo more >&2", "exit 101")
READS_NOTHING = shell("echo hello")


class BloodCase(ScriptCase):
    def setUp(self):
        super().setUp()
        self.env = {"MOODY_BLUES_BUILT": os.path.join(self.home, "built")}
        self.target = subprocess.run([BUILD, "--target"], env={**os.environ, **self.env}, capture_output=True, text=True,
                                     check=True).stdout.rstrip("\n")
        self.build = os.path.basename(os.path.dirname(self.target))
        self.seed_seen()
        self.github(pr_node(1))

    def install(self, text):
        os.makedirs(os.path.dirname(self.target), exist_ok=True)
        with open(self.target, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(self.target, 0o755)

    def precheck(self, *args, code=WAKES, **limits):
        """A run without a pending.json. limits replace those of blood_trial. By default they are long enough for a busy
        machine."""
        with contextlib.suppress(FileNotFoundError):
            os.remove(self.path("pending"))
        limits = limits or {"SECONDS": 60, "LAST_AT": 60}
        scripts = tempfile.mkdtemp(dir=self.home)
        with open(os.path.join(scripts, "precheck.py"), "w", encoding="utf-8") as f:
            f.write(f"import sys\nsys.path.insert(0, {SCRIPTS!r})\nimport blood_trial, precheck\n"
                    f"vars(blood_trial).update({limits!r})\nsys.exit(precheck.main(sys.argv[1:]))\n")
        r = self.run_script("precheck.py", *args, scripts=scripts, extra_env=self.env)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r

    def path(self, name):
        return os.path.join(self.home, "state", "moody-blues", f"{name}.json")

    def saved(self, name):
        try:
            with open(self.path(name), encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return None

    def builds(self):
        return self.saved("blood_counts")["builds"]

    def cases(self):
        return self.saved("blood_cases")["cases"]

    def save(self, name, data):
        self.write_state(f"{name}.json", json.dumps(data))

    def count(self, build, last_day="2026-01-02", **more):
        return {"build": build, "first_at": "2026-01-01T00:00:00+00:00", "last_at": "2026-01-02T00:00:00+00:00", "days": 2,
                "last_day": last_day, "compared": 7, "differed": 1, "failed": 0, "left_out": 0, **more}

    def case(self, build, what="answer.do"):
        return {"at": "2026-01-01T00:00:00+00:00", "build": build, "kind": "differed", "what": what, "facts": {},
                "python": {}, "blood": {}}

    def tell(self):
        r = self.run_script("state.py", "blood-trial", extra_env=self.env)
        self.assert_run(r, 0, stderr="")
        return r.stdout


class TheRunStaysTheSame(BloodCase):
    def acts(self, code):
        """What the precheck printed and saved, apart from the times and the trial."""
        r = self.precheck(code=code)
        state = {name: self.saved(name) for name in ("pending", "heads", "seen", "workers", "stop")}
        self.stderr = r.stderr
        return TIME.sub("<time>", json.dumps([r.stdout, state]))

    def test_whatever_the_program_does(self):
        def wakes():
            self.github(pr_node(1), pr_node(2, **CI_FAILED))

        def nothing_to_do():
            self.github(pr_node(1, **CI_FAILED))

        def stops():
            self.write_config(CONFIG + "publish_commit_status: true\n")
            self.github(pr_node(1, **CI_FAILED), refuse_statuses={REPO: "gh: Not allowed (HTTP 403)"})

        for scene, code in ((wakes, WAKES), (nothing_to_do, NOTHING_TO_DO), (stops, STOPS)):
            scene()
            shutil.rmtree(os.path.dirname(self.target), ignore_errors=True)
            shutil.rmtree(os.path.dirname(self.path("seen")))
            self.seed_seen()
            alone = self.acts(code)
            stderr = self.stderr
            self.assertEqual((self.saved("blood_counts"), self.saved("blood_cases")), (None, None))
            for program, said in ((AGREES, 0), (WAITS_FOR_ANOTHER, 1), (CRASHES, 1), (READS_NOTHING, 1)):
                with self.subTest(scene=scene.__name__, program=program):
                    shutil.rmtree(os.path.dirname(self.path("seen")))
                    self.seed_seen()
                    self.install(program)
                    self.assertEqual(self.acts(code), alone)
                    warnings = self.stderr.removeprefix(stderr).splitlines()
                    self.assertEqual(len(warnings), said, self.stderr)
                    self.assertTrue(all(w.startswith("warning: ") and self.path("blood_cases") in w for w in warnings))
                    self.assertGreater(self.builds()[0]["compared"] + self.builds()[0]["failed"], 0)

    def test_a_program_that_hangs_costs_two_seconds_and_leaves_nothing_behind(self):
        before = time.monotonic()
        alone = self.acts(WAKES)
        took = time.monotonic() - before
        child = os.path.join(self.home, "child")
        hangs = shell(f"sleep 60 & echo $! >'{child}'", "wait")
        leaves_a_child_with_the_pipe = shell(f"sleep 60 & echo $! >'{child}'", "cat >/dev/null", "echo '{}'")
        for program in (hangs, leaves_a_child_with_the_pipe):
            with self.subTest(program=program):
                self.install(program)
                before = time.monotonic()
                r = self.precheck(SECONDS=blood_trial.SECONDS)
                self.assertLess(time.monotonic() - before, took + 2 + 20)  # 20 for a busy machine. The program would take 60
                self.assertEqual(TIME.sub("<time>", r.stdout), json.loads(alone)[0])
                with open(child, encoding="utf-8") as f:
                    found = subprocess.run(["ps", "-o", "stat=", "-p", f.read().strip()], capture_output=True, text=True)
                self.assertIn(found.stdout[:1], ("", "Z"))
        first, second = self.cases()
        self.assertEqual([(c["kind"], c["what"]) for c in (first, second)], [("failed", "no answer in time")] * 2)
        self.assertEqual(second["blood"], "{}\n")
        [entry] = self.builds()
        self.assertEqual((entry["compared"], entry["failed"], entry["days"]), (0, 2, 0))
        self.assertGreater(entry["left_out"], 0)

    def test_a_program_that_prints_without_end_is_stopped(self):
        self.install(shell("exec yes"))
        self.precheck()
        case = self.cases()[0]
        self.assertEqual((case["what"], case["blood"]), ("its output has no end", "y\n" * 1000))

    def test_no_program_is_asked_in_a_dry_run_or_in_the_last_seconds_before_orca_kills_the_run(self):
        self.install(shell(f"echo asked >>'{self.home}/asked'"))
        self.precheck("--dry-run")
        self.precheck(LAST_AT=0)
        self.assertFalse(os.path.exists(os.path.join(self.home, "asked")))
        self.assertEqual((self.saved("blood_counts"), self.saved("blood_cases")), (None, None))
        self.precheck()
        self.assertTrue(os.path.exists(os.path.join(self.home, "asked")))

    def test_a_file_of_the_trial_that_cannot_be_read_is_a_warning(self):
        self.install(AGREES)
        for name in ("blood_cases", "blood_counts"):
            with self.subTest(file=name):
                path = self.write_state(f"{name}.json", "{")
                r = self.precheck()
                [line] = [line for line in r.stderr.splitlines() if "Blood" in line]
                self.assertRegex(line, f"^warning: .*{re.escape(path)} cannot be read")
                with open(path, encoding="utf-8") as f:
                    self.assertEqual(f.read(), "{")
                told = self.run_script("state.py", "blood-trial", extra_env=self.env)
                self.assertEqual((told.returncode, told.stdout), (1, ""))
                self.assertIn(path, told.stderr)
                os.remove(path)

    def test_a_busy_lock_is_a_warning_within_the_time(self):
        self.install(shell("cat >/dev/null", "echo '{}'"))
        said = io.StringIO()
        with open(self.write_state("state.lock", ""), "a", encoding="utf-8") as held, \
                mock.patch.dict(os.environ, self.env), mock.patch.object(blood_trial.turns, "decide", lambda facts: {}), \
                contextlib.redirect_stderr(said):
            fcntl.flock(held, fcntl.LOCK_EX)
            before = time.monotonic()
            trial = blood_trial.Trial(before)
            trial.decide({})
            trial.compare(self.home)
            self.assertLess(time.monotonic() - before, 2 + 6)  # 6 for a busy machine. LOCK_SECONDS is 10
        self.assertRegex(said.getvalue(), r"\Awarning: .*another process holds .*\n\Z")
        self.assertIsNone(self.saved("blood_counts"))


class WhatIsSaved(BloodCase):
    def test_a_case_has_the_facts_and_both_answers(self):
        self.install(WAITS_FOR_ANOTHER)
        self.precheck()
        [case] = self.cases()
        self.assertEqual((case["build"], case["kind"], case["what"]),
                         (self.build, "differed", f"answer.heads.{KEY}.waiting"))
        self.assertEqual([pr["key"] for pr in case["facts"]["prs"]], [KEY])
        self.assertEqual(case["python"]["heads"][KEY]["waiting"], "ready: starts next")
        self.assertEqual(case["blood"]["heads"][KEY]["waiting"], "something else")
        [entry] = self.builds()
        self.assertEqual((entry["build"], entry["differed"], entry["failed"], entry["left_out"]), (self.build, 1, 0, 0))
        self.assertGreater(entry["compared"], 1)

    def test_what_differs(self):
        for change, what in (("answer['ready'] = 1.0", "answer.ready"), ("answer['ready'] = True", "answer.ready"),
                             ("answer['start'] += ['x']", "answer.start"), ("answer['start'] = ['x']", "answer.start[0]"),
                             ("del answer['wake']", "answer.wake"), ("answer['more'] = None", "answer.more"),
                             ("answer = None", "answer")):
            with self.subTest(change):
                self.install(python(f"if answer['do'] == 'finish': {change}"))
                self.precheck()
                self.assertEqual([case["what"] for case in self.cases()], [what])
                os.remove(self.path("blood_cases"))

    def test_why_there_is_no_answer(self):
        for program, what, printed in (
                (CRASHES, "exit 101: boom", ""), (READS_NOTHING, "stdout is no JSON", "hello\n"),
                (shell("echo NaN"), "stdout is no JSON", "NaN\n"), (shell(r"echo '\"\\ud800\"'"), "stdout is no JSON", None),
                (shell("echo '{}'", "exit 3"), "exit 3: ", "{}\n"),
                ("no program", "cannot be started: Exec format error", "")):
            with self.subTest(program):
                self.install(program)
                self.precheck()
                case = self.cases()[0]
                self.assertEqual((case["kind"], case["what"]), ("failed", what))
                if printed is not None:
                    self.assertEqual(case["blood"], printed)
                os.remove(self.path("blood_cases"))

    def test_the_first_cases_stay_and_one_mistake_does_not_push_out_another(self):
        self.install(CRASHES)
        self.precheck()
        before = os.stat(self.path("blood_cases"))
        self.precheck()
        after = os.stat(self.path("blood_cases"))
        self.assertEqual((after.st_ino, after.st_mtime_ns), (before.st_ino, before.st_mtime_ns))  # nothing new to write
        self.assertEqual([case["what"] for case in self.cases()], ["exit 101: boom"] * 2)

        self.install(shell("echo $$ >&2", "exit 1"))  # another reason each time
        for _ in range(4):
            self.precheck()
        self.assertEqual(len(self.cases()), 10)
        self.assertEqual([case["what"] for case in self.cases()[:2]], ["exit 101: boom"] * 2)
        self.install(WAITS_FOR_ANOTHER)
        self.precheck()
        self.assertEqual([case["kind"] for case in self.cases()], ["failed"] * 10 + ["differed"])

    def test_the_same_mistake_in_other_prs_does_not_push_out_another(self):
        prs = range(1, 6)
        self.github(*(pr_node(n) for n in prs))
        for n in prs:  # both ask_memory and finish have standings, so this is 10 in all
            self.install(python(f"if 'standings' in answer: answer['standings']['{REPO}#{n}'] = 'x'"))
            self.precheck()
        self.assertEqual(self.builds()[0]["differed"], 10)
        expected = [f"answer.standings.{KEY}"] * 2
        self.assertEqual([case["what"] for case in self.cases()], expected)

        for i in range(len(prs)):
            self.install(python(f"if answer['do'] == 'finish': answer['start'][{i}] = 'x'"))
            self.precheck()
        expected += ["answer.start[0]", "answer.start[1]"]
        self.assertEqual([case["what"] for case in self.cases()], expected)

        self.install(python("if answer['do'] == 'finish': answer['start'] = []"))
        self.precheck()
        self.install(WAITS_FOR_ANOTHER)
        self.precheck()
        self.assertEqual([case["what"] for case in self.cases()],
                         [*expected, "answer.start", f"answer.heads.{KEY}.waiting"])

    def test_the_same_failure_in_other_prs_does_not_push_out_another(self):
        for n in range(1, 6):
            self.install(shell("cat >/dev/null", f"echo 'looked.files lacks example-org/example.app#{n}' >&2", "exit 20"))
            self.precheck()
        lacks = "exit 20: looked.files lacks example-org/example.app#1"
        self.assertEqual([case["what"] for case in self.cases()], [lacks] * 2)
        self.install(CRASHES)
        self.precheck()
        self.assertEqual([case["what"] for case in self.cases()], [lacks] * 2 + ["exit 101: boom"] * 2)

    def test_the_oldest_build_goes_with_its_cases(self):
        self.save("blood_counts", {"builds": [self.count(f"old{n}") for n in range(10)]})
        self.save("blood_cases", {"cases": [self.case("old0"), self.case("old1")]})
        self.install(AGREES)
        self.precheck()
        self.assertEqual([b["build"] for b in self.builds()], [*(f"old{n}" for n in range(1, 10)), self.build])
        self.assertEqual([case["build"] for case in self.cases()], ["old1"])

    def test_days(self):
        self.install(AGREES)
        self.precheck()
        self.precheck()
        [entry] = self.builds()
        today = datetime.date.fromisoformat(entry["last_day"])
        self.save("blood_counts", {"builds": [dict(entry, last_day=str(today - datetime.timedelta(days=1)))]})
        self.precheck()
        [later] = self.builds()
        self.assertEqual((entry["days"], later["days"]), (1, 2))
        self.assertEqual(later["first_at"], entry["first_at"])
        self.assertGreater(later["compared"], entry["compared"])


class Told(BloodCase):
    def test_nothing_was_compared_and_nothing_is_built(self):
        self.assertEqual(self.tell().splitlines(), [
            "Nothing was ever compared.",
            f"No program is built from the current decide, so nothing is compared now. This builds it: {BUILD}"])

    def test_the_current_build_and_an_earlier_one(self):
        self.save("blood_counts", {"builds": [self.count("old")]})
        self.save("blood_cases", {"cases": [self.case("old")]})
        old = ["build old: an earlier one, for a decide that is gone",
               "  from 2026-01-01T00:00:00+00:00 to 2026-01-02T00:00:00+00:00, days with a comparison: 2",
               "  7 compared, 1 differed, 0 failed, 0 left out"]
        lines = self.tell().splitlines()
        self.assertEqual(lines[:3], old)
        self.assertIn(f"This builds it: {BUILD}", lines[3])
        self.assertEqual(lines[4:], [f"cases: {self.path('blood_cases')} (0 of the current build, 1 of earlier ones)"])

        self.install(WAITS_FOR_ANOTHER)
        self.precheck()
        [_, entry] = self.builds()
        self.assertEqual(self.tell().splitlines(), [
            f"build {self.build}: built from the current decide",
            f"  from {entry['first_at']} to {entry['last_at']}, days with a comparison: 1",
            f"  {entry['compared']} compared, 1 differed, 0 failed, 0 left out", *old,
            f"cases: {self.path('blood_cases')} (1 of the current build, 1 of earlier ones)"])

    def test_the_agent_does_not_see_it(self):
        self.install(AGREES)
        self.precheck()
        self.assertNotIn("blood", self.run_script("state.py", "show").stdout)


if __name__ == "__main__":
    unittest.main()
