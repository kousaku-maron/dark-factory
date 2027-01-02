"""What test-doctor.sh checks with the built command: a box that runs well, and then one thing after the other that is wrong."""
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

BUILT = os.environ["DARK_FACTORY_BUILT"]
ROOT = os.path.abspath(f"{os.path.dirname(__file__)}/../../..")
STATIONS = ("aerosmith", "harvest")
GH = """
import os, sys
if os.path.exists(os.environ["FAKES"] + "/logged-out"):
    sys.exit(4)
if os.path.exists(os.environ["FAKES"] + "/login-in-the-token") and "GH_TOKEN" not in os.environ:
    sys.exit(4)
if os.path.exists(os.environ["FAKES"] + "/no-graphql") and "graphql" in sys.argv:
    sys.exit("gh: no GraphQL for this token")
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
# Runs the jobs.py of a station, which here has nothing to do.
PYTHON = """
import os, sys
if os.path.exists(os.environ["FAKES"] + "/station-fails"):
    sys.exit("the state is broken")
print('{"max_workers": 1, "jobs": []}')
"""
ORCA = """
import json, os, sys
if sys.argv[1:] == ["bot", "list", "--json"]:
    print(json.dumps({"ok": True, "result": {"bots": [{"id": "abc", "name": "A bot"}]}}))
    sys.exit()
assert sys.argv[1:] == ["automations", "list", "--json"], sys.argv
with open(os.environ["FAKES"] + "/automations.json") as file:
    automations = json.load(file)
if automations is None:
    print(json.dumps({"ok": False, "error": {"code": "runtime_unavailable", "message": "Orca does not run"}}))
    sys.exit(1)
print(json.dumps({"id": "1", "ok": True, "result": {"automations": automations, "items": []}}))
"""
# As the install.sh of each Automation calls the installer.
INSTALL = """#!/bin/sh
here="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$here/../../lib/install.py" automation "$here" "$@"
"""


def write(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as file:
        file.write(text)
    os.chmod(path, mode)


def delete(path):
    os.unlink(path) if os.path.islink(path) else shutil.rmtree(path)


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
        for name, code in {"gh": GH, "orca": ORCA, "git": "", "python3": PYTHON}.items():
            write(f"{self.folder}/bin/{name}", f"#!{sys.executable}\n{code}", 0o755)
        self.install("1")
        write(f"{self.bot}/bot.json", '{"id": "abc", "name": "A bot"}')
        for station in STATIONS:
            source = f"{self.checkout}/orca/automations/{station}"
            write(f"{source}/scripts/jobs.py", "")
            write(f"{source}/skills/{station}/SKILL.md", f"---\nname: {station}\n---\n")
            os.makedirs(f"{self.bot}/scripts", exist_ok=True)
            os.symlink(f"{source}/scripts", f"{self.bot}/scripts/{station}")
            write(self.skill(station), f"---\nname: {station}\n---\n\nRead `{source}/skills/{station}/SKILL.md` and follow it.\n")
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

    def serve(self, without=None, **environment):
        """A server that read GitHub and asked each station once. `without` names a command that it does not find."""
        env = {**self.env, **environment}
        if without:
            env["PATH"] = f"{self.folder}/bin-without-{without}"
            os.makedirs(env["PATH"])
            for name in os.listdir(f"{self.folder}/bin"):
                if name != without:
                    os.symlink(f"{self.folder}/bin/{name}", f"{env['PATH']}/{name}")
        server = subprocess.Popen([self.program, "serve"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(server.wait)
        self.addCleanup(server.kill)
        until = time.monotonic() + 20
        while not self.has_read_all():
            self.assertLess(time.monotonic(), until, "the server did not read everything")
            time.sleep(0.05)
        return server

    def has_read_all(self):
        box = f"{self.home}/factories/my-app"
        try:
            with open(f"{self.home}/state.json") as state, open(f"{box}/jobs.json") as jobs:
                asked = [f["access"] for f in json.load(state)["factories"]] + [s["asked_at_seconds"] for s in json.load(jobs)["stations"]]
        except FileNotFoundError:
            return False
        return all(asked) and any(os.path.exists(f"{box}/outside/{name}.json") for name in ("github", "github_failed"))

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
        problem = self.finds("gh_not_logged_in")[0]
        self.assertEqual(problem["boxes"], ["my-app"])
        self.assertEqual(problem["what"], "my-app: OWNER/private: gh is not logged in as no-login.")
        self.assertIn(f"compare `connection` in {self.home}/config.yaml with the accounts that `gh auth status` lists", problem["fix"])
        self.assertIn("log in as no-login: gh auth login", problem["fix"])

    def test_the_server_does_not_find_gh(self):
        server = self.serve(without="gh")
        problem = self.finds("gh_missing")[0]
        self.assertEqual(problem["boxes"], ["my-app"])
        self.assertIn("the server could not read GitHub", problem["what"])
        self.assertIn("PATH of the server", problem["fix"])
        os.rename(f"{self.folder}/bin/gh", f"{self.folder}/gh")
        self.assertEqual(self.finds("gh_missing")[0]["boxes"], [])
        os.rename(f"{self.folder}/gh", f"{self.folder}/bin/gh")
        server.kill()
        server.wait()
        self.finds("server_not_running")

    def test_the_login_is_only_in_the_token_of_the_terminal(self):
        write(f"{self.folder}/login-in-the-token", "")
        self.serve()
        self.env["GH_TOKEN"] = "token-of-my-login"
        problem = self.finds("gh_not_logged_in")[0]
        self.assertEqual(problem["boxes"], ["my-app"])
        self.assertIn("env -u GH_TOKEN -u GITHUB_TOKEN gh auth login", problem["fix"])
        del self.env["GH_TOKEN"]
        self.assertEqual(self.finds("gh_not_logged_in")[0]["fix"], "gh auth login")

    def test_the_server_sees_the_repository_and_cannot_read_what_is_in_it(self):
        write(f"{self.folder}/no-graphql", "")
        self.serve()
        problem = self.finds("github_failed")[0]
        self.assertEqual(problem["boxes"], ["my-app"])
        self.assertIn("no GraphQL for this token", problem["what"])

    def test_the_server_does_not_find_python(self):
        server = self.serve(without="python3")
        problem = self.finds("python_missing")[0]
        self.about(problem, list(STATIONS), None)
        self.assertIn("PATH of the server", problem["fix"])
        os.rename(f"{self.folder}/bin/python3", f"{self.folder}/python3")
        self.assertEqual(self.finds("python_missing")[0]["boxes"], [])
        os.rename(f"{self.folder}/python3", f"{self.folder}/bin/python3")
        server.kill()
        server.wait()
        self.finds("server_not_running")

    def test_a_station_fails_for_the_server(self):
        write(f"{self.folder}/station-fails", "")
        self.serve()
        problems = self.finds("jobs_not_read", "jobs_not_read")
        for problem, station in zip(problems, STATIONS):
            self.about(problem, [station])
            self.assertIn("the state is broken", problem["what"])

    def test_a_station_with_a_long_interval_says_when_it_is_asked_again(self):
        write(f"{self.home}/factories/my-app/config.yaml",
              "repository: OWNER/my-app\nsource: github\nbot: bot:abc\nstations:\n  aerosmith:\n  harvest: {every: 15m}\n")
        write(f"{self.folder}/station-fails", "")
        server = self.serve()
        aerosmith, harvest = self.finds("jobs_not_read", "jobs_not_read")
        self.assertIn("usually within 1m, or at once when the server starts again", aerosmith["what"])
        self.assertIn("usually within 15m, or at once when the server starts again", harvest["what"])
        os.unlink(f"{self.folder}/station-fails")
        server.kill()
        server.wait()
        self.serve()
        until = time.monotonic() + 20
        while self.run_command("doctor").returncode:
            self.assertLess(time.monotonic(), until, "the new server did not ask every station at once")
            time.sleep(0.2)

    def test_a_station_without_its_script_is_one_problem(self):
        os.unlink(f"{self.bot}/scripts/harvest")
        write(f"{self.folder}/station-fails", "")
        self.serve()
        script, failed = self.finds("script_missing", "jobs_not_read")
        self.about(script, ["harvest"])
        self.about(failed, ["aerosmith"])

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
        source = f"{self.checkout}/orca/automations/harvest"
        os.rename(f"{source}/scripts", f"{source}/moved")
        script = self.finds("script_link_broken")[0]
        self.about(script, ["harvest"])
        self.assertIn(f"delete '{self.bot}/scripts/harvest'. Then ", script["fix"])
        os.unlink(f"{self.bot}/scripts/harvest")
        script = self.finds("script_missing")[0]
        self.about(script, ["harvest"])
        self.assertIn(f"orca/automations/harvest/install.sh '{self.bot}' --bot 'A bot' ", script["fix"])
        os.symlink(f"{source}/moved", f"{self.bot}/scripts/harvest")
        os.unlink(f"{source}/skills/harvest/SKILL.md")
        skill = self.finds("skill_link_broken")[0]
        self.about(skill, ["harvest"])
        self.assertIn(f"delete '{self.bot}/skills/harvest'. Then ", skill["fix"])
        os.unlink(self.skill("harvest"))
        self.about(self.finds("skill_missing")[0], ["harvest"])
        self.config("OWNER/my-app", bot="bot:nobody")
        problem = self.finds("bot_missing")[0]
        self.about(problem, list(STATIONS), "bot:nobody")

    def move_the_checkout(self, name):
        os.rename(self.checkout, f"{self.folder}/{name}")
        self.checkout = f"{self.folder}/{name}"

    def do_what_it_says(self, problem):
        """Deletes what the fix names, and runs its command once in the checkout."""
        to_delete, _, install = problem["fix"].rpartition(". Then ")
        for path in [word for word in shlex.split(to_delete) if word not in ("delete", "and")]:
            delete(path)
        ran = subprocess.run(shlex.split(install.partition("may add: ")[2]), cwd=self.checkout, capture_output=True, text=True, timeout=60,
                             env=dict(self.env, PATH=f"{self.folder}/bin-to-install:{os.environ['PATH']}"))
        self.assertEqual(ran.returncode, 0, (problem, ran.stderr))

    def test_one_fix_puts_a_station_right_after_the_checkout_moved(self):
        self.serve()
        write(f"{self.folder}/bin-to-install/orca", f"#!{sys.executable}\n{ORCA}", 0o755)
        os.makedirs(f"{self.checkout}/orca/lib")
        # test-reads: orca/lib/install.py
        shutil.copy(f"{ROOT}/orca/lib/install.py", f"{self.checkout}/orca/lib")
        for station in STATIONS:
            source = f"{self.checkout}/orca/automations/{station}"
            write(f"{source}/install.sh", INSTALL, 0o755)
            write(f"{source}/prompt.md", "x")
            write(f"{source}/automation.json", json.dumps({"name": station, "displayName": station, "trigger": {"schedule": "* * * * *"},
                                                           "timezone": "{timezone}", "inputs": {"timezone": {"description": "x"}}}))
        self.automations(self.getting, *[dict(automation(station, None, enabled=False), name=station) for station in STATIONS])

        self.move_the_checkout("moved")
        aerosmith, harvest = self.finds("script_link_broken", "script_link_broken")
        self.about(aerosmith, ["aerosmith"])
        self.about(harvest, ["harvest"])
        self.do_what_it_says(harvest)
        self.about(self.finds("script_link_broken")[0], ["aerosmith"])
        self.do_what_it_says(aerosmith)
        self.finds()

        for gone, name in {"scripts": "skill_link_broken", "skills": "script_link_broken"}.items():
            with self.subTest(f"{gone}/harvest is not there, and the other one is broken"):
                self.move_the_checkout(f"moved-without-{gone}")
                delete(f"{self.bot}/{gone}/harvest")
                aerosmith, harvest = self.finds("script_link_broken", name)
                self.do_what_it_says(harvest)
                self.do_what_it_says(aerosmith)
                self.finds()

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
