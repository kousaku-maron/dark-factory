"""A finding that was recorded as fixed, or whose question a worker closed, and that a later verification raises again: it
goes to a worker once more, with what was recorded, until the round limit stops it.
"""
import json
import os
import unittest

from test_crazy_diamond import REPO, base_config, check, pr_node
from test_verifier_questions import CRASH, RENAME, SHA1, SHA2, SHA3, SPLIT, QuestionHome, fp, question, record

KEY = f"{REPO}#1"
SHA4 = "4" * 40
# Of the verifications, by commit. The tests record right now, which is between the first and the others.
CREATED = {SHA1: "2026-12-20T10:00:00Z", SHA2: "2100-01-01T00:00:00Z", SHA3: "2100-01-02T00:00:00Z",
           SHA4: "2100-01-03T00:00:00Z"}


class VerifiedHome(QuestionHome):
    def setUp(self):
        super().setUp()
        self.configure(publish_commit_status="true", report_to="github")

    def at(self, sha, *findings, **fields):
        """PR 1 is at sha, and its verification has these findings, each a summary of a suggestion or (summary, severity)."""
        self.verify(sha, *((f, "suggestion") if isinstance(f, str) else f for f in findings),
                    **{"created_at": CREATED[sha], **fields})
        self.set_prs(pr_node(1, sha=sha, checks=[check("ci", "SUCCESS")]))

    def worker(self, sha, *records, pushes, questions=()):
        """The precheck wakes the agent for the verification of sha, and its worker records this and pushes that commit.
        Returns the detail of the event the worker got."""
        r = self.precheck()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.route_all()
        [rec] = self.start_all()
        self.round(questions, records, sha=sha)
        self.state_py("done", KEY, "--head-sha", pushes)
        [event] = rec["events"]
        self.assertEqual((event["kind"], event["detail"]["sha"]), ("verifier", sha))
        return event["detail"]

    def status(self):
        self.precheck()
        self.precheck()
        with open(self.fixture) as f:
            [node] = [n for n in json.load(f)["prs"] if n["number"] == 1]
        return next((c["state"].lower(), c["description"])
                    for c in node["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"]
                    if c.get("context") == "crazy-diamond")


class FoundAgain(VerifiedHome):
    def fixed_once(self, *findings, recorded=SHA2):
        """A worker fixed these findings of SHA1 with SHA2, and wrote that commit as recorded."""
        self.at(SHA1, *findings)
        summaries = [f if isinstance(f, str) else f[0] for f in findings]
        self.worker(SHA1, *(record(s, commit_sha=recorded, reason="名前を直した") for s in summaries), pushes=SHA2)

    def before(self, finding):
        found = finding["fixed_before"]
        return finding["summary"], found["commit_sha"], found["reason"]

    def test_it_goes_to_a_worker_again_with_what_was_recorded(self):
        self.fixed_once(RENAME, SPLIT)
        self.at(SHA2, RENAME, SPLIT, CRASH)
        [event] = self.events()
        *again, new = event["detail"]["suggestions"]
        self.assertEqual([self.before(f) for f in again], [(s, SHA2, "名前を直した") for s in (RENAME, SPLIT)])
        self.assertEqual(new["summary"], CRASH)
        self.assertNotIn("fixed_before", new)
        self.assert_quiet()

    def test_a_blocking_one_says_the_same(self):
        self.fixed_once((CRASH, "blocking"))
        self.at(SHA2, (CRASH, "blocking"))
        [event] = self.events()
        self.assertEqual([self.before(f) for f in event["detail"]["blocking"]], [(CRASH, SHA2, "名前を直した")])

    def test_a_later_commit_counts_when_the_one_of_the_fix_was_not_verified(self):
        self.fixed_once(RENAME)
        self.at(SHA3, RENAME)
        [event] = self.events()
        self.assertEqual([self.before(f) for f in event["detail"]["suggestions"]], [(RENAME, SHA2, "名前を直した")])

    def test_a_verification_from_before_the_fix_does_not_count(self):
        """The owner's answer brought the fix, and the PR was verified in between."""
        self.fixed_once(RENAME)
        self.at(SHA3, RENAME, created_at="2026-12-21T10:00:00Z")
        self.assert_quiet()

    def test_a_declined_one_stays_declined(self):
        self.at(SHA1, RENAME, SPLIT)
        self.worker(SHA1, record(RENAME, "wontfix"), record(SPLIT, "false_positive"), pushes=SHA2)
        self.at(SHA2, RENAME, SPLIT)
        self.assert_quiet()

    def test_a_worker_that_declines_it_settles_it_for_both_bots(self):
        self.fixed_once(RENAME)
        self.at(SHA2, RENAME)
        self.assertEqual([self.before(f) for f in self.worker(SHA2, record(RENAME, "wontfix"), pushes=SHA2)["suggestions"]],
                         [(RENAME, SHA2, "名前を直した")])
        self.assert_quiet()
        self.assertEqual(self.state_file("outlook.json")["decided"], {KEY: {fp(RENAME): "suggestion"}})
        self.at(SHA3, RENAME)
        self.assert_quiet()
        self.assertEqual(self.status()[0], "success")

    def test_a_round_has_to_say_what_became_of_it(self):
        self.fixed_once(RENAME)
        self.at(SHA2, RENAME)
        self.events()
        self.assertIn(RENAME, self.round(sha=SHA2, code=2).stderr)

    def test_the_same_fix_is_no_answer(self):
        self.refuses_the_same_fix(recorded=SHA2)

    def test_the_same_fix_is_no_answer_when_its_record_has_a_short_sha(self):
        self.refuses_the_same_fix(recorded=SHA2[:7])

    def refuses_the_same_fix(self, recorded):
        self.fixed_once(RENAME, recorded=recorded)
        self.at(SHA3, RENAME)
        self.events()
        logs = self.logs()
        for commit in (SHA2, SHA2[:7], SHA2[:12], SHA3):
            with self.subTest(commit=commit):
                self.assertIn("still found it", self.round(records=[record(RENAME, commit_sha=commit)], sha=SHA3, code=2).stderr)
        self.assertEqual(self.logs(), logs)
        self.round(records=[record(RENAME, commit_sha=SHA4)], sha=SHA3)

    def test_the_round_limit_stops_it_as_any_suggestion(self):
        self.fixed_once(RENAME)
        self.at(SHA2, RENAME)
        self.worker(SHA2, record(RENAME, commit_sha=SHA3), pushes=SHA3)
        self.at(SHA3, RENAME)
        self.assert_quiet()
        self.assert_quiet()
        self.assertEqual([e["disposition"] for e in self.triage()], ["fixed", "fixed", "not_triaged"])
        self.assertIn("AI は、直した後にまた見つかったこの指摘をまだ見ていない。", [r["body"] for r in self.reports() if "body" in r][-1])
        self.assertEqual(self.status(), ("success", "残っているものはありません（対応していない提案 1 件）"))
        self.state_py("reset-rounds", KEY)
        [event] = self.events()
        self.assertEqual([self.before(f)[:2] for f in event["detail"]["suggestions"]], [(RENAME, SHA3)])

    def test_only_suggestions_issue_leaves_it_for_the_issue(self):
        self.fixed_once(RENAME)
        self.configure(publish_commit_status="true", only_suggestions="issue")
        self.at(SHA2, RENAME)
        self.assert_quiet()
        self.assertEqual([e["disposition"] for e in self.triage()], ["fixed", "not_triaged"])


class QuestionClosedByAWorker(VerifiedHome):
    WHY = "注文の画面を消した"

    def asked(self, *findings):
        """A worker asked the owner about these findings of SHA1, and pushed SHA2 for another one."""
        self.at(SHA1, SPLIT, *findings)
        self.worker(SHA1, record(SPLIT, commit_sha=SHA2), pushes=SHA2,
                    questions=[question(*(f if isinstance(f, str) else f[0] for f in findings))])

    def close(self, qid="Q1"):
        self.answer(qid, "--answer", self.WHY, "--actor", "worker")

    def before(self, finding):
        asked = finding["asked_before"]
        return finding["summary"], asked["question"], asked["answer"]

    def test_its_suggestion_goes_to_a_worker_again_once_a_later_verification_finds_it(self):
        self.asked(RENAME)
        self.close()
        self.at(SHA2, RENAME, CRASH)
        [event] = self.events()
        again, new = event["detail"]["suggestions"]
        self.assertEqual(self.before(again), (RENAME, "Q1", self.WHY))
        self.assertEqual((new["summary"], "asked_before" in new), (CRASH, False))
        self.assert_quiet()

    def test_the_commit_status_waits_for_that_worker_and_not_for_the_owner(self):
        self.asked(RENAME)
        self.close()
        self.at(SHA2, RENAME)
        self.precheck()
        self.route_all()
        self.assertEqual(self.status(), ("pending", "対応の順番を待っています"))

    def test_a_blocking_one_says_the_same(self):
        self.asked((CRASH, "blocking"))
        self.close()
        self.at(SHA2, (CRASH, "blocking"))
        [event] = self.events()
        self.assertEqual([self.before(f) for f in event["detail"]["blocking"]], [(CRASH, "Q1", self.WHY)])

    def test_what_the_worker_decides_then_settles_it_for_both_bots(self):
        self.asked(RENAME)
        self.assertEqual(self.state_file("outlook.json")["decided"], {KEY: {fp(RENAME): "suggestion"}})
        self.close()
        self.assertEqual(self.state_file("outlook.json")["decided"], {})
        self.at(SHA2, RENAME)
        self.assertIn(RENAME, self.round(sha=SHA2, code=2).stderr)
        self.worker(SHA2, record(RENAME, "wontfix"), pushes=SHA2)
        self.assertEqual(self.state_file("outlook.json")["decided"], {KEY: {fp(RENAME): "suggestion"}})
        self.at(SHA3, RENAME)
        self.assert_quiet()
        self.assertEqual(self.status(), ("success", "残っているものはありません"))

    def test_a_verification_from_before_the_question_was_closed_does_not_count(self):
        self.asked(RENAME)
        self.close()
        self.at(SHA2, RENAME, created_at="2026-12-21T10:00:00Z")
        self.assert_quiet()
        self.assertEqual(self.status(), ("success", "残っているものはありません（対応していない提案 1 件）"))
        self.at(SHA3, RENAME)
        [event] = self.events()
        self.assertEqual([self.before(f)[0] for f in event["detail"]["suggestions"]], [RENAME])

    def test_an_open_question_and_an_answer_of_the_owner_still_wait(self):
        self.asked(RENAME)
        self.at(SHA2, RENAME)
        for name, act in (("open", lambda: None), ("answered", lambda: self.answer("Q1", "--option", "A"))):
            with self.subTest(name):
                act()
                self.assert_quiet()
                self.assertEqual(self.status(), ("pending", "オーナーの返事か対応を待っています: 質問 1 件"))

    def test_an_answer_of_the_owner_after_the_worker_closed_it_counts(self):
        self.asked(RENAME)
        self.close()
        self.answer("Q1", "--option", "A")
        self.at(SHA2, RENAME)
        self.assert_quiet()
        self.assertEqual(self.status(), ("pending", "オーナーの返事か対応を待っています: 質問 1 件"))

    def test_without_the_artifacts_folder_a_change_on_another_pr_still_wakes_the_agent(self):
        self.asked(RENAME)
        self.close()
        self.at(SHA2)
        self.assert_quiet()
        self.write_config(dict(base_config(), publish_commit_status="true"))
        self.set_prs(pr_node(1, sha=SHA2, checks=[check("ci", "SUCCESS")]), pr_node(2, mergeable="CONFLICTING"))
        r = self.run_script("automation-precheck.sh", cwd=self.home)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.state, "crashes")), r.stdout + r.stderr)
        self.assertEqual([(e["pr"]["key"], e["kind"]) for e in self.state_file("pending.json")["events"]],
                         [(f"{REPO}#2", "conflict")])

    def test_the_round_limit_stops_it_as_any_suggestion(self):
        self.asked(RENAME)
        self.close()
        self.at(SHA2, RENAME)
        self.worker(SHA2, pushes=SHA3, questions=[question(RENAME)])
        self.close("Q2")
        self.at(SHA3, RENAME)
        self.assert_quiet()
        self.assert_quiet()
        self.assertEqual([e["disposition"] for e in self.triage() if e["fingerprint"] == fp(RENAME)],
                         ["needs_human", "needs_human", "not_triaged"])
        self.assertEqual(self.status(), ("success", "残っているものはありません（対応していない提案 1 件）"))
        self.state_py("reset-rounds", KEY)
        [event] = self.events()
        self.assertEqual([self.before(f)[:2] for f in event["detail"]["suggestions"]], [(RENAME, "Q2")])


if __name__ == "__main__":
    unittest.main()
