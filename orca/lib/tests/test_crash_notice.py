"""crash-notice.sh and crash_exit.py, with a small script in place of an Automation's: which ends are crashes, and when the
agent wakes to tell the owner of one."""
import os
import shutil
import subprocess
import tempfile
import time
import unittest

LIB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CALLER = f'. "{LIB}/crash-notice.sh"\nrun_python "$1/state" "$1/script.py" "two words"\necho "returned $?"\nexit 9\n'


class CrashNotice(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        self.folder = os.path.join(self.home, "state", "crashes")

    def run_script(self, text, caller=CALLER, **env):
        with open(os.path.join(self.home, "script.py"), "w", encoding="utf-8") as f:
            f.write(text)
        return subprocess.run([shutil.which("bash"), "-c", caller, "caller", self.home], capture_output=True, text=True,
                              env={**os.environ, **env})

    def assert_crashes(self, text, *, wakes, **env):
        r = self.run_script(text, **env)
        self.assertEqual((r.returncode, "returned" in r.stdout), (0 if wakes else 1, False), r.stdout + r.stderr)
        return r

    def notes(self):
        return sorted(os.listdir(self.folder)) if os.path.isdir(self.folder) else []

    def note(self):
        [name] = self.notes()
        with open(os.path.join(self.folder, name), encoding="utf-8") as f:
            return f.read()

    def told(self):
        [name] = self.notes()
        new = os.path.join(self.folder, name.replace(".txt", ".told"))
        os.rename(os.path.join(self.folder, name), new)
        return new

    def age(self, minutes):
        [name] = self.notes()
        os.utime(os.path.join(self.folder, name), (time.time() - 60 * minutes,) * 2)

    def test_an_end_of_its_own_returns_its_exit_code_and_leaves_nothing(self):
        for text, code in {"pass": 0, "exit()": 0, "exit(0)": 0, "exit(1)": 1, "exit(True)": 1, "exit(10)": 10,
                           "exit(16)": 16, "exit('a reason')": 1}.items():
            with self.subTest(text):
                r = self.run_script(f"import sys\nfrom sys import exit\n{text}\n")
                self.assertEqual((r.returncode, r.stdout), (9, f"returned {code}\n"), r.stderr)
                self.assertEqual(r.stderr, "a reason\n" if "reason" in text else "")
        self.assertFalse(os.path.exists(os.path.join(self.home, "state")))

    def test_the_script_runs_as_python3_would_run_it(self):
        with open(os.path.join(self.home, "beside.py"), "w", encoding="utf-8") as f:
            f.write("import sys\nMAIN = sys.modules['__main__']\n")
        r = self.run_script("import sys, beside\nprint(__name__, __file__, sys.argv, sys.path[0], beside.MAIN.__file__)\n"
                            f"assert {LIB!r} not in sys.path\n")
        script = os.path.join(self.home, "script.py")
        self.assertEqual(r.stdout, f"__main__ {script} {[script, 'two words']} {self.home} {script}\nreturned 0\n", r.stderr)

    def test_a_crash_is_told_with_its_traceback_and_the_command(self):
        r = self.assert_crashes("def f():\n    raise KeyError('of today')\nf()\n", wakes=True)
        self.assertIn("KeyError: 'of today'", r.stderr)
        note = self.note()
        for text in ("with exit code 1", f"{self.home}/script.py two\\ words", "line 2, in f", "KeyError: 'of today'"):
            self.assertIn(text, note)

    def test_the_same_crash_with_another_message_is_no_news(self):
        crash = "import time\nraise RuntimeError(time.time_ns())\n"
        self.assert_crashes(crash, wakes=True)
        self.told()
        self.assert_crashes(crash, wakes=False)
        self.assert_crashes("import time\n\nraise RuntimeError(time.time_ns())\n", wakes=True)

    def test_code_in_the_message_of_a_crash_is_no_part_of_it(self):
        crash = "import time\nraise RuntimeError(f'x\\n  File \"/tmp/{time.time_ns()}\"')\n"
        self.assert_crashes(crash, wakes=True)
        self.told()
        self.assert_crashes(crash, wakes=False)

    def test_a_syntax_error_on_another_line_is_news(self):
        self.assert_crashes("def f(:\n", wakes=True)
        self.told()
        self.assert_crashes("\ndef f(:\n", wakes=True)

    def test_a_trace_that_a_stopped_run_left_is_not_taken_for_this_one(self):
        left = 'mkdir -p "$1/state/crashes"; echo "KeyError of before" > "$1/state/crashes/.trace.$$"\n'
        self.assert_crashes("import os\nos.kill(os.getpid(), 9)\n", wakes=True, caller=left + CALLER)
        self.assertIn("It left no traceback", self.note())

    def test_a_crash_that_comes_and_goes_is_told_once_a_week_at_most(self):
        self.assert_crashes("raise ValueError\n", wakes=True)
        self.told()
        for minutes in (1440, 5000, 10000):  # each time it is seen the week starts again
            self.assertEqual(self.run_script("exit(1)\n").stdout, "returned 1\n")
            self.age(minutes)
            self.assert_crashes("raise ValueError\n", wakes=False)
        self.age(10100)
        self.assert_crashes("raise ValueError\n", wakes=True)
        self.assertTrue(self.note())  # one note, and it is a new one
        self.assertTrue(self.notes()[0].endswith(".txt"))

    def test_an_agent_that_told_nobody_is_followed_by_another_one(self):
        self.assert_crashes("raise ValueError\n", wakes=True)
        self.assert_crashes("raise ValueError\n", wakes=False)
        self.age(16)
        self.assert_crashes("raise ValueError\n", wakes=True)
        self.assert_crashes("raise ValueError\n", wakes=False)

    def test_a_script_that_does_not_load_is_a_crash(self):
        self.assert_crashes("def f(:\n", wakes=True)
        self.assertIn("SyntaxError", self.note())

    def test_what_python_cannot_say_is_a_crash_too(self):
        no_python = os.path.join(self.home, "bin")
        os.mkdir(no_python)
        for tool in ("mkdir", "date", "cksum", "cut", "sed", "rm", "mv", "find", "touch", "dirname"):
            os.symlink(shutil.which(tool), os.path.join(no_python, tool))
        for name, text, env in (("exit code 137", "import os\nos.kill(os.getpid(), 9)\n", {}),
                                ("exit code 127", "pass\n", {"PATH": no_python})):
            with self.subTest(name):
                shutil.rmtree(os.path.join(self.home, "state"), ignore_errors=True)
                self.assert_crashes(text, wakes=True, **env)
                self.assertIn(name, self.note())
                self.assertIn("It left no traceback", self.note())
                self.told()
                self.assert_crashes(text, wakes=False, **env)

    def test_a_run_that_somebody_stopped_is_no_crash(self):
        for signal in (1, 2, 15):
            with self.subTest(signal):
                self.assert_crashes(f"import os, signal\nsignal.signal({signal}, signal.SIG_DFL)\n"
                                    f"os.kill(os.getpid(), {signal})\n", wakes=False)
        self.assertEqual(self.notes(), [])

    def test_a_note_that_cannot_be_written_wakes_nobody_and_says_so(self):
        with open(os.path.join(self.home, "state"), "w", encoding="utf-8"):
            pass
        self.assertIn("nobody hears of this crash", self.assert_crashes("raise ValueError\n", wakes=False).stderr)


if __name__ == "__main__":
    unittest.main()
