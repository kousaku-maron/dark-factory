"""only_suggestions: issue. A PR with nothing but suggestions wakes no worker and gets its success, and once it is merged,
one issue keeps what is left. Also after a run died, and without a word of a finding in a public repository.

The precheck starts suggestion_issues.py as it does for a real bot, and each test waits for that process to end.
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
from test_verifier_questions import CRASH, RENAME, SHA1, SHA2, SHA3, SPLIT, QuestionHome, fp, question, record

import crazy_diamond  # noqa: F401  (puts orca/lib on sys.path)
import issue_text
import report_queue

KEY = f"{REPO}#1"
MERGED_AT = "2026-12-27T00:00:00Z"
PASSED = check("ci", "SUCCESS")
IDEAS = ((RENAME, "suggestion"), (SPLIT, "suggestion"))
SUCCESS = ("success", "残っているものはありません（対応していない提案 2 件）")
AT_LIMIT = "**未確認**。AI が指摘に対応できる回数の上限に先に達したので、AI はこの指摘をまだ見ていない。"
FOR_ISSUE = "**未確認**。提案だけが残ったときは直さず、マージの後に issue に残す設定なので、AI はこの指摘をまだ見ていない。"
PAGE = "0123456789abcdef0123456789abcdef"


class IssueHome(QuestionHome):
    """In a private repository, with only_suggestions: issue."""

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
        self.set_prs(states={KEY: state}, merged={KEY: {**pr_node(1, sha=sha, **node), "mergedAt": MERGED_AT}})

    def merge(self, **node):
        """PR 1 is merged, one precheck sees it, and the next one starts the script."""
        self.close(**node)
        self.tick()
        self.tick()

    def issues(self):
        with open(self.fixture) as f:
            return [i for i in json.load(f).get("issues", {}).get(REPO, []) if i["viewerDidAuthor"]]

    def issue(self):
        [issue] = self.issues()
        return issue

    def saved(self):
        return self.state_file("suggestion-issues.json") or {}

    def later(self, minutes=10):
        def earlier(issues):
            for entry in issues.values():
                for name in ("merged_seen_at", "tried_at"):
                    if entry[name]:
                        at = datetime.datetime.fromisoformat(entry[name]) - datetime.timedelta(minutes=minutes)
                        entry[name] = at.isoformat()
        self.edit_state("suggestion-issues.json", earlier)

    def status(self):
        [node] = [n for n in self.fx["prs"] if n["number"] == 1]
        return next(((c["state"].lower(), c["description"])
                     for c in node["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"]
                     if c.get("context") == "crazy-diamond"), None)

    def assert_left(self, *summaries):
        """The one issue is about these findings."""
        issue = self.issue()
        self.assertEqual([s for s in (CRASH, RENAME, SPLIT) if s in issue["body"]], [*summaries])
        self.assertEqual(issue["title"], f"#1 に残った提案 {len(summaries)} 件")


class BeforeTheMerge(IssueHome):
    def test_the_default_wakes_a_worker_and_opens_no_issue(self):
        for setting in ({"only_suggestions": "fix"}, {}):
            with self.subTest(setting=setting):
                self.configure(publish_commit_status="true", **setting)
                self.at(SHA1 if setting else SHA2, *IDEAS)
                self.assertEqual([e["kind"] for e in self.events()], ["verifier"])
        self.merge(sha=SHA2)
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


class AfterTheMerge(IssueHome):
    def test_one_issue_with_the_findings(self):
        self.open_with(*IDEAS)
        self.assertEqual(self.issues(), [])
        self.merge()
        self.assert_left(RENAME, SPLIT)
        body = self.issue()["body"]
        self.assertIn(f"[#1](https://github.com/{REPO}/pull/1)", body)
        self.assertIn("`src/cart.py:1`", body)
        self.assertEqual(self.saved()[KEY]["issue"], self.issue()["url"])
        self.tick()
        self.tick()
        self.assertEqual(len(self.issues()), 1)
        self.assertNotIn("labels", json.dumps([c["full_argv"] for c in self.calls() if "POST" in c["full_argv"]]))

    def test_the_way_a_suggestion_fails_is_in_it(self):
        self.verify(SHA1, *IDEAS)
        path = os.path.join(self.home, "state", "verifications", f"{REPO.replace('/', '__')}__1__{SHA1}.json")
        with open(path) as f:
            artifact = json.load(f)
        artifact["findings"][0].update(failure_path="open the \0cart\n-> <b>ask @bob</b>", file="app/@modal/page.tsx")
        with open(path, "w") as f:
            json.dump(artifact, f)
        self.tick()
        self.merge()
        self.assertIn("- 場所: `app/@modal/page.tsx:1`\n", self.issue()["body"])
        self.assertIn("- 失敗の道筋: open the cart -> <\u200bb>ask @\u200bbob<\u200b/b>\n", self.issue()["body"])

    def test_a_pr_that_was_closed_gets_none(self):
        self.open_with(*IDEAS)
        self.close(state="CLOSED")
        self.tick()
        self.tick()
        self.assertEqual((self.issues(), self.saved()), ([], {}))

    def test_a_pr_without_suggestions_gets_none(self):
        self.open_with()
        self.merge()
        self.assertEqual((self.issues(), self.saved()), ([], {}))

    def test_an_excluded_pr_gets_none(self):
        self.on(exclude={"labels": ["skip"]})
        self.open_with(*IDEAS)
        self.merge(labels=["skip"])
        self.assertEqual((self.issues(), self.saved()), ([], {}))

    def test_what_was_fixed_or_declined_is_not_in_it(self):
        for disposition in ("fixed", "wontfix", "false_positive"):
            with self.subTest(disposition=disposition):
                self.setUp()
                self.open_with(*IDEAS)
                self.record_as_owner(RENAME, disposition)
                self.merge()
                self.assert_left(SPLIT)

    def test_what_a_later_commit_solved_is_not_in_it(self):
        self.open_with(*IDEAS)
        self.open_with(sha=SHA2, created_at="2026-12-21T10:00:00Z", past_findings=[
            {"fingerprint": fp(RENAME), "status": "resolved", "checked_by": "verifier"},
            {"fingerprint": fp(SPLIT), "status": "remains", "checked_by": "verifier"}])
        self.merge(sha=SHA2)
        self.assert_left(SPLIT)

    def test_what_the_owner_declines_after_the_merge_is_not_in_it(self):
        """The records are read when the issue is written, not when the merge is seen."""
        self.open_with(*IDEAS)
        self.close()
        self.tick()
        self.record_as_owner(RENAME, "wontfix")
        self.tick()
        self.assert_left(SPLIT)

    def fixed_beside_a_blocking_one(self):
        self.at(SHA1, (CRASH, "blocking"), *IDEAS)
        self.events()
        self.round([], [record(s, commit_sha=SHA2) for s in (CRASH, RENAME)] + [record(SPLIT, "wontfix")])

    def test_a_fix_that_the_next_verification_does_not_find_leaves_it(self):
        self.fixed_beside_a_blocking_one()
        self.open_with((RENAME, "suggestion"), (SPLIT, "suggestion"), sha=SHA2, created_at="2026-12-21T10:00:00Z")
        self.merge(sha=SHA2)
        self.assert_left(RENAME)

    def test_a_fix_that_no_later_verification_checked_counts(self):
        self.fixed_beside_a_blocking_one()
        self.open_with(sha=SHA2, created_at="2026-12-21T10:00:00Z", past_findings=[
            {"fingerprint": fp(s), "status": "not_checked"} for s in (CRASH, RENAME, SPLIT)])
        self.merge(sha=SHA2)
        self.assertEqual(self.issues(), [])

    def test_a_fix_after_a_later_verification_counts(self):
        """The owner's answer brought it. Its record names the commit of the question, and SHA2 was verified in between."""
        for verified in (True, False):
            with self.subTest(verified=verified):
                self.setUp()
                self.at(SHA1, (CRASH, "blocking"), *IDEAS)
                self.events()
                self.round([question(RENAME)], [record(CRASH, commit_sha=SHA2), record(SPLIT, "wontfix")])
                self.verify(SHA2, created_at="2026-12-21T10:00:00Z", past_findings=[
                    {"fingerprint": fp(RENAME), "status": "remains", "checked_by": "verifier"}])
                self.answer("Q1", "--answer", "直す")
                self.state_py("record-triage", "--repo", REPO, "--pr", "1", "--target-sha", SHA1, "--artifact", "a.json",
                              "--fingerprint", fp(RENAME), "--disposition", "fixed", "--actor", "worker", "--reason", "why",
                              "--commit-sha", SHA3)
                if verified:
                    self.verify(SHA3, created_at="2026-12-22T10:00:00Z",
                                past_findings=[{"fingerprint": fp(RENAME), "status": "not_checked"}])
                self.merge(sha=SHA3)
                self.assertEqual((self.issues(), self.saved()), ([], {}))

    def test_a_fix_of_an_unverified_commit_that_a_later_verification_does_not_find(self):
        self.at(SHA1, (CRASH, "blocking"), *IDEAS)
        self.events()
        self.round([], [record(CRASH), record(RENAME), record(SPLIT, "wontfix")])
        self.open_with((RENAME, "suggestion"), sha=SHA2, created_at="2100-01-01T00:00:00Z")
        self.merge(sha=SHA2)
        self.assert_left(RENAME)

    def test_a_repository_that_is_no_longer_configured_gets_none(self):
        self.open_with(*IDEAS)
        self.close()
        self.tick()
        self.on(repositories=[base.OTHER_REPO])
        self.tick()
        self.assertEqual((self.issues(), self.saved()), ([], {}))

    def test_a_question_nobody_answered_leaves_the_suggestion(self):
        self.at(SHA1, (CRASH, "blocking"), *IDEAS)
        self.events()
        self.round([question(CRASH), question(RENAME)], [record(SPLIT, "wontfix")])
        self.merge()
        self.assert_left(RENAME)

    def test_a_commit_that_was_not_verified_takes_the_last_one_that_was(self):
        self.open_with(*IDEAS)
        self.merge(sha=SHA3)
        self.assert_left(RENAME, SPLIT)
        self.assertIn(f"`{SHA3[:12]}` は検証していません。`{SHA1[:12]}` を", self.issue()["body"])

    def test_nothing_while_the_setting_is_off(self):
        self.open_with(*IDEAS)
        self.close()
        self.tick()
        self.on(only_suggestions="fix")
        self.tick()
        self.assertEqual(self.issues(), [])
        self.on()
        self.tick()
        self.assert_left(RENAME, SPLIT)


class WhoCanReadIt(IssueHome):
    def assert_no_word_of_a_finding(self):
        text = self.issue()["title"] + self.issue()["body"]
        for word in (RENAME, SPLIT, "src/cart.py", fp(RENAME), "thermos"):
            self.assertNotIn(word, text)
        self.assertIn("2 件", text)
        self.assertIn(f"https://github.com/{REPO}/pull/1", text)

    def merge_where(self, **fixture):
        self.open_with(*IDEAS)
        self.set_prs(*self.fx["prs"], **fixture)
        self.merge()

    def test_a_public_repository(self):
        self.merge_where(visibility={REPO: "PUBLIC"})
        self.assert_no_word_of_a_finding()

    def test_a_repository_that_gets_public_while_the_issues_are_read(self):
        self.merge_where(public_after_issues=True)
        self.assert_no_word_of_a_finding()

    def test_a_repository_github_does_not_tell_about(self):
        self.merge_where(fail_visibility={"exit": 1, "stderr": "HTTP 503"})
        self.assert_no_word_of_a_finding()

    def test_a_public_repository_whose_merged_commit_was_not_verified(self):
        self.open_with(*IDEAS)
        self.set_prs(*self.fx["prs"], visibility={REPO: "PUBLIC"})
        self.merge(sha=SHA3)
        self.assert_no_word_of_a_finding()
        self.assertNotIn("検証していません", self.issue()["body"])

    def test_an_internal_repository(self):
        self.merge_where(visibility={REPO: "INTERNAL"})
        self.assert_left(RENAME, SPLIT)

    def test_a_text_too_long_for_github_leaves_the_link(self):
        body = issue_text.body(REPO, 1, [], SHA1, SHA1, None, private=True)
        self.assertNotIn("ここには書いていません", body)
        long = type("Found", (), {"number": 1, "finding": {"file": "a", "summary": "長" * 30_000}})()
        self.assertIn("ここには書いていません", issue_text.body(REPO, 1, [long], SHA1, SHA1, None, private=True))


class TheReport(IssueHome):
    """With report_to: notion. The page is in reports.json, and no Codex is there to write one."""

    def setUp(self):
        super().setUp()
        self.on(report_to="notion", notion={"link_name": "Work", "data_source": "collection://" + PAGE})
        self.report = report_queue.key_of(REPO, 1, SHA1)
        self.open_with(*IDEAS)

    def test_the_page_is_linked_also_in_a_public_repository(self):
        self.set_prs(*self.fx["prs"], visibility={REPO: "PUBLIC"})
        self.edit_state("reports.json", lambda r: r[self.report].update(page=PAGE))
        self.merge()
        self.assertIn(PAGE, self.issue()["body"])
        self.assertNotIn(RENAME, self.issue()["body"])

    def test_a_page_on_its_way_is_waited_for_and_not_without_end(self):
        self.merge()
        self.assertEqual(self.issues(), [])
        self.later()
        self.tick()
        self.assert_left(RENAME, SPLIT)
        self.assertNotIn("notion", self.issue()["body"])


class NeverTwo(IssueHome):
    def setUp(self):
        super().setUp()
        self.open_with(*IDEAS)

    def run_it(self):
        return self.run_script("suggestion_issues.py")

    def seen_merged(self):
        self.close()
        self.tick()
        self.assertEqual(self.saved()[KEY]["issue"], None)

    def test_a_script_that_dies_before_any_of_its_writes(self):
        self.seen_merged()
        saved = os.path.join(self.home, "saved")
        shutil.copytree(self.state, saved)
        written = []
        for n in range(1, 9):
            shutil.rmtree(self.state)
            shutil.copytree(saved, self.state)
            self.close()
            self.fx.pop("issues", None)
            self.write_fixture(self.fx)
            died = subprocess.run([sys.executable, os.path.join(base.HERE, "die_before.py"), str(n), "suggestion_issues.py",
                                   "--home", self.home], capture_output=True, text=True, env=self.script_env(), timeout=60)
            written.append(len(self.issues()))
            self.run_it()
            self.later()
            self.run_it()
            with self.subTest(n=n):
                self.assert_left(RENAME, SPLIT)
                self.assertEqual(self.saved()[KEY]["issue"], self.issue()["url"])
            if died.returncode != KILLED:
                break
        self.assertEqual((died.returncode, written), (0, [0, 1, 1]))  # before tried_at, before the URL, and not at all

    def test_a_write_that_fails(self):
        """GitHub may have the issue all the same."""
        for lands in (True, False):
            with self.subTest(lands=lands):
                self.setUp()
                self.seen_merged()
                self.set_prs(issue_post={"lands": lands, "exit": 1, "stderr": "HTTP 502"})
                self.tick()
                self.assertIn("HTTP 502", self.saved()[KEY]["error"])
                self.fx.pop("issue_post")
                self.write_fixture(self.fx)
                r = self.tick()
                self.assertIn(f"warning: the issue for the suggestions of {KEY} could not be opened", r.stderr)
                self.assertEqual(len(self.issues()), lands)  # found at once, but not written again so soon
                self.later()
                self.tick()
                self.assert_left(RENAME, SPLIT)
                self.assertEqual((self.saved()[KEY]["issue"], self.saved()[KEY]["error"]), (self.issue()["url"], None))

    def test_a_precheck_that_dies_before_it_forgets_the_pr(self):
        self.close()
        before = self.state_file("seen.json")
        self.tick()
        self.tick()
        self.write_json(os.path.join("state", "crazy-diamond", "seen.json"), before)
        self.tick()
        self.tick()
        self.assertEqual(len(self.issues()), 1)

    def test_its_issue_is_found_behind_many_newer_ones(self):
        self.merge()
        [mine] = self.issues()
        others = [{"url": f"u{n}", "title": "", "body": None, "viewerDidAuthor": False,
                   "createdAt": f"2026-12-29T00:00:{n:02}Z"} for n in range(9)]
        self.write_fixture({**self.fx, "issue_page": 4, "issues": {REPO: [mine, *others]}})
        self.edit_state("suggestion-issues.json", lambda i: i[KEY].update(issue=None, tried_at=None))
        self.tick()
        self.assertEqual(self.saved()[KEY]["issue"], mine["url"])
        self.assertEqual(len(self.issues()), 1)

    def test_the_mark_of_somebody_else_or_of_another_pr_is_not_its_issue(self):
        def other(number, **fields):
            return {"url": "u", "title": "", "createdAt": "2026-12-28T00:00:00Z", "viewerDidAuthor": True,
                    "body": issue_text.mark(REPO, number), **fields}

        self.close()
        self.write_fixture({**self.fx, "issues": {REPO: [
            other(1, viewerDidAuthor=False), other(11), {**other(2), "body": f"see {issue_text.mark(REPO, 1)}"}]}})
        self.tick()
        self.tick()
        self.assertEqual([i["title"] for i in self.issues()], ["", "", "#1 に残った提案 2 件"])

    def test_only_one_process_at_a_time_opens_issues(self):
        self.seen_merged()
        with open(os.path.join(self.state, "issues.lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            r = self.run_it()
            self.assertEqual((r.returncode, self.issues()), (1, []), r.stdout + r.stderr)
        self.assertEqual(self.run_it().returncode, 0)
        self.assert_left(RENAME, SPLIT)

    def test_github_is_asked_again_whether_the_pr_is_merged(self):
        self.seen_merged()
        self.close(state="CLOSED")
        self.assertEqual(self.run_it().returncode, 0)
        self.assertEqual((self.issues(), self.saved()), ([], {}))


if __name__ == "__main__":
    unittest.main()
