"""What test-stuck.sh checks with the built command about pull requests and issues, and the factory that it checks it in."""
import json
import os
import select
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

import fake_world

HERE = os.path.dirname(os.path.abspath(__file__))
BUILT = os.environ["DARK_FACTORY_BUILT"]
RERUN, RETRY, CLOSE_PR, CLOSE_ISSUE, LEAVE = (
    "CI をもう一度流す", "もう一度直させる", "PR を閉じる", "issue を閉じる", "このまま置く")
CLOSED_7 = "PATCH repos/OWNER/my-app/pulls/7 state=closed"
RERAN_70 = "POST repos/OWNER/my-app/actions/runs/70/rerun"
WITHDRAWN = "聞いた後に状態が変わった"
# The files in which the server writes what it found: of pull requests and issues, and of CI on the default branch.
LOOKS = ("stuck", "main_ci")


def check(number, conclusion, run=70, name="test"):
    return {"id": number, "name": name, "status": "COMPLETED" if conclusion else "IN_PROGRESS", "conclusion": conclusion,
            "started": "2026-01-01T00:00:00Z", "suite": {"app": {"slug": "github-actions"}, "run": {
                "id": run, "event": "pull_request", "workflow": {"name": "CI"}}}}


def pull(number, *checks, **changes):
    return {"number": number, "title": f"Change {number}", "state": "OPEN", "is_draft": False, "is_fork": False,
            "sha": f"{number:07x}", "mergeable": "MERGEABLE", "review": None, "auto_merge": None, "reopened": {"nodes": []},
            "checks": list(checks) or [check(number * 100, "SUCCESS", run=number * 10)], **changes}


def job(number, state="ready", **changes):
    return {"id": f"fix-{number}", "action": "fix", "subject": {"repository": "OWNER/my-app", "pr": number}, "state": state,
            "priority": 1, "needs_worker": True, "pr_access": "changes", "waits_for_owner": False, **changes}


CANCELLED = check(701, "CANCELLED")
STUCK_ISSUE = {"id": "aerosmith.stuck/OWNER/my-app/issue-5", "subject": {"repository": "OWNER/my-app", "issue": 5},
               "version": "stopped//", "reason": "somebody else works on it"}
TELL = {"id": "tell", "action": "tell", "subject": {}, "state": "ready", "priority": 0, "needs_worker": False,
        "pr_access": "none", "waits_for_owner": False}
# A station that stopped names the first repository of its settings, and leaves out the jobs of all of them.
STOP = dict(TELL, id="moody-blues.tell/stop", subject={"repository": "OWNER/other"})


class Factory:
    """A box with two stations in a home of its own. Only aerosmith knows `stuck` and `retry`."""

    def __init__(self, folder):
        self.folder = folder
        self.home = f"{folder}/home"
        self.box = f"{folder}/dark-factory/factories/my-app"
        self.world_path = f"{folder}/world.json"
        os.makedirs(f"{folder}/bin")
        for name in ("gh", "orca"):
            shutil.copy(f"{HERE}/fake_{name}.py", f"{folder}/bin/{name}")
            os.chmod(f"{folder}/bin/{name}", 0o755)
        os.makedirs(f"{folder}/proc/pressure")
        for name, text in {"meminfo": "MemAvailable: 67108864 kB", "pressure/memory": "some avg10=0.00 avg60=0.00 avg300=0.00 total=0",
                           "loadavg": "0.10 0.10 0.10 1/100 100"}.items():
            write(f"{folder}/proc/{name}", text + "\n")
        bot = f"{self.home}/.orca/bots/a"
        for station in ("aerosmith", "moody-blues"):
            os.makedirs(f"{bot}/scripts/{station}")
            shutil.copy(f"{HERE}/fake_station.py", f"{bot}/scripts/{station}/jobs.py")
        write(f"{bot}/bot.json", '{"id": "abc", "name": "a"}')
        write(self.world_path, json.dumps({
            "pulls": {}, "issues": {}, "items": {}, "calls": [], "writes": [], "hooks": [], "gh_fails": [], "orca_is_down": False,
            "workflows": [], "open_issues": [], "has_issues": True, "dispatches": {}, "chats": {},
            "stations": {"aerosmith": {"max_workers": 4, "jobs": [], "stuck": []}, "moody-blues": {"max_workers": 4, "jobs": []}}}))
        self.env = dict(os.environ, HOME=self.home, WORLD=self.world_path, PATH=f"{folder}/bin:{os.environ['PATH']}",
                        PYTHONPATH=HERE, DARK_FACTORY_HOME=f"{folder}/dark-factory",
                        DARK_FACTORY_GATE_DIR=f"{folder}/gate", DARK_FACTORY_GATE_PROC=f"{folder}/proc")
        self.run("factory", "add", "OWNER/my-app", "--bot", "bot:abc")
        write(f"{self.box}/config.yaml", 'repository: OWNER/my-app\nsource: github\nbot: "bot:abc"\nstations:\n  aerosmith:\n  moody-blues:\n')
        self.run("resume", "my-app")

    def add_box_of_other(self):
        """A box for OWNER/other with the same station of the same bot, which has the answers that the first box has."""
        self.run("factory", "add", "OWNER/other", "--bot", "bot:abc")
        box = f"{self.folder}/dark-factory/factories/other"
        write(f"{box}/config.yaml", 'repository: OWNER/other\nsource: github\nbot: "bot:abc"\nstations:\n  moody-blues:\n')
        self.run("resume", "other")
        self.serve_until(lambda: os.path.exists(f"{box}/jobs.json") and all(s["read_at_seconds"] for s in read(f"{box}/jobs.json")["stations"]))

    def run(self, *args):
        return subprocess.run([BUILT, *args], env=self.env, capture_output=True, text=True, timeout=60)

    def next(self, *more, bot="bot:abc"):
        """What the bot reads, or "" when it has nothing to do."""
        ran = self.run("job", "next", "--bot", bot, *more)
        assert ran.returncode in (0, 1, -signal.SIGKILL), ran
        self.said = ran.stderr
        return ran.stdout if ran.returncode == 0 else ""

    def change(self):
        return fake_world.changing(self.world_path)

    @property
    def world(self):
        return read(self.world_path)

    def file(self, name):
        return read(f"{self.box}/{name}.json")

    def rewrite(self, name, change):
        value = self.file(name)
        change(value)
        write(f"{self.box}/{name}.json", json.dumps(value))

    def serve_until(self, is_done):
        """Returns when the server and its calls have ended, because a call goes on, and writes, after its server is killed."""
        log = f"{self.folder}/serve.log"
        # The server and its calls inherit `held`. Once the last of them is gone, `ended` is at its end.
        ended, held = os.pipe()
        with open(ended, "rb") as ended, open(log, "w") as said:
            server = subprocess.Popen([BUILT, "serve"], env=self.env, stdout=said, stderr=said, pass_fds=[held])
            os.close(held)
            try:
                until = time.monotonic() + 20
                while not is_done():
                    assert time.monotonic() < until and server.poll() is None, open(log).read()
                    time.sleep(0.02)
            finally:
                server.kill()
                server.wait()
                assert select.select([ended], [], [], 60)[0], "a call of the killed server still runs"

    def ask_stations(self):
        if os.path.exists(f"{self.box}/jobs.json"):
            self.rewrite("jobs", lambda jobs: [s.update(asked_at_seconds=0) for s in jobs["stations"]])
        self.serve_until(lambda: os.path.exists(f"{self.box}/jobs.json")
                         and all(s["asked_at_seconds"] for s in self.file("jobs")["stations"]))

    def look(self, minutes=5):
        """A look of the server at GitHub and at the open items, this long after the last one. Returns when that one was."""
        last = int(time.time()) - minutes * 60 - 1
        for name in LOOKS:
            if os.path.exists(f"{self.box}/{name}.json"):
                self.rewrite(name, lambda watch: watch.update(looked_at_seconds=last))
        calls, started = len(self.world["calls"]), int(time.time())
        items = [q["state"]["open"]["item"] for q in self.questions() if "open" in q["state"]]

        def is_done():
            if any(not os.path.exists(f"{self.box}/{name}.json") or self.file(name)["looked_at_seconds"] < started for name in LOOKS):
                return False
            shown = [c.split()[2] for c in self.world["calls"][calls:] if c.startswith("orca show")]
            # The server writes down what it saw right after its last call.
            is_quiet = time.time() - os.stat(self.world_path).st_mtime > 0.5
            return is_quiet and (self.world["orca_is_down"] or all(str(item) in shown for item in items))

        self.serve_until(is_done)
        return last

    def turn(self, minutes=5):
        self.ask_stations()
        self.look(minutes)

    def questions(self):
        return self.file("questions") if os.path.exists(f"{self.box}/questions.json") else []

    def after_an_hour(self):
        """Lets what is stuck now be so for an hour, and looks again."""
        self.turn()
        for name in LOOKS:
            self.rewrite(name, lambda watch: [w.update(quiet_seconds=3600) for w in watch["watched"]])
        self.look()

    def ten_minutes_later(self):
        self.rewrite("questions", lambda questions: [q.update(tried_at_seconds=q["tried_at_seconds"] - 600) for q in questions])

    def an_hour_after_the_question(self):
        """An hour after a question ended that may be asked again. One that the owner ended stays so."""
        self.rewrite("questions", lambda questions: [
            q["state"]["over"].update(at_seconds=int(time.time()) - 3600) for q in questions if "over" in q["state"]])

    def say(self, text, item=1, actor="owner", **data):
        with self.change() as world:
            fake_world.add_event(world, item, actor, text, **data)

    def item(self, number=1):
        return self.world["items"][str(number)]

    def asked(self, number=1):
        """The question that the item has now: its options."""
        return [[o["label"] for o in e["data"]["ask"]["questions"][0]["options"]]
                for e in self.item(number)["events"] if (e["data"] or {}).get("ask")]


def read(path):
    with open(path) as file:
        return json.load(file)


def write(path, text):
    with open(path, "w") as file:
        file.write(text)


class Case(unittest.TestCase):
    def factory(self, *pulls, issue=None, jobs=()):
        folder = tempfile.mkdtemp()
        # A call of the killed server can still write here. test-stuck.sh deletes what is left.
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        f = Factory(folder)
        with f.change() as world:
            world["pulls"] = {str(p["number"]): p for p in pulls}
            world["stations"]["moody-blues"]["jobs"] = list(jobs)
            if issue:
                world["stations"]["aerosmith"]["stuck"] = [issue]
                world["issues"] = {"5": "open"}
        return f

    def asked_about(self, *pulls, **more):
        """A factory that just asked about its one stuck pull request or issue, on item 1."""
        f = self.factory(*pulls, **more)
        f.after_an_hour()
        self.assertIn("Asked on item 1", f.next())
        return f

    def assert_a_look_adds_the_time_since_the_last(self, f, name):
        """Takes the time of the look from the server, because how long it takes to start depends on the machine."""
        [before] = f.file(name)["watched"]
        last = f.look(minutes=8)
        watch = f.file(name)
        [after] = watch["watched"]
        self.assertEqual(after["quiet_seconds"] - before["quiet_seconds"], watch["looked_at_seconds"] - last)

    def assert_left(self, f, item=1):
        """Nothing was done, and the question stays."""
        self.assertEqual(f.world["writes"], [])
        self.assertIsNone(f.item(item)["item"]["closedAt"])

    def assert_withdrawn(self, f):
        self.assertEqual(f.world["writes"], [])
        self.assertIn(WITHDRAWN, f.item()["reason"])


class Serving(Case):
    def test_no_call_of_a_killed_server_is_left(self):
        f = self.factory()
        calls = f"{f.folder}/calls"
        write(f"{f.folder}/bin/gh", f"#!/bin/sh\necho began >>'{calls}'\nsleep 1\necho ended >>'{calls}'\n")
        f.serve_until(lambda: os.path.exists(calls))
        with open(calls) as file:
            said = file.read().split()
        self.assertEqual(said.count("ended"), said.count("began"), said)


class Asking(Case):
    def test_a_pull_request_is_asked_about_after_an_hour_and_only_once(self):
        f = self.factory(pull(7, CANCELLED))
        f.turn()
        self.assertEqual(f.next("--peek"), "")
        self.assert_a_look_adds_the_time_since_the_last(f, "stuck")
        self.assertEqual(f.next(), "")
        f.after_an_hour()
        self.assertIn("something to ask the owner", f.next("--peek"))
        self.assertEqual(f.world["items"], {})
        self.assertEqual(f.next(bot="bot:other"), "")
        self.assertIn("Asked on item 1 about OWNER/my-app#7", f.next())
        self.assertEqual(f.asked(), [[RERUN, CLOSE_PR, LEAVE]])
        item = f.item()["item"]
        self.assertEqual((item["title"], item["status"]), ("止まっている PR: OWNER/my-app#7", "needs-you"))
        self.assertIn("CI がキャンセルされたまま: test", f.item()["events"][1]["data"]["text"])
        f.after_an_hour()
        self.assertEqual(f.next(), "")
        self.assertEqual((len(f.world["items"]), len(f.asked()), f.world["writes"]), (1, 1, []))

    def test_what_a_station_has_or_what_is_no_work_is_not_asked_about(self):
        f = self.factory(
            pull(1, is_draft=True), pull(2, is_fork=True), pull(3, check(300, None)), pull(4), pull(5), pull(6), pull(7),
            jobs=[job(4), job(5, "running"), job(6, "asking"), job(7, "blocked", pr_access="reads", reason="it waits")])
        f.after_an_hour()
        self.assertEqual(f.file("stuck")["watched"], [])
        self.assertEqual(f.next("--peek"), "Run these skills one at a time, in this order: /moody-blues\n")

    def test_every_pull_request_is_looked_at_and_a_cancelled_one_also_when_it_has_a_job_that_waits(self):
        f = self.factory(*[pull(n) for n in range(1, 6)], pull(7, CANCELLED),
                         jobs=[*[job(n, "running") for n in range(1, 5)], job(7, "blocked", pr_access="reads", reason="its checks failed")])
        f.after_an_hour()
        said = f.next()
        self.assertEqual(said.count("Asked on item"), 2, said)
        self.assertEqual(f.asked(1), [[CLOSE_PR, LEAVE]])
        self.assertIn("its checks failed", f.item(2)["events"][1]["data"]["text"])

    def test_a_pull_request_that_the_owner_already_decided_about_is_not_asked_about(self):
        f = self.factory(pull(7), jobs=[job(7, "asking", needs_worker=False, waits_for_owner=True)])
        f.turn()
        with f.change() as world:
            world["stations"]["moody-blues"]["jobs"] = []
        f.after_an_hour()
        self.assertEqual(f.next(), "")
        with f.change() as world:
            world["pulls"]["7"]["sha"] = "abc"
        f.after_an_hour()
        self.assertIn("Asked on item 1", f.next())

    def test_a_hold_does_not_undo_what_the_owner_decided(self):
        question = job(7, "asking", id="merge-7", needs_worker=False, waits_for_owner=True)
        on_hold = job(7, "blocked", waits_for_owner=True, reason="it is on hold")

        def decided_and_held(*looks):
            f = self.factory(pull(7))
            for jobs in looks:
                with f.change() as world:
                    world["stations"]["moody-blues"]["jobs"] = jobs
                f.turn()
            return f

        def is_cancelled(world):
            world["pulls"]["7"]["checks"] = [CANCELLED]

        def has_a_new_commit(world):
            world["pulls"]["7"]["sha"] = "abc"

        for name, looks in {"answered before the hold": ([question], [], [on_hold], []),
                            "answered during the hold": ([question], [question, on_hold], [on_hold], [])}.items():
            for change in (is_cancelled, has_a_new_commit):
                with self.subTest(name, then=change.__name__):
                    f = decided_and_held(*looks)
                    f.after_an_hour()
                    self.assertEqual(f.next(), "")
                    self.assertEqual(f.world["items"], {})
                    with f.change() as world:
                        change(world)
                    f.after_an_hour()
                    self.assertIn("Asked on item 1", f.next())
        with self.subTest("work that could start came and went"):
            f = decided_and_held([question], [on_hold], [job(7)], [])
            f.after_an_hour()
            self.assertIn("Asked on item 1", f.next())

    def test_nothing_is_asked_while_a_station_cannot_say(self):
        def breaks(f):
            with f.change() as world:
                world["stations"]["moody-blues"]["broken"] = True

        def tells(f):
            with f.change() as world:
                world["stations"]["moody-blues"]["jobs"] = [TELL]

        def stops_and_names_another_repository(f):
            with f.change() as world:
                world["stations"]["moody-blues"]["jobs"] = [STOP]

        for cannot_say in (breaks, tells, stops_and_names_another_repository):
            with self.subTest(cannot_say.__name__):
                f = self.factory(pull(7, CANCELLED))
                f.after_an_hour()
                cannot_say(f)
                f.ask_stations()
                self.assertNotIn("itself", f.next())
                f.look(minutes=10)
                self.assertNotIn("itself", f.next())
                self.assertEqual(f.world["items"], {})
        f = self.factory(pull(7, CANCELLED))
        f.after_an_hour()
        f.rewrite("jobs", lambda jobs: jobs["stations"][0].update(read_at_seconds=int(time.time()) - 3600))
        self.assertEqual(f.next(), "")
        f.ask_stations()
        self.assertIn("Asked on item 1", f.next())

    def test_the_time_of_a_stop_that_names_another_repository_does_not_count(self):
        for state in ("ready", "running", "asking"):
            with self.subTest(state):
                f = self.factory(pull(7), jobs=[dict(STOP, state=state)])
                f.turn()
                f.look(minutes=10)
                self.assertEqual(f.file("stuck")["watched"], [])
                with f.change() as world:
                    world["stations"]["moody-blues"]["jobs"] = []
                f.turn()
                self.assertEqual([w["quiet_seconds"] for w in f.file("stuck")["watched"]], [0])
                f.after_an_hour()
                self.assertIn("Asked on item 1", f.next())

    def test_a_stop_goes_out_once_for_all_boxes_and_also_without_a_box_of_the_repository_that_it_names(self):
        for has_box_of_other in (True, False):
            with self.subTest(has_box_of_other=has_box_of_other):
                f = self.factory(pull(7), jobs=[STOP])
                f.ask_stations()
                if has_box_of_other:
                    f.add_box_of_other()
                self.assertEqual(f.next(), "Run these skills one at a time, in this order: /moody-blues\n")
                self.assertEqual(f.next(), "")
                self.assertEqual([c for c in f.world["calls"] if " take " in c], [f"moody-blues take {STOP['id']}"])

    def test_an_old_look_and_a_paused_box_ask_nothing(self):
        f = self.factory(pull(7, CANCELLED))
        f.after_an_hour()
        f.rewrite("stuck", lambda watch: watch.update(looked_at_seconds=int(time.time()) - 3600))
        self.assertEqual(f.next(), "")
        f.look()
        f.run("pause", "my-app")
        self.assertEqual(f.next(), "")
        f.run("resume", "my-app")
        self.assertIn("Asked on item 1", f.next())

    def test_a_question_that_fails_is_tried_again_later_and_asked_once(self):
        for at in (["orca add"], ["orca set"]):
            with self.subTest(at=at):
                f = self.factory(pull(7, CANCELLED))
                f.after_an_hour()
                with f.change() as world:
                    world["hooks"] = [{"at": at, "kill": True}]
                self.assertEqual(f.next(), "")
                self.assertEqual(f.next("--peek"), "")
                f.ten_minutes_later()
                self.assertIn("Asked on item 1", f.next())
                self.assertEqual((len(f.world["items"]), len(f.asked())), (1, 1))
        f = self.factory(pull(7, CANCELLED))
        f.after_an_hour()
        with f.change() as world:
            world["orca_is_down"] = True
        self.assertEqual(f.next(), "")
        self.assertIn("Orca does not run", f.said)

    def test_two_at_once_ask_once(self):
        f = self.factory(pull(7, CANCELLED))
        f.after_an_hour()
        both = [subprocess.Popen([BUILT, "job", "next", "--bot", "bot:abc"], env=f.env, stdout=subprocess.PIPE, text=True) for _ in "ab"]
        said = "".join(p.communicate(timeout=60)[0] for p in both)
        self.assertEqual(said.count("Asked on item"), 1)
        self.assertEqual((len(f.world["items"]), len(f.asked())), (1, 1))

    def test_a_broken_questions_file_stops_the_questions_and_no_job(self):
        f = self.asked_about(pull(7, CANCELLED))
        with f.change() as world:
            world["stations"]["moody-blues"]["jobs"] = [job(8)]
        f.ask_stations()
        write(f"{f.box}/questions.json", "[{")
        self.assertEqual(f.next(), "Run these skills one at a time, in this order: /moody-blues\n")
        self.assertIn("questions.json is broken", f.said)
        os.unlink(f"{f.box}/questions.json")
        f.next()
        self.assertEqual((len(f.world["items"]), len(f.asked())), (1, 1))


class Answers(Case):
    def answer(self, f, text, **data):
        f.say(text, **data)
        f.look()
        return f.next()

    def test_rerun(self):
        f = self.asked_about(pull(7, CANCELLED, check(702, "FAILURE", run=71, name="lint"), check(703, "SUCCESS", run=72, name="docs")))
        self.assertIn("Closed item 1", self.answer(f, RERUN, answers="e2"))
        self.assertEqual(f.world["writes"], [RERAN_70, RERAN_70.replace("70", "71")])
        self.assertEqual(f.item()["reason"], "CI をもう一度流した")
        f.after_an_hour()
        self.assertEqual(f.next(), "")
        with f.change() as world:
            world["pulls"]["7"]["checks"] = [check(801, "CANCELLED")]
        f.after_an_hour()
        self.assertIn("Asked on item 2", f.next())

    def test_close_a_pull_request(self):
        f = self.asked_about(pull(7, CANCELLED), pull(8, is_draft=True))
        self.answer(f, CLOSE_PR)
        self.assertEqual(f.world["writes"], [CLOSED_7])
        self.assertEqual(f.item()["reason"], "PR を閉じた")
        f.after_an_hour()
        self.assertEqual(f.next(), "")

    def test_leave_by_answer_or_by_closing_the_item(self):
        for by_closing in (False, True):
            with self.subTest(by_closing=by_closing):
                f = self.asked_about(pull(7, CANCELLED))
                if by_closing:
                    with f.change() as world:
                        world["items"]["1"]["item"]["closedAt"] = 1
                else:
                    f.say(LEAVE)
                f.look()
                f.next()
                self.assertIsNotNone(f.item()["item"]["closedAt"])
                f.after_an_hour()
                self.assertEqual(f.next(), "")
                with f.change() as world:
                    world["pulls"]["7"]["sha"] = "abc"
                f.after_an_hour()
                self.assertIn("Asked on item 2", f.next())
                self.assertEqual(f.world["writes"], [])

    def test_an_issue_goes_back_to_its_station_and_is_asked_about_again_when_that_gives_it_up_again(self):
        f = self.asked_about(issue=STUCK_ISSUE)
        self.assertEqual(f.asked(), [[RETRY, CLOSE_ISSUE, LEAVE]])
        self.assertIn("somebody else works on it", f.item()["events"][1]["data"]["text"])
        self.answer(f, RETRY)
        self.assertEqual(f.world["writes"], [f"aerosmith retry {STUCK_ISSUE['id']}"])
        f.after_an_hour()
        self.assertEqual(f.next(), "")
        with f.change() as world:
            world["stations"]["aerosmith"]["stuck"] = [dict(STUCK_ISSUE, version="stopped//later")]
        f.after_an_hour()
        self.assertIn("Asked on item 2", f.next())

    def test_close_an_issue(self):
        f = self.asked_about(issue=STUCK_ISSUE)
        self.answer(f, CLOSE_ISSUE)
        self.assertEqual(f.world["writes"], ["PATCH repos/OWNER/my-app/issues/5 state=closed state_reason=not_planned"])


class NothingIsDone(Case):
    """Closing and starting CI cannot be taken back, so each of these has the state broken on purpose."""

    def test_without_an_answer_that_is_one_of_the_choices(self):
        said = {"nothing": [], "other words": [("PR を閉じる？ まだ待って", "owner")], "what was not offered": [(RETRY, "owner")],
                "the bot says it": [(CLOSE_PR, "bot")], "taken back": [(CLOSE_PR, "owner"), ("やっぱり待って", "owner")]}
        for name, events in said.items():
            with self.subTest(name):
                f = self.asked_about(pull(7, CANCELLED))
                for text, actor in events:
                    f.say(text, actor=actor)
                f.look()
                self.assertEqual(f.next(), "")
                # Also when the file of the server says that there is an answer.
                f.rewrite("stuck", lambda watch: watch.update(answered=[{"item": 1, "choice": "close"}]))
                f.next()
                self.assert_left(f)

    def test_when_the_answer_is_to_another_question(self):
        f = self.asked_about(pull(7, CANCELLED))
        f.say(CLOSE_PR, answers="e99")
        f.say(CLOSE_PR, actor="bot", ask={"context": "about something else", "questions": [
            {"prompt": "?", "options": [{"label": CLOSE_PR}]}]})
        f.say(CLOSE_PR)
        f.rewrite("stuck", lambda watch: watch.update(answered=[{"item": 1, "choice": "close"}]))
        f.next()
        self.assert_left(f)

    def test_when_the_answer_is_taken_back_while_github_is_asked(self):
        f = self.asked_about(pull(7, CANCELLED))
        f.say(CLOSE_PR)
        f.look()
        with f.change() as world:
            world["hooks"] = [{"at": ["pullRequest(number:"], "owner_says": "やっぱり待って"}]
        f.next()
        self.assert_left(f)

    def test_when_the_pull_request_changed_after_the_answer(self):
        changes = {
            "a new commit": {"sha": "abc"}, "closed": {"state": "CLOSED"}, "merged": {"state": "MERGED"}, "a draft": {"is_draft": True},
            "reopened": {"reopened": {"nodes": [{"at": "2026-01-02T00:00:00Z"}]}}, "CI runs": {"checks": [check(704, None)]},
            "CI passed": {"checks": [check(704, "SUCCESS")]}, "another run was cancelled": {"checks": [check(704, "CANCELLED")]}}
        both = ("a new commit", "another run was cancelled")
        for name, choice in [*((name, CLOSE_PR) for name in changes), *((name, RERUN) for name in both)]:
            with self.subTest(name, choice=choice):
                f = self.asked_about(pull(7, CANCELLED))
                f.say(choice)
                f.look()
                with f.change() as world:
                    world["pulls"]["7"].update(changes[name])
                f.next()
                self.assert_withdrawn(f)

    def test_when_a_station_took_it_after_the_answer(self):
        f = self.asked_about(pull(7, CANCELLED))
        f.say(CLOSE_PR)
        f.look()
        with f.change() as world:
            world["stations"]["moody-blues"]["jobs"] = [job(7, "running")]
        f.ask_stations()
        f.next()
        self.assert_withdrawn(f)
        # The same state comes back, and lasts for an hour again.
        with f.change() as world:
            world["stations"]["moody-blues"]["jobs"] = []
        f.after_an_hour()
        self.assertEqual(f.next(), "")
        f.an_hour_after_the_question()
        self.assertIn("Asked on item 2", f.next())

    def test_it_is_asked_again_when_it_dies_while_it_withdraws_the_question(self):
        for at in ("orca done", "orca comment"):
            with self.subTest(at):
                f = self.asked_about(pull(7, CANCELLED))
                f.say(CLOSE_PR)
                f.look()
                with f.change() as world:
                    world["stations"]["moody-blues"]["jobs"] = [job(7, "running")]
                    world["hooks"] = [{"at": [at], "kill": True}]
                f.ask_stations()
                self.assertEqual(f.next(), "")
                self.assertEqual(f.world["hooks"], [])
                # The same state is back before the next try.
                with f.change() as world:
                    world["stations"]["moody-blues"]["jobs"] = []
                f.ten_minutes_later()
                f.after_an_hour()
                self.assertIn("Closed item 1", f.next())
                self.assertIsNotNone(f.item()["item"]["closedAt"])
                f.an_hour_after_the_question()
                self.assertIn("Asked on item 2", f.next())
                self.assertEqual(f.world["writes"], [])

    def test_when_the_issue_changed_after_the_answer(self):
        def closes(world):
            world["issues"]["5"] = "closed"

        def is_taken_up(world):
            world["stations"]["aerosmith"]["stuck"] = []

        def is_stuck_anew(world):
            world["stations"]["aerosmith"]["stuck"] = [dict(STUCK_ISSUE, version="stopped//later")]

        for change, choice in ((closes, CLOSE_ISSUE), (closes, RETRY), (is_taken_up, CLOSE_ISSUE), (is_stuck_anew, CLOSE_ISSUE)):
            with self.subTest(change.__name__, choice=choice):
                f = self.asked_about(issue=STUCK_ISSUE)
                f.say(choice)
                f.look()
                with f.change() as world:
                    change(world)
                f.ask_stations()
                f.next()
                self.assert_withdrawn(f)

    def test_while_github_or_orca_cannot_say(self):
        def github(world, is_bad):
            world["gh_fails"] = [{"at": ["pullRequest(number:"], "says": "error connecting to api.github.com"}] if is_bad else []

        def checks(world, is_bad):
            world["gh_fails"] = [{"at": ["object(oid:"], "says": "HTTP 502"}] if is_bad else []

        def orca(world, is_bad):
            world["orca_is_down"] = is_bad

        for breaks in (github, checks, orca):
            with self.subTest(breaks.__name__):
                f = self.asked_about(pull(7, CANCELLED))
                f.say(CLOSE_PR)
                f.look()
                with f.change() as world:
                    breaks(world, True)
                f.ask_stations()
                f.next()
                self.assert_left(f)
                with f.change() as world:
                    breaks(world, False)
                f.ask_stations()
                self.assertEqual(f.next(), "")
                f.ten_minutes_later()
                f.next()
                self.assertEqual(f.world["writes"], [CLOSED_7])

    def test_when_the_answers_of_the_stations_are_old(self):
        f = self.asked_about(pull(7, CANCELLED))
        f.say(CLOSE_PR)
        f.look()
        f.rewrite("jobs", lambda jobs: jobs["stations"][0].update(read_at_seconds=int(time.time()) - 3600))
        f.next()
        self.assert_left(f)

    def test_when_github_refuses_and_then_it_is_asked_again(self):
        f = self.asked_about(pull(7, CANCELLED))
        f.say(RERUN)
        f.look()
        with f.change() as world:
            world["gh_fails"] = [{"at": ["/rerun"], "says": "This workflow run cannot be rerun (HTTP 403)"}]
        self.assertIn("GitHub refused it", f.next())
        self.assertEqual(len(f.asked()), 2)
        self.assertIn("cannot be rerun", f.item()["events"][-1]["data"]["text"])
        with f.change() as world:
            world["gh_fails"] = []
        f.ten_minutes_later()
        f.look()
        self.assertEqual(f.next(), "")
        self.assert_left(f)
        f.say(CLOSE_PR)
        f.look()
        f.next()
        self.assertEqual(f.world["writes"], [CLOSED_7])

    def test_twice_when_it_dies_right_after_it_was_done(self):
        for choice, write_ in ((CLOSE_PR, CLOSED_7), (RERUN, RERAN_70)):
            with self.subTest(choice):
                f = self.asked_about(pull(7, CANCELLED))
                f.say(choice)
                f.look()
                with f.change() as world:
                    world["hooks"] = [{"at": ["gh api --method P", "OWNER/my-app/"], "kill": True}]
                self.assertEqual(f.next(), "")
                f.ten_minutes_later()
                f.next()
                self.assertEqual(f.world["writes"], [write_])
                self.assertIsNotNone(f.item()["item"]["closedAt"])

    def test_twice_when_two_do_it_at_once(self):
        f = self.asked_about(pull(7, CANCELLED))
        f.say(CLOSE_PR)
        f.look()
        both = [subprocess.Popen([BUILT, "job", "next", "--bot", "bot:abc"], env=f.env, stdout=subprocess.DEVNULL) for _ in "ab"]
        for p in both:
            p.wait(timeout=60)
        self.assertEqual(f.world["writes"], [CLOSED_7])

    def test_when_the_state_is_over_before_the_owner_answers(self):
        f = self.asked_about(pull(7, CANCELLED))
        with f.change() as world:
            world["stations"]["moody-blues"]["jobs"] = [job(7, "running")]
        f.turn()
        self.assertEqual(f.next(), "")
        self.assert_left(f)
        with f.change() as world:
            world["pulls"]["7"]["sha"] = "abc"
        f.turn()
        self.assertIn("Closed item 1", f.next())
        self.assert_withdrawn(f)


class Waiting(Case):
    """The owner answered, and then a station of the box stops or cannot be read."""

    WAITS = "まだ動かしていません"

    def answered(self, choice):
        f = self.asked_about(pull(7, CANCELLED))
        f.say(choice)
        f.look()
        return f

    def breaks(self, f, *stations, is_bad=True):
        with f.change() as world:
            for name in stations:
                world["stations"][name]["broken"] = is_bad
        f.ask_stations()

    def told(self, f):
        """What the owner was told about the wait."""
        texts = [(e["data"] or {}).get("text", "") for e in f.item()["events"] if e["actor"]["kind"] == "bot"]
        return [text for text in texts if self.WAITS in text]

    def assert_waits_quietly(self, f):
        for _ in range(2):
            f.ten_minutes_later()
            self.assertNotIn("itself", f.next("--peek"))
            self.assertNotIn("itself", f.next())
        self.assertEqual(len(self.told(f)), 1)
        self.assert_left(f)

    def test_the_owner_is_told_once_and_the_answer_is_done_when_the_station_is_back(self):
        def cannot_be_read(f, is_bad):
            self.breaks(f, "moody-blues", is_bad=is_bad)

        def has_to_tell(f, is_bad):
            with f.change() as world:
                world["stations"]["moody-blues"]["jobs"] = [TELL] if is_bad else []
            f.ask_stations()

        def stops_and_names_another_repository(f, is_bad):
            with f.change() as world:
                world["stations"]["moody-blues"]["jobs"] = [STOP] if is_bad else []
            f.ask_stations()

        def is_old(f, is_bad):
            if is_bad:
                f.rewrite("jobs", lambda jobs: jobs["stations"][1].update(read_at_seconds=int(time.time()) - 3600))
            else:
                f.ask_stations()

        for stops in (cannot_be_read, has_to_tell, stops_and_names_another_repository, is_old):
            with self.subTest(stops.__name__):
                f = self.answered(CLOSE_PR)
                stops(f, True)
                self.assertIn("itself", f.next("--peek"))
                self.assertIn("Item 1 waits for moody-blues", f.next())
                self.assertEqual(len(self.told(f)), 1)
                self.assertIn("- moody-blues: ", self.told(f)[0])
                self.assertNotIn("aerosmith", self.told(f)[0])
                self.assert_waits_quietly(f)
                stops(f, False)
                self.assertIn("itself", f.next("--peek"))
                self.assertIn("Closed item 1", f.next())
                self.assertEqual(f.world["writes"], [CLOSED_7])

    def test_every_station_that_it_waits_for_is_named(self):
        f = self.answered(CLOSE_PR)
        self.breaks(f, "aerosmith", "moody-blues")
        f.next()
        self.assertIn("- aerosmith: ", self.told(f)[0])
        self.assertIn("- moody-blues: ", self.told(f)[0])
        self.breaks(f, "aerosmith", is_bad=False)
        self.assert_waits_quietly(f)

    def test_leaving_it_needs_no_station(self):
        for by_closing in (False, True):
            for waits_already in (False, True):
                with self.subTest(by_closing=by_closing, waits_already=waits_already):
                    f = self.answered(CLOSE_PR) if waits_already else self.asked_about(pull(7, CANCELLED))
                    self.breaks(f, "moody-blues")
                    f.next()
                    if by_closing:
                        with f.change() as world:
                            world["items"]["1"]["item"]["closedAt"] = 1
                    else:
                        f.say(LEAVE)
                    f.look()
                    self.assertIn("Closed item 1", f.next())
                    self.assertIsNotNone(f.item()["item"]["closedAt"])
                    self.assertEqual((f.world["writes"], len(self.told(f))), ([], int(waits_already)))

    def test_an_answer_that_is_taken_back_while_it_waits_is_not_done(self):
        f = self.answered(CLOSE_PR)
        self.breaks(f, "moody-blues")
        f.next()
        f.say("やっぱり待って")
        f.look()
        self.breaks(f, "moody-blues", is_bad=False)
        self.assertEqual(f.next(), "")
        self.assert_left(f)

    def test_telling_it_is_tried_again_later_and_done_once(self):
        f = self.answered(CLOSE_PR)
        self.breaks(f, "moody-blues")
        with f.change() as world:
            world["orca_is_down"] = True
        f.next()
        with f.change() as world:
            world["orca_is_down"] = False
            world["hooks"] = [{"at": ["orca comment"], "kill": True}]
        self.assertEqual(f.next("--peek"), "")
        f.ten_minutes_later()
        self.assertEqual(f.next(), "")
        self.assertEqual(f.world["hooks"], [])
        f.ten_minutes_later()
        self.assertIn("Item 1 waits for moody-blues", f.next())
        self.assert_waits_quietly(f)

    def test_the_answer_to_a_new_question_is_told_about_again(self):
        f = self.answered(RERUN)
        self.breaks(f, "moody-blues")
        f.next()
        with f.change() as world:
            world["gh_fails"] = [{"at": ["/rerun"], "says": "This workflow run cannot be rerun (HTTP 403)"}]
        self.breaks(f, "moody-blues", is_bad=False)
        self.assertIn("GitHub refused it", f.next())
        f.say(CLOSE_PR)
        f.look()
        self.breaks(f, "moody-blues")
        f.ten_minutes_later()
        self.assertIn("Item 1 waits for moody-blues", f.next())
        self.assertEqual(len(self.told(f)), 2)

