"""only_suggestions: issue. A PR with nothing but suggestions wakes no worker and gets its success, and once it is merged,
each issue that a worker recorded is opened once, also after a process died at any point.

What the worker does in between is in test_merged_suggestions.py. The precheck starts suggestion_issues.py as it does for a
real bot, and each test waits for that process to end.
"""
import datetime
import fcntl
import json
import os
import shutil
import subprocess
import sys
import time
import unittest

import test_crazy_diamond as base
from die_before import KILLED
from test_crazy_diamond import REPO, check, pr_node
from test_verifier_questions import CRASH, RENAME, SHA1, SHA2, SPLIT, QuestionHome, fp, question

import crazy_diamond  # noqa: F401  (puts orca/lib on sys.path)
import issue_text
import report_queue

KEY = f"{REPO}#1"
MERGED_AT, MERGE_COMMIT = "2026-12-27T00:00:00Z", "f" * 40
PASSED = check("ci", "SUCCESS")
IDEAS = ((RENAME, "suggestion"), (SPLIT, "suggestion"))
SUCCESS = ("success", "残っているものはありません（対応していない提案 2 件）")
AT_LIMIT = "**未確認**。AI が指摘に対応できる回数の上限に先に達したので、AI はこの指摘をまだ見ていない。"
FOR_ISSUE = "**未確認**。提案だけが残ったときは直さず、マージの後に AI が仕分ける設定なので、AI はこの指摘をまだ見ていない。"
PAGE = "0123456789abcdef0123456789abcdef"


def title(summary):
    return f"{summary}を直す"


def to_issue(summary, **sections):
    """The record of a worker that wants an issue for the finding."""
    return {"fingerprint": fp(summary), "disposition": "issue",
            "issue": {"title": title(summary), "problem": f"{summary}。", "done": "そうならない。", **sections}}


class IssueHome(QuestionHome):
    """With only_suggestions: issue."""

    def setUp(self):
        super().setUp()
        self.addCleanup(self.wait_for_process)
        self.on()

    def on(self, **extra):
        self.configure(**{"only_suggestions": "issue", "publish_commit_status": "true", **extra})

    def wait_for_process(self):
        stop_at = time.monotonic() + 60
        while True:
            found = subprocess.run(["ps", "-axww", "-o", "args="], capture_output=True, text=True, check=True).stdout
            if not any("suggestion_issues.py" in line and self.home in line for line in found.splitlines()):
                return
            self.assertLess(time.monotonic(), stop_at, "suggestion_issues.py did not end")
            time.sleep(0.05)

    def at(self, sha, *findings, **fields):
        self.verify(sha, *findings, **fields)
        self.set_prs(pr_node(1, sha=sha, checks=[PASSED]))

    def tick(self, code=1):
        r = self.precheck()
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        self.wait_for_process()
        with open(self.fixture) as f:
            self.fx = json.load(f)  # with what the scripts wrote on GitHub
        return r

    def open_with(self, *findings, sha=SHA1, **fields):
        """PR 1 is at sha with these findings, and the precheck has seen that."""
        self.at(sha, *findings, **fields)
        self.tick()

    def close(self, state="MERGED", sha=SHA1, **node):
        self.set_prs(states={KEY: state}, merged={KEY: {
            **pr_node(1, sha=sha, **node), "mergedAt": MERGED_AT, "mergeCommit": {"oid": MERGE_COMMIT}}})

    def merge(self, *findings, sha=SHA1, **node):
        """PR 1 is merged at sha, with these findings, and no precheck has seen that yet."""
        self.open_with(*findings, sha=sha)
        self.close(sha=sha, **node)

    def record_merged(self, records=(), questions=(), code=0, extra=()):
        path = self.write_json("merged.json", {"questions": list(questions), "records": list(records)})
        r = self.state_py("record-merged", "--repo", REPO, "--pr", "1", "--input-file", path, *extra, code=code, cwd=self.home)
        with open(self.fixture) as f:
            self.fx = json.load(f)
        return r

    def issues(self):
        with open(self.fixture) as f:
            return [i for i in json.load(f).get("issues", {}).get(REPO, []) if i["viewerDidAuthor"]]

    def titles(self):
        return sorted(i["title"] for i in self.issues())

    def saved(self):
        """{fingerprint: what issues.json says of the issue}"""
        return {key.rpartition("/")[2]: entry for key, entry in (self.state_file("issues.json") or {}).items()}

    def later(self, minutes=10):
        def earlier(issues):
            for entry in issues.values():
                if entry["tried_at"]:
                    at = datetime.datetime.fromisoformat(entry["tried_at"]) - datetime.timedelta(minutes=minutes)
                    entry["tried_at"] = at.isoformat()
        if self.state_file("issues.json"):
            self.edit_state("issues.json", earlier)

    def status(self):
        [node] = [n for n in self.fx["prs"] if n["number"] == 1]
        return next(((c["state"].lower(), c["description"])
                     for c in node["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"]
                     if c.get("context") == "crazy-diamond"), None)


class BeforeTheMerge(IssueHome):
    def test_the_default_wakes_a_worker_and_opens_no_issue(self):
        for setting in ({"only_suggestions": "fix"}, {}):
            with self.subTest(setting=setting):
                self.configure(publish_commit_status="true", **setting)
                self.at(SHA1 if setting else SHA2, *IDEAS)
                self.assertEqual([e["kind"] for e in self.events()], ["verifier"])
        self.close(sha=SHA2)
        self.assert_quiet()
        self.assertEqual((self.issues(), self.saved()), ([], {}))

    def test_suggestions_alone_wake_nobody_and_the_status_is_success(self):
        self.at(SHA1, *IDEAS)
        self.tick()  # sees the head
        self.tick()
        self.assertEqual(self.status(), SUCCESS)
        self.assertEqual(self.state_file("outlook.json")["prs"][KEY]["work"], None)
        self.assertEqual({(e["fingerprint"], e["disposition"], e["actor"]) for e in self.triage()},
                         {(fp(s), "not_triaged", "precheck") for s, _ in IDEAS})

    def test_the_report_is_published_though_no_worker_records_anything(self):
        self.on(report_to="github")
        self.open_with(*IDEAS)
        [report] = [r for r in self.reports() if "body" in r]
        self.assertIn("未確認 2 件", report["body"])
        self.assertEqual(report["body"].count(FOR_ISSUE), 2)
        self.assertNotIn(AT_LIMIT, report["body"])

    def test_the_report_says_why_no_worker_looked_also_after_the_setting_changed(self):
        settings = {"report_to": "github", "round_limits": {"verifier": 1}}
        self.on(**settings)
        self.open_with(*IDEAS)
        self.edit_state("rounds.json", lambda r: r["prs"][KEY]["rounds"].update(verifier=1, total=1))
        for setting, why in (("fix", AT_LIMIT), ("issue", FOR_ISSUE)):
            with self.subTest(setting=setting):
                self.on(only_suggestions=setting, **settings)
                self.tick()
                logged = self.triage()
                self.tick()
                self.assertEqual(self.triage(), logged)
                shown = [r for r in self.reports() if "body" in r][-1]["body"].split("<details>")[0]
                self.assertEqual([shown.count(text) for text in (AT_LIMIT, FOR_ISSUE)],
                                 [2 * (why == text) for text in (AT_LIMIT, FOR_ISSUE)])

    def test_a_blocking_finding_takes_the_suggestions_to_one_worker(self):
        self.open_with(*IDEAS)
        self.at(SHA2, (CRASH, "blocking"), *IDEAS, created_at="2026-12-21T10:00:00Z")
        [event] = self.events()
        self.assertEqual([f["summary"] for f in event["detail"]["blocking"] + event["detail"]["suggestions"]],
                         [CRASH, RENAME, SPLIT])

    def test_no_worker_for_suggestions_beside_another_change(self):
        self.at(SHA1, *IDEAS)
        self.set_prs(pr_node(1, sha=SHA1, checks=[check("ci")]))
        self.assertEqual([e["kind"] for e in self.events()], ["ci_failed"])

    def test_the_round_limit_does_not_matter(self):
        self.on(round_limits={"verifier": 1, "total": 1})
        self.open_with(*IDEAS)
        self.edit_state("rounds.json", lambda r: r["prs"][KEY]["rounds"].update(verifier=1, total=1))
        self.tick()
        self.assertEqual(self.status(), SUCCESS)

    def test_back_to_fix_wakes_the_worker(self):
        self.open_with(*IDEAS)
        self.on(only_suggestions="fix")
        self.assertEqual([e["kind"] for e in self.events()], ["verifier"])

    def test_another_value_is_a_config_error(self):
        self.on(only_suggestions="issues")
        r = self.precheck()
        self.assertEqual(r.returncode, 10)
        self.assertIn("only_suggestions: must be one of fix, issue, not 'issues'", r.stdout)


class Delivery(IssueHome):
    def setUp(self):
        super().setUp()
        self.merge(*IDEAS)

    def test_each_finding_has_its_own_issue_with_what_the_worker_wrote(self):
        out = json.loads(self.record_merged([to_issue(RENAME), to_issue(
            SPLIT, place="`src/cart.py`", fix="1 か所にまとめる。", check="`npm test`", out_of_scope="丸め方は変えない。")]).stdout)
        [first, second] = sorted(self.issues(), key=lambda i: i["title"], reverse=True)
        self.assertEqual((first["title"], second["title"]), (title(RENAME), title(SPLIT)))
        self.assertEqual(second["body"], f"""<!-- crazy-diamond suggestion:{REPO}#1/{fp(SPLIT)} -->

## 問題

{SPLIT}。

## 場所

`src/cart.py`

## 直った状態

そうならない。

## 直し方の案

1 か所にまとめる。

## 確かめ方

`npm test`

## 範囲の外

丸め方は変えない。

## 証跡

- PR: [#1](https://github.com/{REPO}/pull/1)""")
        self.assertEqual([line for line in first["body"].splitlines() if line.startswith("#")],
                         ["## 問題", "## 直った状態", "## 証跡"])
        self.assertEqual((out["issues"], out["not_opened"]), ({fp(RENAME): first["url"], fp(SPLIT): second["url"]}, {}))
        self.assertEqual({k: (e["issue"], e["error"]) for k, e in self.saved().items()},
                         {fp(RENAME): (first["url"], None), fp(SPLIT): (second["url"], None)})
        posts = [c["full_argv"] for c in self.calls() if "POST" in c["full_argv"] and c["full_argv"][3].endswith("/issues")]
        self.assertEqual([[a.partition("=")[0] for a in argv[4:]] for argv in posts], [["-f", "title", "-f", "body"]] * 2)
        self.tick()
        self.tick()
        self.assertEqual(len(self.issues()), 2)

    def fail_to_open(self, **post):
        self.fx["issue_post"] = {"lands": False, "exit": 1, "stderr": "HTTP 502", **post}
        self.write_fixture(self.fx)

    def github_works(self):
        self.fx.pop("issue_post")
        self.write_fixture(self.fx)

    def test_a_write_that_fails_is_done_later_and_does_not_stop_the_others(self):
        """GitHub may have the issue all the same."""
        for lands in (True, False):
            with self.subTest(lands=lands):
                self.setUp()
                self.fail_to_open(lands=lands, title=title(RENAME))
                out = json.loads(self.record_merged([to_issue(RENAME), to_issue(SPLIT)]).stdout)
                self.assertEqual(([*out["issues"]], [*out["not_opened"]]), ([fp(SPLIT)], [fp(RENAME)]))
                self.assertIn("HTTP 502", out["not_opened"][fp(RENAME)])
                self.github_works()
                r = self.tick()
                self.assertIn(f"warning: the issue for the suggestion {KEY}/{fp(RENAME)} could not be opened", r.stderr)
                self.assertEqual(len(self.issues()), 1 + lands)  # found at once, but not written again so soon
                self.later()
                self.tick()
                self.assertEqual(self.titles(), sorted(map(title, (RENAME, SPLIT))))
                urls = {i["title"]: i["url"] for i in self.issues()}
                self.assertEqual({k: (e["issue"], e["error"]) for k, e in self.saved().items()},
                                 {fp(s): (urls[title(s)], None) for s in (RENAME, SPLIT)})
                self.assertEqual(self.tick().stderr, "")

    def test_it_opens_what_is_recorded_whatever_the_setting_says_now(self):
        self.fail_to_open()
        self.record_merged([to_issue(RENAME), to_issue(SPLIT)])
        self.github_works()
        self.later()
        self.on(only_suggestions="fix")
        self.tick()
        self.assertEqual(self.titles(), sorted(map(title, (RENAME, SPLIT))))

    def test_nothing_goes_to_a_repository_that_is_no_longer_configured(self):
        self.fail_to_open()
        self.record_merged([to_issue(RENAME), to_issue(SPLIT)])
        self.github_works()
        self.later()
        self.on(repositories=[base.OTHER_REPO])
        self.tick()
        self.assertEqual(self.issues(), [])

    def test_a_text_that_must_not_get_out_is_looked_for_again_before_the_issue_is_opened(self):
        self.fail_to_open()
        self.record_merged([to_issue(RENAME), to_issue(SPLIT)])
        self.github_works()
        self.later()
        self.edit_log("verifier-triage.jsonl", lambda e: e["fingerprint"] == fp(RENAME) and e.get("issue", {}).update(
            body="## 問題\n\n" + "/" + "home/bob/app で動かした"))
        self.tick()
        self.assertEqual(self.titles(), [title(SPLIT)])
        self.assertIn("line 6: the folder of a person", self.saved()[fp(RENAME)]["error"])

    def test_the_page_of_the_report_is_linked(self):
        notion = {"report_to": "notion", "notion": {"link_name": "Work", "data_source": "collection://" + PAGE}}
        self.on(**notion)
        report = report_queue.key_of(REPO, 1, SHA1)
        for page in (PAGE, None):
            with self.subTest(page=page):
                self.write_json(os.path.join("state", "crazy-diamond", "reports.json"), {report: {
                    "due": None, "page": page, "digest": None, "tried_at": None, "error": None}})
                finding = RENAME if page else SPLIT
                place = f"レポートは {report_queue.page_url(PAGE)} にある。" if page else "a.py"
                self.record_merged([to_issue(finding, place=place)],
                                   [] if page is None else [question(SPLIT)])
                [issue] = [i for i in self.issues() if i["title"] == title(finding)]
                self.assertEqual(issue["body"].partition("## 証跡\n\n")[2].splitlines(), [
                    f"- PR: [#1](https://github.com/{REPO}/pull/1)",
                    *([f"- 検証レポート: [Notion]({report_queue.page_url(PAGE)})"] if page else [])])


class NeverTwo(IssueHome):
    def setUp(self):
        super().setUp()
        self.merge(*IDEAS)

    def run_it(self):
        return self.run_script("suggestion_issues.py")

    def recorded_but_not_open(self):
        with open(os.path.join(self.state, "issues.lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            r = self.record_merged([to_issue(RENAME), to_issue(SPLIT)])
        self.assertIn("issues.lock", json.loads(r.stdout)["not_opened"][fp(RENAME)])
        self.assertEqual(self.issues(), [])

    def kill_before_each_write(self, script, *args):
        """Runs it, killed before its n-th write, for each n, and lets the rest take its course. Returns how many issues
        there were at each death."""
        saved = os.path.join(self.home, "saved")
        shutil.copytree(self.state, saved)
        fixture, written = self.fx, []
        for n in range(1, 30):
            shutil.rmtree(self.state)
            shutil.copytree(saved, self.state)
            self.write_fixture(json.loads(json.dumps(fixture)))
            died = subprocess.run([sys.executable, os.path.join(base.HERE, "die_before.py"), str(n), script,
                                   "--home", self.home, *args], capture_output=True, text=True, env=self.script_env(), timeout=60)
            written.append(len(self.issues()))
            for _ in range(2):
                self.run_it()
                self.later()
            with self.subTest(script=script, n=n):
                recorded = [e for e in self.triage() if e["disposition"] == "issue"]
                self.assertEqual(self.titles(), sorted(e["issue"]["title"] for e in recorded))
                self.assertEqual({e["issue"] for e in self.saved().values()}, {i["url"] for i in self.issues()})
            if died.returncode != KILLED:
                self.assertEqual((died.returncode, written[-1]), (0, 2), died.stderr)
                return written
        self.fail("it never ended")

    def test_the_script_dies_before_any_of_its_writes(self):
        self.recorded_but_not_open()
        self.assertEqual(self.kill_before_each_write("suggestion_issues.py"), [0, 1, 1, 2, 2])

    def test_the_command_dies_before_any_of_its_writes(self):
        path = self.write_json("merged.json", {"questions": [], "records": [to_issue(RENAME), to_issue(SPLIT)]})
        written = self.kill_before_each_write("state.py", "record-merged", "--repo", REPO, "--pr", "1", "--input-file", path)
        self.assertGreater(len(written), 5)

    def test_its_issue_is_found_behind_many_newer_ones(self):
        self.record_merged([to_issue(RENAME), to_issue(SPLIT)])
        mine = self.issues()
        others = [{"url": f"u{n}", "title": "", "body": None, "viewerDidAuthor": False,
                   "createdAt": f"2026-12-29T00:00:{n:02}Z"} for n in range(9)]
        self.write_fixture({**self.fx, "issue_page": 4, "issues": {REPO: [*mine, *others]}})
        os.remove(os.path.join(self.state, "issues.json"))
        self.tick()
        self.assertEqual({e["issue"] for e in self.saved().values()}, {i["url"] for i in mine})
        self.assertEqual(len(self.issues()), 2)

    def test_the_mark_of_somebody_else_of_another_pr_or_from_before_the_merge_is_not_its_issue(self):
        def other(number, summary=RENAME, **fields):
            return {"url": "u", "title": "", "createdAt": "2026-12-28T00:00:00Z", "viewerDidAuthor": True,
                    "body": issue_text.mark(REPO, number, fp(summary)), **fields}

        self.write_fixture({**self.fx, "issues": {REPO: [
            other(1, viewerDidAuthor=False), other(11), other(1, CRASH), other(1, createdAt="2026-12-26T00:00:00Z"),
            {**other(2), "body": f"see {issue_text.mark(REPO, 1, fp(RENAME))}"}]}})
        self.record_merged([to_issue(RENAME), to_issue(SPLIT)])
        self.assertEqual(self.titles(), sorted(["", "", "", "", title(RENAME), title(SPLIT)]))

    def test_only_one_process_at_a_time_opens_issues(self):
        self.recorded_but_not_open()
        with open(os.path.join(self.state, "issues.lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            r = self.run_it()
            self.assertEqual((r.returncode, self.issues()), (1, []), r.stdout + r.stderr)
        self.assertEqual(self.run_it().returncode, 0)
        self.assertEqual(len(self.issues()), 2)


if __name__ == "__main__":
    unittest.main()
