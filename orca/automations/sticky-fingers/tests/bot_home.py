"""A bot home with a fake GitHub and a fake Orca, for the tests of sticky-fingers. The scripts are reached through the link
that install.py makes, and each command runs as a process of its own, as dark-factory and the agent start it.
"""
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

TESTS = os.path.dirname(os.path.abspath(__file__))
FOLDER = os.path.dirname(TESTS)
sys.path.insert(0, os.path.join(FOLDER, "scripts"))
sys.path.insert(0, TESTS)
import fake_world  # noqa: E402
from merge_question import LATER, MERGE  # noqa: E402, F401

REPO = "example-org/example-app"
A, B = "a" * 40, "b" * 40
TEXT = {"changes": "保存の順番", "before": "消えることがある", "after": "消えない", "notes": "特になし"}


def check(name, conclusion="SUCCESS", required=True):
    return {"__typename": "CheckRun", "name": name, "isRequired": required, "startedAt": "2026-12-01T00:00:00Z",
            "status": "COMPLETED" if conclusion else "IN_PROGRESS", "conclusion": conclusion}


class BotHome(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home, bin_dir = os.path.join(tmp.name, "home"), os.path.join(tmp.name, "bin")
        self.state = os.path.join(self.home, "state", "sticky-fingers")
        self.world_path = os.path.join(tmp.name, "world.json")
        for folder in (bin_dir, os.path.join(self.home, "config", "automations"), os.path.join(self.home, "scripts")):
            os.makedirs(folder)
        for name in ("gh", "orca"):
            # test-reads: nothing
            os.symlink(os.path.join(TESTS, f"fake_{name}.py"), os.path.join(bin_dir, name))
        os.symlink(os.path.join(FOLDER, "scripts"), os.path.join(self.home, "scripts", "sticky-fingers"))
        self.config = os.path.join(self.home, "config", "automations", "sticky-fingers.yaml")
        self.configure(wait_minutes=0)
        with open(self.world_path, "w", encoding="utf-8") as f:
            json.dump({"prs": {}, "items": {}, "calls": [], "merged": []}, f)
        self.env = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}", FAKE_WORLD=self.world_path)
        self.text = os.path.join(tmp.name, "text.json")
        with open(self.text, "w", encoding="utf-8") as f:
            json.dump(TEXT, f)

    # ---- the world

    def configure(self, repositories=(REPO,), **settings):
        shutil.copy(os.path.join(FOLDER, "config.example.yaml"), self.config)
        with open(self.config, "w", encoding="utf-8") as f:
            f.write("repositories:\n" + "".join(f"  - {r}\n" for r in repositories)
                    + "".join(f"{key}: {value}\n" for key, value in settings.items()))

    def world(self):
        return fake_world.world(self.world_path)

    def pr(self, number, repo=REPO, **fields):
        """Adds a PR that waits for nothing but the owner's word, or changes one."""
        with self.world() as w:
            pr = w["prs"].setdefault(f"{repo}#{number}", {
                "number": number, "url": f"https://github.com/{repo}/pull/{number}", "title": f"PR {number}", "state": "OPEN",
                "isDraft": False, "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "baseRefName": "main",
                "headRefName": f"branch-{number}", "headRefOid": A, "isCrossRepository": False,
                "author": {"login": "someone"}, "autoMergeRequest": None, "timelineItems": {"nodes": []}, "checks": [check("ci")]})
            pr.update(fields)

    def reopen(self, number, at="2027-01-05T04:00:00Z"):
        self.pr(number, state="OPEN", timelineItems={"nodes": [{"createdAt": at}]})

    def set(self, **fields):
        with self.world() as w:
            w.update(fields)

    def says(self, words, item=1, actor="owner", **data):
        """A comment on the item, as the answer to its newest question unless data says another one."""
        with self.world() as w:
            events = w["items"][str(item)]["events"]
            asked = [e["id"] for e in events if "ask" in e["data"]]
            events.append({"id": f"e{len(events) + 1}", "kind": "commented", "actor": {"kind": actor},
                           "data": {"text": words, **({"answers": asked[-1]} if asked else {}), **data}})

    @property
    def merged(self):
        with self.world() as w:
            return w["merged"]

    def item(self, number=1):
        with self.world() as w:
            return w["items"][str(number)]

    def questions(self):
        """[(item, prompt)] of every question that the owner ever got."""
        with self.world() as w:
            return [(int(n), q["prompt"]) for n, entry in w["items"].items() for e in entry["events"] if "ask" in e["data"]
                    for q in e["data"]["ask"]["questions"]]

    def last_comment(self, item=1):
        return [e["data"]["text"] for e in self.item(item)["events"] if e["kind"] == "commented"][-1]

    def orca(self, *args, text=None):
        """What another station runs."""
        r = subprocess.run(["orca", "bot", "item", *map(str, args), "--json"], input=text, env=self.env, capture_output=True,
                           text=True, check=True, timeout=60)
        return json.loads(r.stdout)["result"]

    # ---- the commands

    def run_script(self, script, *args):
        # test-reads: orca/automations/sticky-fingers/scripts/
        return subprocess.run([sys.executable, f"scripts/sticky-fingers/{script}.py", "--home", self.home, *args],
                              cwd=self.home, env=self.env, capture_output=True, text=True, timeout=60)

    def ok(self, script, *args):
        r = self.run_script(script, *args)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def jobs(self, *flags):
        """{"<action> <N>": state} of a scan"""
        self.scanned = json.loads(self.ok("jobs", "scan", *flags))["jobs"]
        return {f"{j['action']} {j['subject'].get('pr', '-')}": j["state"] for j in self.scanned}

    def act(self, action, number, sha=A, repo=REPO):
        return self.run_script("actions", action, f"{repo}#{number}", *([] if action == "close" else [sha]),
                               *(["--text-file", self.text] if action == "ask" else []))

    def turn(self):
        """One minute of dark-factory: scan, take of every ready job, and the agent that does them. Returns the actions."""
        self.jobs()
        ready = [j["id"] for j in self.scanned if j["state"] == "ready"]
        if not ready:
            return []
        self.ok("jobs", "take", *ready)
        batch = json.loads(self.ok("state", "claim"))
        for job in batch["jobs"]:
            self.run_script("actions", job["action"], job["pr"], *([job["sha"]] if "sha" in job and job["action"] != "close" else []),
                            *(["--text-file", self.text] if job["action"] == "ask" else []))
        self.ok("state", "release", batch["generated_at"])
        return [j["action"] for j in batch["jobs"]]

    def turns(self, most=6):
        """Turns until there is nothing to start, also not what an agent that died left for a later try."""
        done = []
        for _ in range(most):
            actions = self.turn()
            done += actions
            if not actions and not self.later():
                break
        return done

    def later(self):
        """Lets the time pass that a job waits after an agent that did not finish it. False when none waits."""
        path = os.path.join(self.state, "ledger.json")
        with open(path, encoding="utf-8") as f:
            ledger = json.load(f)
        waits = [e["taken"] for e in ledger.values() if e["taken"]]
        old = [t for t in waits if t["at"] > "2020"]
        for taken in old:
            taken["at"] = "2020-01-01T00:00:00+00:00"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(ledger, f)
        return bool(old)

    def hours_ago(self, name, **time):
        """Makes a file of the state folder older."""
        at = (datetime.datetime.now() - datetime.timedelta(**time)).timestamp()
        os.utime(os.path.join(self.state, name), (at, at))
