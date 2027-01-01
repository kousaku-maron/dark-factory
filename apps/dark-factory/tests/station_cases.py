"""What test-station.sh checks: the commands of the sample station, run as the base runs them, and read_context."""
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest

import station

JOBS = os.path.join(os.environ["STATION_RELEASE"], "stations", "crazy-diamond", "scripts", "jobs.py")
JOB_41 = "crazy-diamond.fix/OWNER/my-app/pr-41"
SHA_41 = "1e85841..."
FAKE_GH = """#!/bin/sh
here="$(dirname "$0")"
echo "$*" >>"$here/calls"
if [ -e "$here/logged-out" ]; then echo "please run: gh auth login" >&2; exit 4; fi
case "$*" in *" --jq .head.sha") cat "$here/head" ;; *) echo '{"id": 1}' ;; esac
"""

SCAN_INPUT = """
{"box": "my-app", "repository": "OWNER/my-app", "look": false,
 "settings": {"authors": ["@me"], "max_workers": 4, "only_suggestions": "issue"},
 "memory": "/home/me/.orca/bots/x/state/crazy-diamond",
 "outside": {"github": {"path": ".../outside/github.json"}, "tickets": null},
 "work": [{"id": "crazy-diamond.fix/OWNER/my-app/pr-40", "run": "c03a...", "state": "working", "inputs": ["comment:IC_9"]}],
 "finished": [{"id": "crazy-diamond.fix/OWNER/my-app/pr-39", "run": "e41f...", "state": "done",
               "inputs": ["ci:77aa:test"], "result": {"head_sha": "..."}}],
 "questions": [],
 "notes": [{"kind": "verification", "pr": 41, "sha": "1e85841...", "data": {}}]}
"""
SCAN_OUTPUT = """
{"jobs": [{"id": "crazy-diamond.fix/OWNER/my-app/pr-41", "action": "fix",
           "subject": {"repository": "OWNER/my-app", "pr": 41, "sha": "1e85841..."},
           "state": "ready", "reason": null, "since_seconds": 1798787000, "priority": 1,
           "needs_worker": true, "pr_access": "changes", "below": [40],
           "inputs": [{"id": "ci:1e85841:test", "kind": "ci_failed", "data": {"check": "test"}}]}],
 "stuck": []}
"""


def check(name, conclusion, started_at="2027-01-01T07:03:20Z"):
    return {"name": name, "app": "github-actions", "workflow": "check", "event": "pull_request", "status": "COMPLETED",
            "conclusion": conclusion, "required": True, "run": 123, "started_at": started_at}


def pull(number, head, base, sha, *checks, **changes):
    return {"number": number, "state": "OPEN", "title": "...", "body": "...", "author": {"login": "my-login", "kind": "User"},
            "head": {"ref": head, "sha": sha}, "base": {"ref": base, "sha": "7f66379..."}, "draft": False, "fork": False,
            "auto_merge": False, "merged_at": None, "merge_commit": None, "mergeable": "MERGEABLE", "merge_state": "CLEAN",
            "review": None, "labels": [], "files": ["src/a.py"], "complete": True, "closes": [12], "reopened_at": None,
            "checks": list(checks), "comments": [], "reviews": [], "threads": [], **changes}


def done(run, *inputs, job=JOB_41):
    return {"id": job, "run": run, "state": "done", "inputs": list(inputs), "result": None}


def question(item, *events, job=JOB_41, is_open=True):
    return {"id": job, "run": f"run-{item}", "item": item, "inputs": ["ci:1e85841:test"], "open": is_open, "events": list(events)}


def ids(answer):
    return {j["subject"]["pr"]: [i["id"] for i in j["inputs"]] for j in answer["jobs"]}


class Case(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.memory, self.bin = f"{self.folder}/memory", f"{self.folder}/bin"
        os.mkdir(self.bin)
        self.put("bin/gh", FAKE_GH)
        os.chmod(f"{self.bin}/gh", 0o755)
        self.put("bin/head", SHA_41)
        self.input = json.loads(SCAN_INPUT)
        self.input.update(memory=self.memory, outside={"github": {"path": f"{self.folder}/github.json"}, "tickets": None})
        self.pulls(pull(40, "fix-b", "main", "0c1d222..."), pull(41, "fix-a", "fix-b", SHA_41, check("test", "FAILURE")))

    def put(self, name, text):
        with open(f"{self.folder}/{name}", "w", encoding="utf-8") as f:
            f.write(text)

    def pulls(self, *pulls):
        self.put("github.json", json.dumps({"read_at": "2027-01-01T07:20:04Z", "viewer": "my-login", "default_branch": "main",
                                            "pulls": pulls, "issues": []}))

    def run_jobs(self, *argv, said=None):
        """(exit code, stdout, stderr), without a HOME and from a folder that has nothing to do with the station."""
        text = said if isinstance(said, str) else json.dumps(self.input if said is None else said)
        ran = subprocess.run([sys.executable, JOBS, *argv], input=text, capture_output=True, text=True, cwd="/", timeout=60,
                             env={"PATH": f"{self.bin}:{os.environ['PATH']}", "PYTHONDONTWRITEBYTECODE": "1"})
        return ran.returncode, ran.stdout, ran.stderr

    def answer(self, *argv, want=0, **changes):
        code, out, err = self.run_jobs(*argv, said={**self.input, **changes})
        self.assertEqual(code, want, err)
        return json.loads(out)

    def call(self, **settings):
        return {**{k: self.input[k] for k in ("box", "repository", "memory")}, "settings": {**self.input["settings"], **settings}}

    def saved(self):
        """The files of the memory, or None before the first one."""
        if not os.path.exists(self.memory):
            return None
        return {path: open_text(path) for folder, _, names in os.walk(self.memory) for path in (f"{folder}/{n}" for n in names)}

    def calls(self):
        path = f"{self.bin}/calls"
        return open_text(path).splitlines() if os.path.exists(path) else []

    def publish(self, want=0):
        said = {k: v for k, v in self.input.items() if k not in ("look", "finished")}
        code, out, err = self.run_jobs("publish", said=said)
        self.assertEqual(code, want, err)
        return json.loads(out)

    def statuses(self):
        return [call for call in self.calls() if "/statuses/" in call]

    def give_up(self, job=JOB_41):
        answer = self.answer("scan", finished=[done(f"{job}-{n}", f"ci:0000000:{n}", job=job) for n in range(3)])
        self.assertEqual(answer["jobs"], [])
        return answer["stuck"]


def open_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class Scan(Case):
    def test_the_example_of_the_design(self):
        self.assertEqual(self.answer("scan"), json.loads(SCAN_OUTPUT))

    def test_an_input_goes_away_once_a_result_has_it(self):
        self.pulls(pull(41, "fix-a", "main", SHA_41, check("test", "FAILURE"), check("lint", "FAILURE"), check("docs", "SUCCESS")))
        self.assertEqual(ids(self.answer("scan", finished=[])), {41: ["ci:1e85841:test", "ci:1e85841:lint"]})
        self.assertEqual(ids(self.answer("scan", finished=[done("a", "ci:1e85841:test")])), {41: ["ci:1e85841:lint"]})
        self.assertEqual(ids(self.answer("scan", finished=[])), {41: ["ci:1e85841:lint"]})
        self.assertEqual(ids(self.answer("scan", finished=[done("b", "ci:1e85841:lint")])), {})

    def test_a_result_counts_once(self):
        first, second, third = (done(run, f"ci:0000000:{run}") for run in "abc")
        for finished in ([first, first], [first], [first, second], [first, second], [second]):
            answer = self.answer("scan", finished=finished)
            self.assertEqual((ids(answer), answer["stuck"]), ({41: ["ci:1e85841:test"]}, []), finished)
        answer = self.answer("scan", finished=[second, third])
        self.assertEqual(([s["id"] for s in answer["stuck"]], answer["jobs"]), ([JOB_41], []))

    def test_which_pull_requests_and_findings_make_a_job(self):
        red = check("test", "FAILURE")
        findings = {kind: [{"severity": kind, "text": "..."}] for kind in ("blocking", "suggestion")}

        def note(kind, sha=SHA_41):
            return [{"kind": "verification", "pr": 41, "sha": sha, "at": None, "data": {"findings": findings[kind]}}]

        other = {"login": "Other", "kind": "User"}
        ci, verification = {41: ["ci:1e85841:test"]}, {41: ["verification:1e85841"]}
        for what, changes, checks, notes, settings, want in (
                ("closed", {"state": "CLOSED"}, [red], [], {}, {}),
                ("not read to the end", {"complete": False}, [red], [], {}, {}),
                ("of somebody else", {"author": other}, [red], [], {}, {}),
                ("of a deleted account", {"author": None}, [red], [], {}, {}),
                ("of a listed author", {"author": other}, [red], [], {"authors": ["oTHER"]}, ci),
                ("a fork of a listed author", {"author": other, "fork": True}, [red], [], {"authors": ["other"]}, {}),
                ("a fork of the owner", {"fork": True}, [red], [], {}, ci),
                ("of a listed bot", {"author": {"login": "dependabot", "kind": "Bot"}}, [red], [], {"authors": ["dependabot[bot]"]}, ci),
                ("two checks of one name", {}, [red, red], [], {}, ci),
                ("a comma in the name of a check", {}, [check("test (a, 5%)", "FAILURE")], [], {}, {41: ["ci:1e85841:test (a%2C 5%25)"]}),
                ("blocking", {}, [], note("blocking"), {}, verification),
                ("blocking on an older commit", {}, [], note("blocking", "77aa..."), {}, {}),
                ("a suggestion", {}, [], note("suggestion"), {}, {}),
                ("a suggestion to fix", {}, [], note("suggestion"), {"only_suggestions": "fix"}, verification)):
            with self.subTest(what):
                self.pulls(pull(41, "fix-a", "main", SHA_41, *checks, **changes))
                answer = self.answer("scan", notes=notes, settings={**self.input["settings"], **settings})
                self.assertEqual(ids(answer), want)

    def test_the_answer_of_the_owner_is_an_input_until_a_result_has_it(self):
        said = {"event": "e2", "text": "Use the new API", "answers": None}
        ci, both = {41: ["ci:1e85841:test"]}, {41: ["ci:1e85841:test", "answer:88:e2"]}
        for what, questions, want in (
                ("answered", [question(88, said)], both),
                ("answered and closed", [question(88, said, is_open=False)], both),
                ("waits for its answer", [question(88)], ci),
                ("closed without an answer", [question(88, is_open=False)], ci),
                ("about another pull request", [question(88, said, job="crazy-diamond.fix/OWNER/my-app/pr-40")],
                 {40: ["answer:88:e2"], **ci}),
                ("only the second one answered", [question(87), question(88, said)], both)):
            with self.subTest(what):
                self.assertEqual(ids(self.answer("scan", finished=[], questions=questions)), want)
        job, = self.answer("scan", finished=[], questions=[question(88, said)])["jobs"]
        self.assertEqual(job["inputs"][1], {"id": "answer:88:e2", "kind": "answer", "data": {"item": 88, "events": [said]}})
        for finished in ([done("a", "answer:88:e2")], []):
            self.assertEqual(ids(self.answer("scan", finished=finished, questions=[question(88, said)])), ci)

    def test_what_the_owner_adds_to_an_answer_is_a_new_input_with_all_they_wrote(self):
        first, more = ({"event": event, "text": event, "answers": None} for event in ("e2", "e3"))
        red, answer = "ci:1e85841:test", self.answer("scan", finished=[], questions=[question(88, first)])
        self.assertEqual(ids(answer), {41: [red, "answer:88:e2"]})
        for finished in ([], [done("a", "answer:88:e2")]):
            answer = self.answer("scan", finished=finished, questions=[question(88, first, more)])
            self.assertEqual(ids(answer), {41: [red, "answer:88:e3"]})
            self.assertEqual(answer["jobs"][0]["inputs"][1]["data"], {"item": 88, "events": [first, more]})
        self.assertEqual(ids(self.answer("scan", finished=[done("b", "answer:88:e3")], questions=[question(88, first, more)])), {41: [red]})

    def test_the_base_leaves_out_authors_that_nobody_wrote(self):
        self.assertEqual(ids(self.answer("scan", settings={})), {41: ["ci:1e85841:test"]})

    def test_a_worker_may_report_any_json(self):
        self.assertEqual(ids(self.answer("scan", finished=[{**done("a", "ci:1e85841:test"), "result": ["text", 1]}])), {})

    def test_a_branch_of_a_fork_is_under_no_pull_request(self):
        self.pulls(pull(40, "fix-b", "main", "0c1d222...", fork=True), pull(41, "fix-a", "fix-b", SHA_41, check("test", "FAILURE")))
        self.assertEqual([j["below"] for j in self.answer("scan")["jobs"]], [[]])

    def test_a_look_writes_nothing(self):
        finished = [done("a", "ci:1e85841:test")]
        self.assertEqual(ids(self.answer("scan", look=True, finished=finished)), {})
        self.assertIsNone(self.saved())
        self.assertEqual(ids(self.answer("scan", finished=[])), {41: ["ci:1e85841:test"]})
        before = self.saved()
        self.assertEqual(ids(self.answer("scan", look=True, finished=finished)), {})
        self.assertEqual(self.saved(), before)

    def test_wrong_settings_stop_it(self):
        stop = self.answer("scan", want=1, settings={**self.input["settings"], "only_suggestions": "no", "color": 1})["stop"]
        self.assertEqual(sorted(stop), ["fix", "why"])
        for name in ("only_suggestions: ", "color: "):
            self.assertIn(name, stop["why"])


class Settings(Case):
    def test_each_mistake_has_its_path(self):
        for settings, want in (({}, []), ({"only_suggestions": "fix"}, []),
                               ({"only_suggestions": ["fix"]}, [["only_suggestions"]]),
                               ({"color": 1, "only_suggestions": None}, [["color"], ["only_suggestions"]])):
            with self.subTest(settings):
                code, out, err = self.run_jobs("settings", said=self.call(**settings))
                self.assertEqual((code, [m["at"] for m in json.loads(out)["mistakes"]]), (0, want), err)


class WrongCalls(Case):
    def test_the_place_is_named(self):
        def changed(change):
            said = copy.deepcopy(self.input)
            change(said)
            return said

        result = self.input["finished"][0]
        question = {"id": "a", "run": "b", "item": True, "inputs": [], "open": True, "events": []}
        for said, want in (
                ("{", "the input is no JSON"),
                ("[]", "the input is no object"),
                (changed(lambda s: s["finished"][0].pop("run")), "finished[0].run is missing"),
                (changed(lambda s: s["outside"].pop("tickets")), "outside.tickets is missing"),
                (changed(lambda s: s.update(look=0)), "look is no bool"),
                (changed(lambda s: s.update(questions=[question])), "questions[0].item is no int"),
                (changed(lambda s: s["work"][0].update(inputs=["a", None])), "work[0].inputs[1] is no text"),
                (changed(lambda s: s.update(finished=[{**result, "state": "failed"}])), 'finished[0].state is not "done"'),
                (changed(lambda s: s["outside"].update(github=None)), "outside.github is null"),
                (changed(lambda s: s["outside"]["github"].update(path="/nowhere/github.json")), "outside.github.path")):
            with self.subTest(want):
                code, out, err = self.run_jobs("scan", said=said)
                self.assertEqual((code, out), (2, ""), err)
                self.assertIn(want, err)
        self.assertIsNone(self.saved())

    def test_a_wrong_command_line(self):
        for argv in ((), ("take",), ("scan", "--look"), ("retry",), ("retry", "a", "b")):
            with self.subTest(argv):
                code, out, err = self.run_jobs(*argv)
                self.assertEqual((code, out), (2, ""))
                self.assertIn("usage: jobs.py", err)


class PublishAndRetry(Case):
    def test_the_commit_is_told_once(self):
        self.answer("scan")
        self.assertEqual(self.publish(), {"again": False})
        self.give_up()
        self.assertEqual([self.publish(), self.publish()], [{"again": True}, {"again": False}])
        self.assertEqual(len(self.statuses()), 1)
        self.assertIn(f"repos/OWNER/my-app/statuses/{SHA_41} ", self.statuses()[0])
        self.assertIn("state=error", self.statuses()[0])

    def test_a_head_that_moved_is_left_alone(self):
        self.give_up()
        self.put("bin/head", "9999999...")
        self.assertEqual(self.publish(), {"again": False})
        self.assertEqual(self.statuses(), [])

    def test_without_a_login_it_stops(self):
        self.give_up()
        self.put("bin/logged-out", "")
        self.assertIn("gh auth login", self.publish(want=1)["stop"]["fix"])

    def test_retry_takes_it_up_again(self):
        stuck = self.give_up()
        self.assertEqual([(s["id"], s["subject"]["pr"]) for s in stuck], [(JOB_41, 41)])
        self.assertEqual(self.answer("scan", finished=[])["stuck"], stuck)
        code, out, err = self.run_jobs("retry", JOB_41, said=self.call())
        self.assertEqual((code, json.loads(out)), (0, {}), err)
        answer = self.answer("scan", finished=[])
        self.assertEqual((ids(answer), answer["stuck"]), ({41: ["ci:1e85841:test"]}, []))
        before = self.saved()
        code, out, err = self.run_jobs("retry", JOB_41, said=self.call())
        self.assertEqual((code, out), (3, ""))
        self.assertIn("is not stuck", err)
        self.assertEqual(self.saved(), before)


class TwoRepositories(Case):
    """One bot has the station in two boxes, and the base gives both the same memory folder."""
    A, B = "OWNER/app-a", "OWNER/app-b"

    def box(self, repository, *numbers):
        """The calls from here on are for this repository, where `test` failed on each of these open pull requests."""
        self.input.update(box=repository.split("/")[1], repository=repository, finished=[])
        self.pulls(*(pull(n, f"fix-{n}", "main", SHA_41, check("test", "FAILURE")) for n in numbers))

    def jobs_and_stuck(self, *finished):
        answer = self.answer("scan", finished=list(finished))
        return list(ids(answer)), [s["id"] for s in answer["stuck"]]

    def job(self, repository, number=41):
        return f"crazy-diamond.fix/{repository}/pr-{number}"

    def test_what_is_done_stays_done(self):
        for number in (7, 41):
            with self.subTest(pull_request_of_the_other=number):
                self.memory = self.input["memory"] = f"{self.folder}/memory-{number}"
                self.box(self.A, 41)
                self.assertEqual(self.jobs_and_stuck(done("a", "ci:1e85841:test", job=self.job(self.A))), ([], []))
                self.box(self.B, number)
                self.assertEqual(self.jobs_and_stuck(), ([number], []))
                self.box(self.A, 41)
                self.assertEqual(self.jobs_and_stuck(), ([], []))

    def test_the_rounds_add_up_for_each(self):
        for n, want in enumerate((([41], []), ([41], []), ([], [self.job(self.A)]))):
            self.box(self.A, 41)
            self.assertEqual(self.jobs_and_stuck(done(f"a{n}", f"ci:0000000:{n}", job=self.job(self.A))), want)
            self.box(self.B, 7, 41)
            self.assertEqual(self.jobs_and_stuck(), ([7, 41], []))

    def test_each_commit_is_told_once(self):
        for repository in (self.A, self.B):
            self.box(repository, 41)
            self.give_up(self.job(repository))
            self.assertEqual([self.publish(), self.publish()], [{"again": True}, {"again": False}])
        self.box(self.A, 41)
        self.assertEqual((self.jobs_and_stuck(), self.publish()), (([], [self.job(self.A)]), {"again": False}))
        self.assertEqual([call.split("/statuses/")[0] for call in self.statuses()], [f"api repos/{self.A}", f"api repos/{self.B}"])

    def test_retry_takes_up_the_one_it_names(self):
        for repository in (self.A, self.B):
            self.box(repository, 41)
            self.give_up(self.job(repository))
        before = self.saved()
        self.assertEqual(self.run_jobs("retry", self.job(self.A), said=self.call())[0], 3)
        self.assertEqual(self.saved(), before)
        self.assertEqual(self.run_jobs("retry", self.job(self.B), said=self.call())[0], 0)
        self.assertEqual(self.jobs_and_stuck(), ([41], []))
        self.box(self.A, 41)
        self.assertEqual(self.jobs_and_stuck(), ([], [self.job(self.A)]))

    def test_a_closed_one_is_forgotten_by_a_scan_of_its_own_repository(self):
        for repository in (self.A, self.B):
            self.box(repository, 41)
            self.assertEqual(self.jobs_and_stuck(done(repository, "ci:1e85841:test", job=self.job(repository))), ([], []))
        self.box(self.A)
        self.assertEqual(self.jobs_and_stuck(), ([], []))
        self.box(self.A, 41)
        self.assertEqual(self.jobs_and_stuck(), ([41], []))
        self.box(self.B, 41)
        self.assertEqual(self.jobs_and_stuck(), ([], []))

    def test_upper_and_lower_case_name_the_same_repository(self):
        self.box(self.A, 41)
        self.assertEqual(self.jobs_and_stuck(done("a", "ci:1e85841:test", job=self.job(self.A))), ([], []))
        self.box(self.A.swapcase(), 41)
        self.assertEqual(self.jobs_and_stuck(), ([], []))


class Library(unittest.TestCase):
    """What the scripts of a station meet, and a correct station does not show."""
    CONTEXT = {"box": "my-app", "repository": "OWNER/my-app", "bot": "bot:abc",
               "memory": "/home/me/.orca/bots/x/state/crazy-diamond", "source": {"kind": "github", "connection": None},
               "tickets": {"kind": "notion", "connection": "Team Notion", "table": {"database": "0000"}}, "reports": None,
               "settings": {"actions": {"comment": "ignore"}}}

    def test_read_context(self):
        def read_settings(settings, mistakes):
            if settings["actions"]["comment"] != "ignore":
                mistakes.append(station.Mistake(("actions", "comment"), "must be ignore"))
            return settings["actions"]["comment"]

        context = station.read_context(json.dumps({**self.CONTEXT, "more": 1}), read_settings)
        self.assertEqual(vars(context), {**self.CONTEXT, "settings": "ignore"})
        with self.assertRaises(station.Stop) as stop:
            station.read_context(json.dumps({**self.CONTEXT, "settings": {"actions": {"comment": "x"}}}), read_settings)
        self.assertIn("actions.comment: must be ignore", stop.exception.why)
        with self.assertRaisesRegex(station.WrongInput, "^memory is missing$"):
            station.read_context(json.dumps({k: v for k, v in self.CONTEXT.items() if k != "memory"}), read_settings)

    def test_a_counted_run_is_forgotten_a_day_after_it_was_last_here(self):
        finished = station.Finished([station.Result("job", "here", (), None)])
        day = 24 * 60 * 60
        counted = {"here": 0, "gone": 0, "just-gone": 1000}
        self.assertEqual(finished.new(counted, 1000 + day), ([], {"here": 1000 + day, "just-gone": 1000}))

    def test_an_answer_that_the_base_could_not_work_with(self):
        def job(*inputs):
            return station.pr_job("s", "fix", "OWNER/my-app", 1, "abc", inputs, 0, 1)

        one = job(station.Input("a", "k", {}))
        self.assertEqual(station.Answer((one,)).jobs, (one,))
        with self.assertRaises(ValueError):
            job()
        for no_worker_could_report in ("", "ci:a,b", " ci"):
            with self.assertRaises(ValueError):
                station.Input(no_worker_could_report, "k", {})
        with self.assertRaises(ValueError):
            station.Answer((one, one))
