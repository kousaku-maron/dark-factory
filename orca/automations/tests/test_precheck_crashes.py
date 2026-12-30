"""What automation-precheck.sh of each Automation does when its Python crashes. Exit 0 wakes the agent, which tells the owner
of each crashes/<id>.txt and renames it to <id>.told.
"""
# test-reads-only: orca/automations/<bot>/scripts/ orca/automations/<bot>/config.example.yaml orca/lib/crash-notice.sh orca/lib/crash_exit.py orca/lib/yaml_subset.py
import os
import shutil
import subprocess
import tempfile
import unittest

ORCA = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
AUTOMATIONS = os.path.join(ORCA, "automations")
NAMES = sorted(name for name in os.listdir(AUTOMATIONS)
               if os.path.exists(os.path.join(AUTOMATIONS, name, "scripts", "automation-precheck.sh")))

# What becomes of a part that precheck.py and state.py both read.
SYNTAX_ERROR = "def parse_yaml(:\n"
CANNOT_BE_LOADED = "import a_module_that_is_gone\n"
FAILS_MIDWAY = ("import time\n\nclass YamlError(Exception):\n    pass\n\n"
                "def parse_yaml(*_):\n    raise RuntimeError(f'at {time.time_ns()}')\n")


class Crash(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def install(self, name):
        """A copy of orca/ and a bot home with the example config, which reads the scripts through a link, as install.py
        makes it."""
        root = tempfile.mkdtemp(dir=self.tmp)
        self.orca, self.name, self.home = os.path.join(root, "orca"), name, os.path.join(root, "home")
        skip = shutil.ignore_patterns("tests", "assets", "__pycache__")
        shutil.copytree(os.path.join(ORCA, "lib"), os.path.join(self.orca, "lib"), ignore=skip)
        shutil.copytree(os.path.join(AUTOMATIONS, name), os.path.join(self.orca, "automations", name), ignore=skip)
        for folder in ("scripts", os.path.join("config", "automations")):
            os.makedirs(os.path.join(self.home, folder))
        os.symlink(os.path.join(self.orca, "automations", name, "scripts"), os.path.join(self.home, "scripts", name))
        shutil.copy(os.path.join(AUTOMATIONS, name, "config.example.yaml"),
                    os.path.join(self.home, "config", "automations", f"{name}.yaml"))

    def break_part(self, text, part="lib/yaml_subset.py"):
        with open(os.path.join(self.orca, part), "w", encoding="utf-8") as f:
            f.write(text)

    def wakes(self):
        """Whether one run of the precheck wakes the agent."""
        r = subprocess.run([os.path.join(self.home, "scripts", self.name, "automation-precheck.sh"), self.home],
                           capture_output=True, text=True, timeout=60)
        self.assertIn(r.returncode, (0, 1), r.stdout + r.stderr)
        self.stderr = r.stderr
        return r.returncode == 0

    def crashes(self):
        """{name: text} of the notes in crashes/."""
        folder = os.path.join(self.home, "state", self.name, "crashes")
        found = {}
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else ():
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                found[name] = f.read()
        return found

    def agent_tells_the_owner(self):
        """What the agent finds to tell, after it told it."""
        folder = os.path.join(self.home, "state", self.name, "crashes")
        new = {name: text for name, text in self.crashes().items() if name.endswith(".txt")}
        for name in new:
            os.rename(os.path.join(folder, name), os.path.join(folder, name[:-len(".txt")] + ".told"))
        return list(new.values())

    def test_the_owner_hears_once_of_each_crash(self):
        for name in NAMES:
            with self.subTest(name):
                self.install(name)
                for text, error in ((SYNTAX_ERROR, "SyntaxError"), (CANNOT_BE_LOADED, "a_module_that_is_gone"),
                                    (FAILS_MIDWAY, "RuntimeError: at ")):
                    self.break_part(text)
                    self.assertTrue(self.wakes(), f"nobody hears of a {error}: {self.stderr}")
                    self.assertIn(error, self.stderr)
                    [told] = self.agent_tells_the_owner()
                    self.assertIn(error, told)
                    self.assertIn("precheck.py", told)
                    self.assertFalse(self.wakes(), f"the owner hears of the same {error} again")
                    self.assertEqual(self.agent_tells_the_owner(), [])

    def test_the_owner_hears_of_a_stop_that_cannot_be_looked_up(self):
        """precheck.py stops on the config, and state.py, which knows whether the owner heard of it, crashes."""
        for name in NAMES:
            if not os.path.exists(os.path.join(AUTOMATIONS, name, "scripts", "state.py")):
                continue
            self.install(name)
            os.remove(os.path.join(self.home, "config", "automations", f"{name}.yaml"))
            self.wakes()
            if not os.path.exists(os.path.join(self.home, "state", name, "stop.json")):
                continue  # it records no stop
            with self.subTest(name):
                self.break_part("raise RuntimeError('broken')\n", f"automations/{name}/scripts/state.py")
                self.assertTrue(self.wakes(), self.stderr)
                [told] = self.agent_tells_the_owner()
                self.assertIn("state.py", told)
                self.assertFalse(self.wakes())

    def test_a_run_that_does_not_crash_leaves_no_note(self):
        for name in NAMES:
            with self.subTest(name):
                self.install(name)
                os.remove(os.path.join(self.home, "config", "automations", f"{name}.yaml"))
                self.wakes()
                self.assertEqual(self.crashes(), {})


if __name__ == "__main__":
    unittest.main()
