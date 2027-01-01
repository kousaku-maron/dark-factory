"""What test-doctor.sh checks with the built command: a box that runs well, and then one thing after the other that is wrong."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

BUILT = os.environ["DARK_FACTORY_BUILT"]
STATIONS = ("aerosmith", "harvest")
GH = """
import os, sys
if os.path.exists(os.environ["FAKES"] + "/logged-out"):
    sys.exit(4)
if sys.argv[1:3] == ["auth", "token"]:
    sys.exit("no oauth token found") if "--user=no-login" in sys.argv else print("token-of-my-login")
    sys.exit()
if "repos/OWNER/private" in sys.argv and os.environ.get("GH_TOKEN") != "token-of-my-login":
    sys.exit("gh: Not Found (HTTP 404)")
if "repos/OWNER/gone" in sys.argv:
    sys.exit("gh: Not Found (HTTP 404)")
# What reads GitHub for the stations asks at any time, and no test here is about it. test-github-read.sh tests it.
about = '{"viewer": "owner", "default_branch": "main", "visibility": "PRIVATE"}' if "viewer {" in " ".join(sys.argv) else ""
print('{"cost": 1, "page": {"more": false, "cursor": null}, "nodes": [%s]}' % about if "graphql" in sys.argv else "{}")
"""
ORCA = """
import json, os, sys
assert sys.argv[1:] == ["automations", "list", "--json"], sys.argv
with open(os.environ["FAKES"] + "/automations.json") as file:
    automations = json.load(file)
if automations is None:
    print(json.dumps({"ok": False, "error": {"code": "runtime_unavailable", "message": "Orca does not run"}}))
    sys.exit(1)
print(json.dumps({"id": "1", "ok": True, "result": {"automations": automations, "items": []}}))
"""


def write(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as file:
        file.write(text)
    os.chmod(path, mode)


def automation(number, precheck, prompt="", enabled=True, bot="abc"):
    """As Orca prints it, with some of what dark-factory does not read."""
    return {"id": f"a{number}", "name": f"Automation {number}", "prompt": prompt, "enabled": enabled, "rrule": "* * * * *",
            "precheck": precheck and {"command": precheck, "timeoutSeconds": 60}, "bot": {"botId": bot, "runsIn": "new"}}


class Doctor(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder)
        self.home = f"{self.folder}/dark-factory"
        self.bot = f"{self.folder}/home/.orca/bots/a bot"
        self.checkout = f"{self.folder}/checkout"
        for name, code in {"gh": GH, "orca": ORCA, "git": "", "python3": ""}.items():
            write(f"{self.folder}/bin/{name}", f"#!{sys.executable}\n{code}", 0o755)
        self.install("1")
        write(f"{self.bot}/bot.json", '{"id": "abc", "name": "A bot"}')
        for station in STATIONS:
            write(f"{self.checkout}/{station}/scripts/jobs.py", "")
            write(f"{self.checkout}/{station}/SKILL.md", "")
            os.makedirs(f"{self.bot}/scripts", exist_ok=True)
            os.symlink(f"{self.checkout}/{station}/scripts", f"{self.bot}/scripts/{station}")
            write(self.skill(station), f"---\nname: {station}\n---\n\nRead `{self.checkout}/{station}/SKILL.md` and follow it.\n")
        self.program = f"{self.home}/bin/dark-factory"
        self.getting = automation(1, f"/bin/sh -c 'exec \"{self.program}\" job next --bot bot:abc --peek'")
        self.old = automation(2, f"{self.bot}/scripts/harvest/automation-precheck.sh {self.bot}", "/harvest")
        self.automations(self.getting, dict(self.old, enabled=False), dict(self.old, id="a3", bot={"botId": "other"}))
        self.env = {"HOME": f"{self.folder}/home", "PATH": f"{self.folder}/bin", "DARK_FACTORY_HOME": self.home, "FAKES": self.folder,
                    "DARK_FACTORY_GATE_DIR": f"{self.folder}/gate"}
        self.sources("sources:\n  github:\n    kind: github\n")
        self.config("OWNER/my-app")
        self.run_command("resume", "my-app")

    def install(self, version):
        folder = f"{self.home}/versions/{version}"
        write(f"{folder}/VERSION", version)
        shutil.copy(BUILT, folder)
        os.makedirs(f"{self.home}/bin", exist_ok=True)
        os.symlink(f"{folder}/dark-factory", f"{self.home}/bin/new")
        os.replace(f"{self.home}/bin/new", f"{self.home}/bin/dark-factory")

    def skill(self, station):
        return f"{self.bot}/skills/{station}/SKILL.md"

    def automations(self, *all_of_them):
        write(f"{self.folder}/automations.json", json.dumps(all_of_them))

    def sources(self, text):
        write(f"{self.home}/config.yaml", text)

    def config(self, repository, bot="bot:abc"):
        write(f"{self.home}/factories/my-app/config.yaml", f'repository: {repository}\nsource: github\nbot: "{bot}"\nstations:\n  aerosmith:\n  harvest:\n')

    def run_command(self, *args):
        return subprocess.run([self.program, *args], env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)

    def serve(self):
        server = subprocess.Popen([self.program, "serve"], env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(server.wait)
        self.addCleanup(server.kill)
        until = time.monotonic() + 20
        while not os.path.exists(f"{self.home}/state.json"):
            self.assertLess(time.monotonic(), until, "the server did not start")
            time.sleep(0.05)
        return server

    def finds(self, *names):
        """The problems, which the text and the JSON both have to name."""
        ran, text = self.run_command("doctor", "--json"), self.run_command("doctor")
        self.assertEqual((ran.returncode, text.returncode), (1 if names else 0,) * 2, (ran, text))
        said = json.loads(ran.stdout)
        self.assertEqual(said["boxes"], ["my-app"])
        self.assertEqual([p["name"] for p in said["problems"]], list(names))
        for p in said["problems"]:
            self.assertIn(f"- {p['what']}\n  Fix: {p['fix']}\n", text.stdout)
        if not names:
            self.assertEqual(text.stdout, "Boxes: my-app\nNo problem found.\n")
        return said["problems"]

    def about(self, problem, stations, bot="bot:abc"):
        self.assertEqual((problem["boxes"], problem["stations"], problem["bot"]), (["my-app"], stations, bot))

    def test_the_server(self):
        self.finds("server_never_ran")
        server = self.serve()
        self.finds()
        self.install("2")
        self.assertIn("still runs version 1, and 2 is installed", self.finds("server_old_version")[0]["what"])
        server.kill()
        server.wait()
        self.finds("server_not_running")

    def test_it_changes_no_file_and_makes_none(self):
        server = self.serve()
        server.kill()
        server.wait()
        before = self.files()
        self.finds("server_not_running")
        self.assertEqual(self.files(), before)

    def files(self):
        found = {}
        for folder, _, names in os.walk(self.folder):
            found[folder] = ""
            for name in names:
                with open(f"{folder}/{name}", "rb") as file:
                    found[f"{folder}/{name}"] = hashlib.sha256(file.read()).hexdigest()
        return found

    def test_commands_that_are_missing(self):
        self.serve()
        for command, name in {"git": "git_missing", "python3": "python_missing", "orca": "orca_missing", "gh": "gh_missing"}.items():
            with self.subTest(command):
                os.rename(f"{self.folder}/bin/{command}", f"{self.folder}/{command}")
                self.assertEqual(self.finds(name)[0]["boxes"], [])
                os.rename(f"{self.folder}/{command}", f"{self.folder}/bin/{command}")

    def test_github(self):
        self.serve()
        write(f"{self.folder}/logged-out", "")
        self.assertEqual(self.finds("gh_not_logged_in")[0]["fix"], "gh auth login")
        os.unlink(f"{self.folder}/logged-out")
        self.config("OWNER/gone")
        self.assertEqual(self.finds("repository_not_found")[0]["boxes"], ["my-app"])

    def test_github_through_the_connection_of_the_box(self):
        self.config("OWNER/private")
        self.serve()
        self.finds("repository_not_found")
        self.sources("sources:\n  github:\n    kind: github\n    connection: my-login\n")
        self.finds()
        self.sources("sources:\n  github:\n    kind: github\n    connection: no-login\n")
        self.assertEqual(self.finds("gh_not_logged_in")[0]["boxes"], ["my-app"])

    def test_wrong_settings(self):
        self.serve()
        write(f"{self.home}/factories/my-app/config.yaml", "repository: OWNER/my-app\nbots: x\n")
        problem = self.finds("config_wrong")[0]
        self.assertEqual(problem["boxes"], ["my-app"])
        self.assertIn('config.yaml:2:1: there is no item "bots"', problem["what"])

    def test_wrong_sources(self):
        self.serve()
        self.sources("sources:\n  github:\n    knd: github\n")
        problem = self.finds("config_wrong")[0]
        self.assertEqual(problem["boxes"], [])
        self.assertIn(f'{self.home}/config.yaml:3:5: a source has no item "knd"', problem["what"])

    def test_the_home_of_the_bot(self):
        self.serve()
        os.rename(f"{self.checkout}/harvest/scripts", f"{self.checkout}/moved")
        script = self.finds("script_link_broken")[0]
        self.about(script, ["harvest"])
        self.assertIn(f"delete '{self.bot}/scripts/harvest'. Then ", script["fix"])
        os.unlink(f"{self.bot}/scripts/harvest")
        script = self.finds("script_missing")[0]
        self.about(script, ["harvest"])
        self.assertIn(f"orca/automations/harvest/install.sh '{self.bot}' --bot 'A bot' ", script["fix"])
        os.symlink(f"{self.checkout}/moved", f"{self.bot}/scripts/harvest")
        os.unlink(f"{self.checkout}/harvest/SKILL.md")
        skill = self.finds("skill_link_broken")[0]
        self.about(skill, ["harvest"])
        self.assertIn(f"delete '{self.bot}/skills/harvest'. Then ", skill["fix"])
        os.unlink(self.skill("harvest"))
        self.about(self.finds("skill_missing")[0], ["harvest"])
        self.config("OWNER/my-app", bot="bot:nobody")
        problem = self.finds("bot_missing")[0]
        self.about(problem, list(STATIONS), "bot:nobody")

    def test_the_automations(self):
        self.serve()
        self.automations(self.old)
        missing, old = self.finds("automation_missing", "old_automation_on")
        self.about(missing, list(STATIONS))
        self.assertIn(f"--precheck '{self.program} job next --bot bot:abc --peek'", missing["fix"])
        self.about(old, ["harvest"])
        self.assertEqual(old["fix"], "orca automations edit a2 --disabled")
        self.automations(dict(self.getting, enabled=False))
        self.assertEqual(self.finds("automation_off")[0]["fix"], "orca automations edit a1 --enabled")
        self.automations(self.getting, self.old)
        self.finds("old_automation_on")
        self.run_command("pause", "my-app")
        self.finds()
        write(f"{self.folder}/automations.json", "null")
        self.assertIn("Orca does not run", self.finds("orca_failed")[0]["what"])
