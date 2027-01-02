"""What `serve` writes to outside/github.json, against the stand-in fake_github.py."""
import contextlib
import datetime
import json
import os
import pathlib
import select
import shutil
import subprocess
import tempfile
import time
import unittest

import fake_world

HERE = pathlib.Path(__file__).resolve().parent
NAME = {"nameWithOwner": "OWNER/my-app"}
OWNER = {"__typename": "User", "login": "owner"}
BOT = {"__typename": "Bot", "login": "helper"}


def ago(**time_ago):
    return (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(**time_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


CREATED, CHANGED = ago(days=30), ago(hours=2)


def remark(n, **more):
    return {"id": f"R{n}", "author": BOT, "body": f"text {n}", "createdAt": CREATED, "updatedAt": CHANGED, "url": f"u{n}",
            "isMinimized": False, "state": "COMMENTED", "pullRequestReview": {"id": "V1"}, **more}


def thread(n, comments):
    return {"__typename": "PullRequestReviewThread", "id": f"T{n}", "isResolved": n == 1, "path": "src/a.py", "comments": comments}


def check_run(name, number, **more):
    return {"__typename": "CheckRun", "databaseId": 7, "name": name, "status": "COMPLETED", "conclusion": "FAILURE",
            "startedAt": CHANGED, "detailsUrl": "https://ci", "requiredBy": [number],
            "checkSuite": {"status": "COMPLETED", "conclusion": "FAILURE", "app": {"slug": "github-actions"},
                           "workflowRun": {"databaseId": 123, "event": "pull_request", "workflow": {"name": "check"}}}, **more}


def pull(number, state="OPEN", **more):
    closed = None if state == "OPEN" else more.get("updatedAt", CHANGED)
    return {"__typename": "PullRequest", "id": f"P{number}", "number": number, "url": f"https://pull/{number}", "title": f"PR {number}",
            "body": "", "state": state, "author": OWNER, "createdAt": CREATED, "updatedAt": CHANGED, "closedAt": closed,
            "mergedAt": closed if state == "MERGED" else None, "mergeCommit": {"oid": "abc"} if state == "MERGED" else None,
            "isDraft": False, "isCrossRepository": False, "headRefName": f"fix-{number}", "headRefOid": f"sha{number}", "headRepository": NAME,
            "repository": NAME, "baseRefName": "main", "baseRef": {"target": {"oid": "base"}}, "reviewDecision": None, "autoMergeRequest": None,
            "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "timelineItems": [], "assignedActors": [], "labels": [], "files": [{"path": "src/a.py"}],
            "closingIssuesReferences": [], "comments": [], "reviews": [], "reviewThreads": [], **more}


def issue(number, state="OPEN", **more):
    return {"__typename": "Issue", "id": f"I{number}", "number": number, "url": f"https://issue/{number}", "title": f"Issue {number}",
            "body": "", "state": state, "stateReason": None, "author": OWNER, "createdAt": CREATED, "updatedAt": CHANGED,
            "closedAt": None if state == "OPEN" else more.get("updatedAt", CHANGED), "timelineItems": [], "assignedActors": [], "labels": [],
            "closedByPullRequestsReferences": [], "comments": [], **more}


class Box(unittest.TestCase):
    """The box my-app in a home of its own, whose server reads the GitHub of the world."""
    maxDiff = None

    def setUp(self):
        self.folder = pathlib.Path(tempfile.mkdtemp())
        # A call of the killed server can still write here. The test-*.sh that runs this deletes what is left.
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        (self.folder / "bin").mkdir()
        (self.folder / "bin/gh").symlink_to(HERE / "fake_github.py")
        (self.folder / "home/.orca/bots").mkdir(parents=True)
        self.world_path = str(self.folder / "world")
        own = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "GITHUB_TOKEN")}
        self.env = {**own, "HOME": str(self.folder / "home"), "WORLD": self.world_path, "DARK_FACTORY_GATE_DIR": str(self.folder / "gate"),
                    "PATH": f"{self.folder}/bin:{os.environ['PATH']}"}
        self.box = self.folder / "home/.dark-factory/factories/my-app"
        self.file, self.failed = self.box / "outside/github.json", self.box / "outside/github_failed.json"
        self.write_world([], [])
        self.run_it("factory", "add", "OWNER/my-app", "--bot", "bot:abc")

    def write_world(self, pulls, issues, checks=None, fails=(), most_given=10000, tokens=None, hidden_from=(), slow=None, hooks=()):
        heads = {p["headRefOid"]: {"__typename": "Commit", "oid": p["headRefOid"], "statusCheckRollup":
                                   {"contexts": checks[p["number"]]} if p["number"] in (checks or {}) else None} for p in pulls}
        things = [*pulls, *issues, *(t for p in pulls for t in p["reviewThreads"])]
        world = {"calls": [], "hooks": list(hooks), "gh_fails": list(fails), "most_given": most_given, "tokens": tokens or {},
                 "hidden_from": list(hidden_from), "slow": slow, "by_id": {**heads, **{t["id"]: t for t in things}}, "github": {
            "rateLimit": {"cost": 1}, "repository": {
                "defaultBranchRef": {"name": "main"}, "visibility": "PRIVATE", "pullRequests": pulls, "issues": issues}}}
        if not os.path.exists(self.world_path):
            pathlib.Path(self.world_path).write_text("{}")
        with fake_world.changing(self.world_path) as known:
            known.clear()
            known.update(world)

    def write_sources(self, **sources):
        """Each as a source of the kind github with these items."""
        text = "sources:\n" + "".join(f"  {name}: {json.dumps({'kind': 'github', **items})}\n" for name, items in sources.items())
        (self.folder / "home/.dark-factory/config.yaml").write_text(text)

    def write_box(self, name, source, repository="OWNER/my-app", stations="harvest"):
        """Gives the file with what is on GitHub for this box."""
        box = self.folder / "home/.dark-factory/factories" / name
        box.mkdir(exist_ok=True)
        (box / "config.yaml").write_text(f"repository: {repository}\nsource: {source}\nbot: bot:abc\nstations:\n  {stations}:\n")
        return box / "outside/github.json"

    def run_it(self, *arguments):
        p = subprocess.run([os.environ["DARK_FACTORY_BUILT"], *arguments], env=self.env, capture_output=True, text=True, check=False)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout

    @contextlib.contextmanager
    def serving(self):
        """After it, the calls of the server have ended too, because one goes on, and writes, after its server is killed."""
        # The server and its calls inherit `held`. Once the last of them is gone, `ended` is at its end.
        ended, held = os.pipe()
        with open(ended, "rb") as ended, open(self.folder / "log", "w", encoding="utf-8") as log:
            server = subprocess.Popen([os.environ["DARK_FACTORY_BUILT"], "serve"], env=self.env, stdout=log, stderr=log, pass_fds=[held])
            os.close(held)
            try:
                yield
            finally:
                server.kill()
                server.wait()
                assert select.select([ended], [], [], 60)[0], "a call of the killed server still runs"

    def wait_for(self, done, seconds=60):
        until = time.monotonic() + seconds
        while not done():
            self.assertLess(time.monotonic(), until, (self.folder / "log").read_text())
            time.sleep(0.05)

    def read_once(self):
        """What a server that starts now reads first."""
        before = self.file.stat().st_mtime_ns if self.file.exists() else 0
        with self.serving():
            self.wait_for(lambda: self.file.exists() and self.file.stat().st_mtime_ns > before)
        return json.loads(self.file.read_text())

    def calls(self):
        return json.loads(pathlib.Path(self.world_path).read_text())["calls"]


class Reading(Box):
    def test_everything_that_the_stations_read_is_there(self):
        linked = {"repository": {"nameWithOwner": "OWNER/other"}, "headRepository": None}
        reopened = {"__typename": "ReopenedEvent", "createdAt": CHANGED, "actor": None}
        self.write_world([
            pull(41, body="Closes #12", isDraft=True, headRepository=None, baseRef=None, reviewDecision="APPROVED",
                 autoMergeRequest={"enabledAt": CHANGED}, timelineItems=[reopened], assignedActors=[BOT], labels=[{"name": "bug"}],
                 closingIssuesReferences=[{"number": 12, "repository": NAME}], comments=[remark(1, author=None)],
                 reviews=[remark(2, state="APPROVED"), remark(3, id="V1", state="PENDING", __typename="PullRequestReview",
                                                            comments=[{"body": "draft"}])],
                 reviewThreads=[thread(1, [remark(4, state="PENDING")])]),
            pull(40, "MERGED"), pull(39, "MERGED", updatedAt=ago(days=15)),
        ], [
            issue(12, author=BOT, assignedActors=[OWNER], labels=[{"name": "bug"}], comments=[remark(5)], closedByPullRequestsReferences=[pull(41)],
                  timelineItems=[{"__typename": "ClosedEvent", "createdAt": CREATED, "stateReason": "COMPLETED", "actor": OWNER}, reopened,
                                 {"__typename": "CrossReferencedEvent", "source": pull(9, body="Part of OWNER/my-app#12", **linked)},
                                 {"__typename": "CrossReferencedEvent", "source": issue(8)}]),
            issue(11, "CLOSED", stateReason="NOT_PLANNED"), issue(10, "CLOSED", updatedAt=ago(days=15)),
        ], {41: [check_run("test", 41), {"__typename": "StatusContext", "context": "verification", "state": "PENDING", "description": "Being verified",
                                         "targetUrl": "https://pull#automation-status=x", "requiredBy": []}]})
        file = self.read_once()
        self.assertEqual({k: v for k, v in file.items() if k not in ("pulls", "issues", "read_at")}, {
            "repository": "OWNER/my-app", "viewer": "owner", "default_branch": "main", "visibility": "PRIVATE"})
        self.assertRegex(file["read_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual([p["number"] for p in file["pulls"]], [40, 41])
        self.assertEqual([i["number"] for i in file["issues"]], [11, 12])

        def said(n, author=None, state=None, review=None, **more):
            return {"id": f"R{n}", "author": author, "body": f"text {n}", "created_at": CREATED, "updated_at": CHANGED, "url": f"u{n}",
                    "hidden": False, "state": state, "review": review, **more}

        owner, bot = {"login": "owner", "kind": "User"}, {"login": "helper", "kind": "Bot"}
        self.assertEqual(file["pulls"][1], {
            "number": 41, "url": "https://pull/41", "title": "PR 41", "body": "Closes #12", "state": "OPEN", "author": owner,
            "head": {"ref": "fix-41", "sha": "sha41"}, "base": {"ref": "main", "sha": None}, "draft": True, "fork": True,
            "created_at": CREATED, "updated_at": CHANGED, "closed_at": None, "merged_at": None, "merge_commit": None,
            "mergeable": "MERGEABLE", "merge_state": "CLEAN", "review": "APPROVED", "auto_merge": True, "reopened_at": CHANGED,
            "assignees": [bot], "labels": ["bug"], "files": ["src/a.py"], "files_total": 1, "closes": [{"repository": "OWNER/my-app", "number": 12}],
            "drafts": ["draft"], "comments": [said(1)], "reviews": [said(2, bot, "APPROVED"), said(3, bot, "PENDING", id="V1")],
            "threads": [{"id": "T1", "resolved": True, "path": "src/a.py", "comments": [said(4, bot, "PENDING", "V1")]}],
            "checks": [
                {"kind": "check_run", "id": 7, "name": "test", "url": "https://ci", "required": True, "status": "COMPLETED",
                 "conclusion": "FAILURE", "started_at": CHANGED, "state": None, "description": None, "app": "github-actions",
                 "workflow": "check", "event": "pull_request", "run": 123, "suite_status": "COMPLETED", "suite_conclusion": "FAILURE"},
                {"kind": "status", "id": None, "name": "verification", "url": "https://pull#automation-status=x", "required": False,
                 "status": None, "conclusion": None, "started_at": None, "state": "PENDING", "description": "Being verified", "app": None,
                 "workflow": None, "event": None, "run": None, "suite_status": None, "suite_conclusion": None}],
            "complete": True})
        merged = file["pulls"][0]
        self.assertEqual((merged["state"], merged["merge_commit"], merged["merged_at"]), ("MERGED", "abc", CHANGED))
        self.assertEqual([merged[k] for k in ("checks", "comments", "reviews", "threads")], [None] * 4)
        self.assertEqual(file["issues"][1], {
            "id": "I12", "number": 12, "url": "https://issue/12", "title": "Issue 12", "body": "", "state": "OPEN", "state_reason": None, "author": bot,
            "created_at": CREATED, "updated_at": CHANGED, "closed_at": None, "reopened_at": CHANGED, "assignees": [owner], "labels": ["bug"],
            "closed_by": [{"repository": "OWNER/my-app", "number": 41, "url": "https://pull/41", "state": "OPEN", "author": owner,
                           "fork": False, "body": ""}],
            "mentioned_by": [{"repository": "OWNER/other", "number": 9, "url": "https://pull/9", "state": "OPEN", "author": owner,
                              "fork": True, "body": "Part of OWNER/my-app#12"}],
            "events": [{"kind": "closed", "at": CREATED, "reason": "COMPLETED", "actor": "owner"},
                       {"kind": "reopened", "at": CHANGED, "reason": None, "actor": None}],
            "comments": [said(5, bot, None)], "complete": True})
        self.assertEqual(file["issues"][0]["state_reason"], "NOT_PLANNED")

    def many(self):
        """PR 1 has more than a page of everything, and there is more than a page of pull requests."""
        long = pull(1, files=[{"path": f"f{n}"} for n in range(250)], labels=[{"name": f"l{n}"} for n in range(101)],
                    comments=[remark(n) for n in range(150)], reviews=[remark(n) for n in range(120)],
                    reviewThreads=[thread(n, [remark(c) for c in range(51 if n in (0, 140) else 1)]) for n in range(145)])
        return [long, *(pull(n) for n in range(2, 46))], [issue(100, comments=[remark(n) for n in range(130)])], {
            1: [check_run(f"c{n}", 1) for n in range(130)]}

    def test_what_has_more_than_a_page_is_read_to_its_end(self):
        self.check_many(10000)

    def test_a_page_that_is_too_much_for_github_is_asked_for_in_smaller_ones(self):
        self.check_many(520)
        self.assertTrue(any("first: 5)" in c for c in self.calls()))

    def check_many(self, most_given):
        pulls, issues, checks = self.many()
        pulls[0]["reviewThreads"][140]["comments"] = [remark(n) for n in range(120)]
        self.write_world(pulls, issues, checks, most_given=most_given)
        file = self.read_once()
        self.assertEqual([(p["number"], p["complete"]) for p in file["pulls"]], [(n, True) for n in range(1, 46)])
        long = file["pulls"][0]
        self.assertEqual(long["files"], [f"f{n}" for n in range(250)])
        self.assertEqual([len(long[k]) for k in ("labels", "comments", "reviews", "threads", "checks")], [101, 150, 120, 145, 130])
        self.assertEqual([len(t["comments"]) for t in long["threads"]], [51] + [1] * 139 + [120] + [1] * 4)
        self.assertEqual([c["name"] for c in long["checks"]], [f"c{n}" for n in range(130)])
        self.assertTrue(all(c["required"] for c in long["checks"]))
        self.assertEqual((len(file["issues"][0]["comments"]), file["issues"][0]["complete"]), (130, True))

    def test_a_pull_request_that_cannot_be_read_to_its_end_is_not_complete(self):
        pulls, issues, checks = self.many()
        for list_of in ('node(id: "P1") { ... on PullRequest { found: files', 'node(id: "T0")', 'object(oid: "sha1") { ... on Commit'):
            self.write_world(pulls, issues, checks, [list_of])
            file = self.read_once()
            self.assertEqual([p["number"] for p in file["pulls"] if not p["complete"]], [1], list_of)
            self.assertFalse(self.failed.exists())
        self.write_world([pull(1, files=[{"path": "a"}, None]), pull(2)], issues, {}, ['node(id: "I100")'])
        file = self.read_once()
        self.assertEqual([p["complete"] for p in file["pulls"]], [False, True])
        self.assertFalse(file["issues"][0]["complete"])

    def test_a_pull_request_whose_files_github_does_not_give_is_the_only_one_not_complete(self):
        self.write_world([pull(1), pull(2), pull(3, "MERGED")], [])
        self.read_once()
        self.write_world([pull(1, files=None), pull(2, title="changed"), pull(3, "MERGED", files=None)], [issue(100)])
        with self.serving():
            self.wait_for(lambda: self.failed.exists() or len(json.loads(self.file.read_text())["issues"]) == 1)
        self.assertFalse(self.failed.exists(), self.failed.exists() and self.failed.read_text())
        file = json.loads(self.file.read_text())
        self.assertEqual([(p["number"], p["title"], p["files"], p["complete"]) for p in file["pulls"]], [
            (1, "PR 1", [], False), (2, "changed", ["src/a.py"], True), (3, "PR 3", [], False)])
        self.assertEqual([(i["number"], i["complete"]) for i in file["issues"]], [(100, True)])

    def test_a_read_that_fails_keeps_the_file_and_shows_in_the_status(self):
        self.write_world([pull(1)], [])
        self.read_once()
        before = self.file.read_bytes()
        self.write_world([pull(1), pull(2)], [], fails=["found: issues(states: OPEN"])
        with self.serving():
            self.wait_for(self.failed.exists)
        self.assertEqual(self.file.read_bytes(), before)
        said = self.run_it("status")
        self.assertRegex(said, r"- my-app: the pull requests and issues on GitHub could not be read \d+ s ago, and what was read \d+ s ago stays: "
                               r"gh: gh: API rate limit exceeded\.\n  Fix: check the network")
        self.write_world([pull(1), pull(2)], [])
        self.assertEqual(len(self.read_once()["pulls"]), 2)
        self.assertFalse(self.failed.exists())
        self.assertNotIn("on GitHub could not be read", self.run_it("status"))

    def test_the_next_read_asks_only_for_the_closed_ones_that_changed(self):
        self.write_world([pull(1), *(pull(n, "MERGED", updatedAt=ago(days=1, minutes=n)) for n in range(2, 70))], [issue(100)])
        with self.serving():
            self.wait_for(self.file.exists)
            first = self.file.stat().st_mtime_ns
            # All of them in 3 pages, and then what changed in the meantime.
            self.assertEqual(len([c for c in self.calls() if "pullRequests(states: [CLOSED, MERGED]" in c]), 4)
            self.write_world([pull(1, "MERGED", updatedAt=ago(seconds=1)), *(pull(n, "MERGED", updatedAt=ago(days=1, minutes=n)) for n in range(2, 70))],
                             [issue(100, "CLOSED", updatedAt=ago(seconds=1))])
            self.wait_for(lambda: self.file.stat().st_mtime_ns > first, 120)
        file = json.loads(self.file.read_text())
        self.assertEqual([p["state"] for p in file["pulls"]], ["MERGED"] * 69)
        self.assertEqual(file["issues"][0]["state"], "CLOSED")
        self.assertEqual(len([c for c in self.calls() if "pullRequests(states: [CLOSED, MERGED]" in c]), 1)

    def test_a_closed_one_that_could_not_be_read_to_its_end_is_complete_after_the_next_read(self):
        def closed(number, **more):
            return {"updatedAt": ago(days=1, minutes=number), **more}

        pulls = [pull(n, "MERGED", **closed(n)) for n in range(1, 31)]
        issues = [issue(n, "CLOSED", **closed(n)) for n in range(101, 131)]
        pulls[19]["files"] = [{"path": f"f{n}"} for n in range(250)]
        for i in (issues[19], issues[24]):
            i["comments"] = [remark(n) for n in range(130)]
        self.write_world(pulls, issues, fails=['node(id: "P20")', 'node(id: "I120")', 'node(id: "I125")'])

        def not_complete():
            file = json.loads(self.file.read_text())
            self.assertEqual((len(file["pulls"]), len(file["issues"])), (30, 30))
            return [x["number"] for x in [*file["pulls"], *file["issues"]] if not x["complete"]]

        with self.serving():
            self.wait_for(self.file.exists)
            first = self.file.stat().st_mtime_ns
            self.assertEqual(not_complete(), [20, 120, 125])
            # GitHub answers again, but somebody deleted an issue. That holds up none of the others.
            self.write_world(pulls, [i for i in issues if i["number"] != 125])
            self.wait_for(lambda: self.file.stat().st_mtime_ns > first, 120)
        self.assertEqual(not_complete(), [125])
        file = json.loads(self.file.read_text())
        self.assertEqual(file["pulls"][19]["files"], [f"f{n}" for n in range(250)])
        self.assertEqual(len(file["issues"][19]["comments"]), 130)
        self.assertFalse(self.failed.exists())
        # Only these are asked for again, and not every closed one.
        self.assertEqual([len([c for c in self.calls() if asked in c]) for asked in (
            "pullRequest(number: ", "issue(number: ", "pullRequests(states: [CLOSED, MERGED]", "issues(states: CLOSED")], [1, 2, 1, 1])

    def test_asking_again_may_use_up_the_time_without_failing_the_read(self):
        # The question for the last changes gives the first 10, and 20 is not among them.
        closed = [pull(n, "MERGED", updatedAt=ago(days=1, minutes=n)) for n in range(1, 31)]
        closed[19]["files"] = [{"path": f"f{n}"} for n in range(250)]
        self.write_sources(github={"every": "1s", "timeout": "10s"})
        self.write_world(closed, [], fails=['node(id: "P20")'])
        with self.serving():
            self.wait_for(self.file.exists)
            self.write_world([*closed, pull(31)], [], fails=['node(id: "P20")'], slow="pullRequest(number: 20)")
            self.wait_for(lambda: self.failed.exists() or len(json.loads(self.file.read_text())["pulls"]) == 31)
        self.assertFalse(self.failed.exists(), self.failed.exists() and self.failed.read_text())
        self.assertTrue(any("pullRequest(number: 20)" in c for c in self.calls()))
        self.assertEqual([p["number"] for p in json.loads(self.file.read_text())["pulls"] if not p["complete"]], [20])

    def read_while_38_changes(self, after, **changes):
        """Number 38 of 40 closed pull requests and of 40 closed issues, both changed right after the answer to the question for
        the `after` ones. It is on the second page of the closed ones until then."""
        closed = [(n, ago(days=1, minutes=n)) for n in range(1, 41)]
        states = {"pullRequests": {"closed": "[CLOSED, MERGED]", "open": "OPEN"}, "issues": {"closed": "CLOSED", "open": "OPEN"}}
        self.write_world([pull(n, "MERGED" if n % 2 else "CLOSED", updatedAt=at) for n, at in closed],
                         [issue(n, "CLOSED", updatedAt=at) for n, at in closed],
                         hooks=[{"at": [f"found: {kind}(states: {states[kind][after]}"], "changes": [kind, 38, {"updatedAt": ago(), **changes}]}
                                for kind in states])
        file = self.read_once()
        self.assertEqual(json.loads(pathlib.Path(self.world_path).read_text())["hooks"], [])
        there = {kind: {x["number"]: x for x in file[kind]} for kind in ("pulls", "issues")}
        self.assertEqual({kind: [n for n, _ in closed if n not in there[kind]] for kind in there}, {"pulls": [], "issues": []}, "missing")
        return [there[kind][38] for kind in there]

    def test_a_closed_one_that_changes_before_its_page_is_read_is_there(self):
        self.assertEqual([(x["state"], x["title"]) for x in self.read_while_38_changes("closed", title="changed")], [("CLOSED", "changed")] * 2)

    def test_one_that_is_opened_again_before_its_page_is_read_is_there_and_open(self):
        self.assertEqual([x["state"] for x in self.read_while_38_changes("closed", state="OPEN", closedAt=None)], ["OPEN"] * 2)

    def test_one_that_is_opened_again_after_the_open_ones_were_read_is_there(self):
        self.read_while_38_changes("open", state="OPEN", closedAt=None)

    def status_says(self, text):
        return text in self.run_it("status")

    def test_each_connection_is_read_with_its_own_login_and_no_token_shows(self):
        tokens = {login: f"secret-of-{login}" for login in ("my-login", "other-login", "login-of-the-server")}
        self.write_world([pull(1)], [], tokens=tokens)
        self.env["GH_TOKEN"] = tokens["login-of-the-server"]
        self.write_sources(mine={"connection": "my-login"}, other={"connection": "other-login"}, plain={})
        files = {"my-login": self.write_box("my-app", "mine"), "other-login": self.write_box("two", "other"),
                 "login-of-the-server": self.write_box("three", "plain")}
        with self.serving():
            self.wait_for(lambda: all(f.exists() for f in files.values()))
            self.wait_for(lambda: self.run_it("status").count("(can be read)") == 3)
        self.assertEqual({login: json.loads(f.read_text())["viewer"] for login, f in files.items()}, {login: login for login in files})
        shown = [(self.folder / "log").read_text(), self.run_it("status"), *self.calls()]
        shown += [f.read_text() for f in (self.folder / "home/.dark-factory").rglob("*") if f.is_file()]
        self.assertTrue(any("--user=my-login" in text for text in shown))
        for text in shown:
            self.assertNotIn("secret-of", text)

    def test_a_connection_without_a_login_shows_and_stops_no_other_box(self):
        self.write_world([pull(1)], [], tokens={"my-login": "secret-of-my-login"}, hidden_from=["owner"])
        self.write_sources(gone={"connection": "no-login"}, mine={"connection": "my-login"})
        self.write_box("my-app", "gone")
        other = self.write_box("two", "mine")
        with self.serving():
            self.wait_for(lambda: other.exists() and self.failed.exists())
            self.wait_for(lambda: self.status_says("(gh is not logged in as no-login)") and self.status_says("(can be read)"))
        self.assertFalse(self.file.exists())
        self.assertRegex(self.run_it("status"), r"- my-app: the pull requests and issues on GitHub could not be read \d+ s ago, and nothing was read before: "
                         r"gh gives no token for the connection no-login: no oauth token found for github\.com account no-login\.\n  Fix: .*gh auth status")

    def test_boxes_with_the_same_source_and_repository_share_one_read(self):
        self.write_world([pull(1)], [])
        two, wrong = self.write_box("two", "github", "owner/My-App"), self.write_box("wrong", "github", stations="harvst")

        def read_both():
            before = {f: f.stat().st_mtime_ns if f.exists() else 0 for f in (self.file, two)}
            with self.serving():
                self.wait_for(lambda: all(f.exists() and f.stat().st_mtime_ns > before[f] for f in before))
                self.wait_for(lambda: self.run_it("status").count("(can be read)") == 2)
            self.assertEqual(self.file.read_bytes(), two.read_bytes())
            return len(json.loads(two.read_text())["pulls"]), len([c for c in self.calls() if "viewer {" in c])

        self.assertEqual(read_both(), (1, 1))
        self.assertFalse(wrong.parent.exists())
        self.write_world([pull(1), pull(2)], [])
        self.write_box("two", "github", "owner/My-App", stations="harvst")
        self.assertEqual(read_both(), (2, 1))

    def test_a_read_that_takes_longer_than_the_timeout_fails_as_a_whole(self):
        pulls, issues, checks = self.many()
        for slow in ("viewer {", 'node(id: "P1")'):  # the first question, and one of a list that may stay incomplete
            self.write_sources(github={})
            self.write_world(pulls, issues, checks)
            self.read_once()
            before = self.file.read_bytes()
            self.assertFalse(self.failed.exists())
            self.write_sources(github={"timeout": "10s"})
            self.write_world(pulls, issues, checks, slow=slow)
            with self.serving():
                self.wait_for(self.failed.exists, 18)
            self.assertTrue(any(slow in c for c in self.calls()))
            self.assertEqual(self.file.read_bytes(), before)
            self.assertRegex(self.run_it("status"), r"what was read \d+ s ago stays: it took longer than the `timeout` of github, which is 10s\.\n"
                             r"  Fix: write a longer timeout below github in ~/\.dark-factory/config\.yaml, as in `timeout: 20s`")

    def test_a_short_interval_reads_again_well_before_a_minute(self):
        self.write_world([pull(1)], [])
        self.write_sources(github={"every": "1s"})
        with self.serving():
            self.wait_for(self.file.exists)
            first = self.file.stat().st_mtime_ns
            self.wait_for(lambda: self.file.stat().st_mtime_ns > first, 30)

    def test_a_read_that_fails_is_done_again_soon_also_with_a_long_interval(self):
        self.write_sources(github={"every": "24h"})
        self.write_world([pull(1)], [], fails=["viewer {"])
        with self.serving():
            self.wait_for(self.failed.exists)
            self.write_world([pull(1)], [])
            self.wait_for(lambda: self.file.exists() and not self.failed.exists(), 90)
