"""What becomes of the suggestions left on a merged PR, with only_suggestions: issue: which merge wakes a worker, how that
worker goes through the queue, and what state.py left-suggestions and record-merged take, print, and record.
"""
import json
import os
import shutil
import subprocess
import sys
import unittest

import test_crazy_diamond as base
from die_before import KILLED
from test_crazy_diamond import NOT_WRONG, REPO, minutes_ago, pr_node
from test_stack_order import CONFLICT, SETTLED
from test_suggestion_issues import IDEAS, KEY, MERGE_COMMIT, IssueHome, title, to_issue
from test_triage_evidence import DROP, GONE, OUTPUT, changed
from test_verifier_questions import CRASH, RENAME, SHA1, SHA2, SHA3, SPLIT, fp, question, record

ARTIFACT = f"example-org__example-app__1__{SHA1}.json"
LATER = "2026-12-21T10:00:00Z"


class MergedHome(IssueHome):
    def left(self):
        return json.loads(self.state_py("left-suggestions", "--repo", REPO, "--pr", "1").stdout)

    def left_summaries(self):
        return [s["summary"] for s in self.left()["suggestions"]]

    def assert_event_and_left(self, *summaries):
        """The merge wakes a worker for these findings, or nobody without any."""
        if summaries:
            [event] = self.events()
            self.assertEqual(event["detail"]["suggestions"], len(summaries))
        else:
            self.assert_quiet()
        self.assertEqual(self.left_summaries(), [*summaries])


class TheEvent(MergedHome):
    def test_a_merge_with_suggestions_left_is_one_event(self):
        self.merge(*IDEAS)
        [event] = self.events()
        self.assertEqual({**event, "pr": event["pr"]["key"], "worker_model": None, "worker_start_args": None}, {
            "key": f"{KEY}:merged", "kind": "verifier", "action": "open_issues", "pr": KEY, "worker_model": None,
            "worker_start_args": None, "detail": {"sha": SHA1, "merge_sha": MERGE_COMMIT, "suggestions": 2}})
        self.assertEqual((event["pr"]["number"], event["pr"]["head_sha"], event["pr"]["head_ref"], event["pr"]["url"]),
                         (1, SHA1, "feature/1", f"https://github.com/{REPO}/pull/1"))
        self.assert_quiet()
        self.assertEqual(self.issues(), [])

    def test_the_model_for_verifier_events_is_the_one_of_its_worker(self):
        self.write_json("bot.json", {"agent": "claude"})
        self.on(worker_models={"by_event": {"verifier": {"claude": {"model": "opus"}}}})
        self.merge(*IDEAS)
        [event] = self.events()
        self.assertIn("opus", json.dumps([event["worker_model"], event["worker_start_args"]]))

    def test_no_event(self):
        for name, on, merged in (("without suggestions", {}, {}), ("closed", {}, {"state": "CLOSED"}),
                                 ("excluded", {"exclude": {"labels": ["skip"]}}, {"labels": ["skip"]}),
                                 ("fix", {"only_suggestions": "fix"}, {}), ("ignore", {"actions": {"verifier": "ignore"}}, {})):
            with self.subTest(name):
                self.setUp()
                self.on(**on)
                self.open_with(*(IDEAS if name in ("closed", "excluded") else ()))
                if name in ("fix", "ignore"):
                    self.verify(SHA1, *IDEAS)
                self.close(**merged)
                self.assert_quiet()

    def test_what_was_fixed_or_declined_is_not_left(self):
        for disposition in ("fixed", "wontfix", "false_positive"):
            with self.subTest(disposition=disposition):
                self.setUp()
                self.open_with(*IDEAS)
                self.record_as_owner(RENAME, disposition)
                self.close()
                self.assert_event_and_left(SPLIT)

    def test_nobody_wakes_when_all_were_decided(self):
        self.open_with(*IDEAS)
        for summary in (RENAME, SPLIT):
            self.record_as_owner(summary, "wontfix")
        self.close()
        self.assert_event_and_left()

    def test_what_a_later_commit_solved_is_not_left_and_what_only_an_older_one_says_is(self):
        self.open_with(*IDEAS)
        self.open_with(sha=SHA2, created_at=LATER, past_findings=[
            {"fingerprint": fp(RENAME), "status": "resolved", "checked_by": "verifier"},
            {"fingerprint": fp(SPLIT), "status": "remains", "checked_by": "verifier"}])
        self.close(sha=SHA2)
        self.assert_event_and_left(SPLIT)
        out = json.loads(self.record_merged([to_issue(SPLIT)]).stdout)
        self.assertEqual([*out["issues"]], [fp(SPLIT)])
        [entry] = [e for e in self.triage() if e["disposition"] == "issue"]
        self.assertEqual((entry["target_sha"], entry["artifact"]), (SHA2, f"example-org__example-app__1__{SHA2}.json"))

    def fixed_beside_a_blocking_one(self):
        self.at(SHA1, (CRASH, "blocking"), *IDEAS)
        self.events()
        self.round([], [record(s, commit_sha=SHA2) for s in (CRASH, RENAME)] + [record(SPLIT, "wontfix")])

    def test_a_fix_that_the_next_verification_does_not_find_leaves_it(self):
        self.fixed_beside_a_blocking_one()
        self.open_with(*IDEAS, sha=SHA2, created_at=LATER)
        self.close(sha=SHA2)
        self.assert_event_and_left(RENAME)

    def test_a_fix_that_no_later_verification_checked_counts(self):
        self.fixed_beside_a_blocking_one()
        self.open_with(sha=SHA2, created_at=LATER, past_findings=[
            {"fingerprint": fp(s), "status": "not_checked"} for s in (CRASH, RENAME, SPLIT)])
        self.close(sha=SHA2)
        self.assert_event_and_left()

    def test_a_fix_after_a_later_verification_counts(self):
        """The owner's answer brought it. Its record names the commit of the question, and SHA2 was verified in between."""
        for verified in (True, False):
            with self.subTest(verified=verified):
                self.setUp()
                self.at(SHA1, (CRASH, "blocking"), *IDEAS)
                self.events()
                self.round([question(RENAME)], [record(CRASH, commit_sha=SHA2), record(SPLIT, "wontfix")])
                self.verify(SHA2, created_at=LATER, past_findings=[
                    {"fingerprint": fp(RENAME), "status": "remains", "checked_by": "verifier"}])
                self.answer("Q1", "--answer", "直す")
                self.state_py("record-triage", "--repo", REPO, "--pr", "1", "--target-sha", SHA1, "--artifact", "a.json",
                              "--fingerprint", fp(RENAME), "--disposition", "fixed", "--actor", "worker", "--reason", "why",
                              "--commit-sha", SHA3)
                if verified:
                    self.verify(SHA3, created_at="2026-12-22T10:00:00Z",
                                past_findings=[{"fingerprint": fp(RENAME), "status": "not_checked"}])
                self.close(sha=SHA3)
                self.assert_event_and_left()

    def test_a_fix_of_an_unverified_commit_that_a_later_verification_does_not_find(self):
        self.at(SHA1, (CRASH, "blocking"), *IDEAS)
        self.events()
        self.round([], [record(CRASH), record(RENAME), record(SPLIT, "wontfix")])
        self.open_with((RENAME, "suggestion"), sha=SHA2, created_at="2100-01-01T00:00:00Z")
        self.close(sha=SHA2)
        self.assert_event_and_left(RENAME)

    def test_a_merged_commit_that_was_not_verified_takes_the_last_one_that_was(self):
        self.open_with(*IDEAS)
        self.close(sha=SHA3)
        self.assert_event_and_left(RENAME, SPLIT)
        self.assertEqual(self.left()["sha"], SHA1)

    def test_a_precheck_that_dies_before_any_of_its_writes_never_loses_the_event(self):
        self.merge(*IDEAS)
        saved = os.path.join(self.home, "saved")
        shutil.copytree(self.state, saved)
        kept = set()
        for n in range(1, 40):
            shutil.rmtree(self.state)
            shutil.copytree(saved, self.state)
            died = subprocess.run([sys.executable, os.path.join(base.HERE, "die_before.py"), str(n), "precheck.py", "--home",
                                   self.home], capture_output=True, text=True, env=self.script_env(), timeout=60)
            if died.returncode != KILLED:
                break
            pending = os.path.join(self.state, "pending.json")
            kept.add((KEY in self.state_file("seen.json")["prs"], os.path.exists(pending)))
            if os.path.exists(pending):
                os.utime(pending, (0, 0))  # the precheck waits 15 minutes for an agent that takes it
            with self.subTest(n=n):
                self.assertEqual([e["key"] for e in self.events()], [f"{KEY}:merged"])
                self.assert_quiet()
        self.assertEqual(died.returncode, 0, died.stdout + died.stderr)
        self.assertEqual(kept, {(True, False), (True, True), (False, True)})


class TheWorker(MergedHome):
    def queue(self):
        self.merge(*IDEAS)
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual([r["to"] for r in self.route_all()], ["queue"])

    def started(self):
        [worker] = self.start_all()
        return worker

    def workers(self):
        return self.state_file("workers.json")

    def end(self, worker, *args, code=0):
        return self.state_py("done", KEY, "--run", worker["run"], "--head-sha", worker["events"][0]["pr"]["head_sha"], *args,
                             code=code)

    def test_it_runs_until_it_is_done_and_the_pr_is_in_no_file_after(self):
        self.queue()
        worker = self.started()
        self.assertEqual([(e["kind"], e["action"]) for e in worker["events"]], [("verifier", "open_issues")])
        self.assert_quiet()
        self.assertEqual(self.workers()[KEY]["state"], "running")
        self.record_merged([to_issue(RENAME), to_issue(SPLIT)])
        self.end(worker)
        self.assert_quiet()
        for name in ("workers", "seen", "heads", "rounds"):
            self.assertNotIn(KEY, json.dumps(self.state_file(f"{name}.json")))
        self.assertEqual(len(self.issues()), 2)

    def test_nobody_elses_push_can_stop_it(self):
        self.queue()
        worker = self.started()
        self.assertIn("run it without --moved", self.end(worker, "--moved", code=1).stderr)
        self.end(worker)

    def test_it_takes_one_of_the_slots(self):
        self.on(max_parallel_workers="1")
        self.queue()
        self.set_prs(pr_node(2, **CONFLICT))
        self.assertEqual(self.precheck().returncode, 0)
        self.route_all()
        worker = self.started()
        self.assertEqual(worker["key"], KEY)
        self.assertIn("1 of 1 workers run", self.run_script("state.py", "next").stderr)
        self.end(worker)
        self.assertEqual(self.started()["key"], f"{REPO}#2")

    def test_a_hold_keeps_it_from_starting(self):
        for target in ("1", "feature/*"):
            with self.subTest(target=target):
                self.setUp()
                self.queue()
                self.state_py("hold", REPO, target, "--for", "1h")
                self.assertEqual(self.start_all(), [])
                self.assert_quiet()
                self.state_py("release", REPO, target)
                self.assertEqual(self.precheck().returncode, 0)
                self.started()

    def test_a_lost_worker_is_followed_by_another_and_after_three_the_owner_hears_of_it(self):
        self.queue()
        for lost in range(1, 4):
            worker = self.started()
            self.assertEqual(len(worker.get("lost", [])), lost - 1)
            self.write_json("orca.json", {"workers": {"ctx_1": SETTLED}})
            self.edit_state("workers.json", lambda w: w[KEY].update(
                started_at=minutes_ago(30), ended_at=minutes_ago(11), asked_at=minutes_ago(6)))
            r = self.precheck()
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn(f"queued again: {KEY}", r.stdout)
            if lost < 3:
                self.route_all()
        [told] = self.route_all()
        self.assertEqual((told["to"], told["event"]["kind"], told["event"]["pr"]["key"]), ("owner", "worker_lost", KEY))
        self.assertEqual((self.start_all(), self.workers()), ([], {}))
        self.assert_quiet()

    def test_a_change_from_before_the_merge_does_not_go_to_it(self):
        self.open_with(*IDEAS)
        self.set_prs(pr_node(1, sha=SHA1, **CONFLICT))
        self.assertEqual(self.precheck().returncode, 0)
        os.utime(os.path.join(self.state, "pending.json"), (0, 0))
        self.close()
        self.assertEqual(self.precheck().returncode, 0)
        self.route_all()
        self.assertEqual([e["key"] for e in self.started()["events"]], [f"{KEY}:merged"])


class LeftSuggestions(MergedHome):
    def test_what_it_prints(self):
        self.verify(SHA1, *IDEAS)
        path = os.path.join(self.home, "state", "verifications", ARTIFACT)
        with open(path) as f:
            artifact = json.load(f)
        artifact["findings"][0].update(failure_path=" 開く -> 見る ", title="名前", situation="開いたとき", impact="迷う", cause="古い",
                                       proposed_fix="変える")
        with open(path, "w") as f:
            json.dump(artifact, f)
        self.tick()
        self.close()
        texts = {"title": "名前", "situation": "開いたとき", "impact": "迷う", "cause": "古い", "proposed_fix": "変える"}
        self.assertEqual(self.left(), {"sha": SHA1, "artifact": f"state/verifications/{ARTIFACT}", "suggestions": [
            {"number": 1, "fingerprint": fp(RENAME), "file": "src/cart.py", "line": 1, "summary": RENAME,
             "failure_path": "開く -> 見る", **texts, "question": None, "answer": None},
            {"number": 2, "fingerprint": fp(SPLIT), "file": "src/cart.py", "line": 2, "summary": SPLIT, "failure_path": None,
             **dict.fromkeys(texts), "question": None, "answer": None}]})

    def test_the_open_question_that_has_one(self):
        self.merge(*IDEAS)
        self.record_merged([to_issue(SPLIT)], [question(RENAME)])
        self.assertEqual([(s["summary"], s["question"]) for s in self.left()["suggestions"]], [(RENAME, "Q1")])
        self.answer("Q1", "--option", "A")
        [(summary, asked, answer)] = self.left_answers()
        self.assertEqual((summary, asked, answer["question"]), (RENAME, None, "Q1"))

    def asked_before_the_merge(self):
        """A blocking finding woke the worker, which asked the owner about RENAME and declined SPLIT."""
        self.at(SHA1, (CRASH, "blocking"), *IDEAS)
        self.events()
        self.round([question(RENAME)], [record(CRASH, commit_sha=SHA2), record(SPLIT, "wontfix")])

    def left_answers(self):
        return [(s["summary"], s["question"], s["answer"]) for s in self.left()["suggestions"]]

    def test_the_owners_answer_from_before_the_merge(self):
        ask = "空のカートの注文は、どう断りますか？"
        for args, chosen in (
                (("--answer", "直す"), {"option": None, "spec_after": None, "text": "直す"}),
                (("--option", "A"), {"option": "A. ボタンを押せなくする", "spec_after": "空なら押せない", "text": None})):
            with self.subTest(args=args):
                self.setUp()
                self.asked_before_the_merge()
                self.answer("Q1", *args)
                self.close()
                self.assert_event_and_left(RENAME)
                self.assertEqual(self.left_answers(), [(RENAME, None, {"question": "Q1", "ask": ask, **chosen})])

    def test_the_owners_answer_stays_when_the_fix_did_not_hold(self):
        self.asked_before_the_merge()
        self.answer("Q1", "--answer", "直す")
        self.record_as_owner(RENAME, "fixed")
        self.open_with(sha=SHA2, created_at="2100-01-01T00:00:00Z", past_findings=[
            {"fingerprint": fp(RENAME), "status": "remains", "checked_by": "verifier"}])
        self.close(sha=SHA2)
        [(summary, asked, answer)] = self.left_answers()
        self.assertEqual((summary, asked, answer["text"]), (RENAME, None, "直す"))

    def test_the_newest_answer_counts_and_a_question_a_worker_closed_has_none(self):
        self.merge((RENAME, "suggestion"))
        self.record_merged([], [question(RENAME)])
        self.answer("Q1", "--actor", "worker", "--answer", "もう聞かなくてよい")
        self.assertEqual(self.left_answers(), [(RENAME, None, None)])
        for qid, text in (("Q2", "直す"), ("Q3", "別の形で直す")):
            self.record_merged([], [question(RENAME)])
            self.answer(qid, "--answer", text)
            [(_, asked, answer)] = self.left_answers()
            self.assertEqual((asked, answer["question"], answer["text"]), (None, qid, text))

    def test_what_the_owner_answered_to_leave_can_be_recorded_as_the_owners_decision(self):
        self.asked_before_the_merge()
        self.answer("Q1", "--answer", "このままでよい")
        self.close()
        self.record_as_owner(RENAME, "wontfix")
        self.assert_event_and_left()

    def sent_to_an_item_and_reworded(self):
        """Before the merge, the owner sent RENAME to another PR. The last verification words it as SPLIT."""
        self.at(SHA1, (CRASH, "blocking"), (RENAME, "suggestion"))
        self.events()
        self.round([question(RENAME)], [record(CRASH, commit_sha=SHA2)])
        self.item_names(RENAME)
        self.answer("Q1", "--answer", "別の PR で直す", "--disposition", "follow_up", "--item", "7")
        self.open_with((SPLIT, "suggestion"), sha=SHA2, created_at=LATER)
        self.close(sha=SHA2)
        self.assert_event_and_left(SPLIT)

    def item_names(self, *summaries, closed_at=None):
        self.write_json("orca.json", {"items": {"7": {
            "item": {"number": 7, "title": "名前を直す", "description": "直し方。", "closedAt": closed_at, "links": []},
            "events": [{"id": f"e{i}", "kind": "commented", "data": {"text": fp(s)}} for i, s in enumerate(summaries)]}}})

    def record_on_the_same_item(self, code=0):
        [number] = [e["item"]["number"] for e in self.triage() if (e["fingerprint"], e["actor"]) == (fp(RENAME), "owner")]
        return self.state_py("record-triage", "--repo", REPO, "--pr", "1", "--target-sha", SHA2, "--artifact",
                             os.path.basename(self.left()["artifact"]), "--fingerprint", fp(SPLIT), "--disposition",
                             "follow_up", "--item", str(number), "--actor", "owner", "--reason", "Q1: 別の PR で直す", code=code)

    def test_a_reworded_problem_goes_to_the_item_that_has_the_work_and_gets_no_issue(self):
        self.sent_to_an_item_and_reworded()
        self.item_names(RENAME, SPLIT)
        self.record_on_the_same_item()
        self.assertEqual(self.left_summaries(), [])
        self.assertEqual(json.loads(self.record_merged().stdout)["records"], [])
        self.assert_quiet()
        self.assertEqual(self.issues(), [])

    def test_a_reworded_problem_whose_item_is_closed_can_still_become_an_issue(self):
        self.sent_to_an_item_and_reworded()
        self.item_names(RENAME, SPLIT, closed_at=1798041647589)
        self.assertIn("item 7 is closed", self.record_on_the_same_item(code=2).stderr)
        self.assertEqual(self.left_summaries(), [SPLIT])
        self.record_merged([to_issue(SPLIT)])
        self.assertEqual((self.left_summaries(), self.titles()), ([], [title(SPLIT)]))

    def test_a_reworded_problem_stays_left_while_orca_does_not_answer_and_then_goes_to_the_same_item(self):
        self.sent_to_an_item_and_reworded()
        before = self.logs()
        self.write_json("orca.json", {"fail": {"exit": 1, "stderr": "no answer"}})
        for _ in range(4):
            self.assertIn("item 7 could not be checked in Orca", self.record_on_the_same_item(code=2).stderr)
        self.assertIn(f"not in the input; put each in a question or in records:\n  {fp(SPLIT)}",
                      self.record_merged(code=2).stderr)
        self.assertEqual((self.logs(), self.left_summaries(), self.issues()), (before, [SPLIT], []))

        self.item_names(RENAME, SPLIT)
        self.record_on_the_same_item()
        self.assertEqual((self.left_summaries(), self.issues()), ([], []))
        newest = [e for e in self.triage() if e["fingerprint"] == fp(SPLIT)][-1]
        self.assertEqual((newest["disposition"], newest["item"]["number"]), ("follow_up", 7))
        self.assert_quiet()

    def test_a_pr_that_was_never_verified(self):
        self.close()
        self.assertEqual(self.left(), {"sha": None, "artifact": None, "suggestions": []})

    def test_only_for_a_merged_pr(self):
        self.open_with(*IDEAS)
        path = self.write_json("merged.json", {"questions": [], "records": [to_issue(RENAME), to_issue(SPLIT)]})
        before = self.logs()
        for fixture, why in (({"states": {KEY: "OPEN"}}, f"{KEY} is OPEN, not MERGED"),
                             ({"states": {KEY: "CLOSED"}}, f"{KEY} is CLOSED, not MERGED"), ({"states": {}}, "no such PR"),
                             ({"fail": {"exit": 1, "stderr": "HTTP 503"}}, "HTTP 503")):
            with self.subTest(why):
                self.set_prs(**fixture)
                for command in (["left-suggestions"], ["record-merged", "--input-file", path],
                                ["record-merged", "--input-file", path, "--dry-run"]):
                    r = self.state_py(command[0], "--repo", REPO, "--pr", "1", *command[1:], code=1)
                    self.assertEqual((r.stdout, why in r.stderr), ("", True), r.stderr)
        self.assertEqual((self.logs(), self.issues()), (before, []))


class RecordHome(MergedHome):
    def setUp(self):
        super().setUp()
        with open(os.path.join(self.home, "run.log"), "w", encoding="utf-8") as f:
            f.write(OUTPUT)

    def refused(self, records, *messages, questions=()):
        before = self.logs(), self.issues()
        for extra in ((), ("--dry-run",)):
            r = self.record_merged(records, questions, code=2, extra=extra)
            for message in messages:
                self.assertIn(message, r.stderr)
        self.assertEqual((self.logs(), self.issues()), before)


class RecordMerged(RecordHome):
    def test_the_four_outcomes(self):
        texts = ("a", "b", "c", "d")
        self.on(report_to="github")
        self.merge(*((s, "suggestion") for s in texts))
        out = json.loads(self.record_merged([
            to_issue("a"), {"fingerprint": fp("b"), "disposition": "wontfix", "reason": "名前だけの話。",
                            "grounds": changed(NOT_WRONG, fix_places=DROP)},
            {"fingerprint": fp("c"), "disposition": "already_fixed", "reason": "main ではもう起きない。", "detail": "#7 で直った。"},
        ], [question("d")]).stdout)
        self.assertEqual((out["questions"], [*out["issues"]], out["not_opened"], out["pr_artifact_published"]),
                         (["Q1"], [fp("a")], {}, True))
        self.assertEqual(out["numbers"], {fp(s): n for n, s in enumerate(texts, 1)})
        decided = [e for e in self.triage() if e["disposition"] != "not_triaged"]
        self.assertEqual(decided, out["records"])
        self.assertEqual([(e["fingerprint"], e["disposition"], e["actor"], e["severity"], e["commit_sha"], e["reason"],
                           e["target_sha"], e["artifact"]) for e in decided], [
            (fp(s), disposition, "worker", "suggestion", None, reason, SHA1, ARTIFACT) for s, disposition, reason in (
                ("d", "needs_human", "Q1: 空のカートの注文は、どう断りますか？"), ("a", "issue", title("a")),
                ("b", "wontfix", "名前だけの話。"), ("c", "already_fixed", "main ではもう起きない。"))])
        self.assertEqual(self.left_summaries(), ["d"])
        report = self.reports()[-1]["body"]
        for text in (f"**issue にした**（AI の判断）。{title('a')}", "**見送り**（AI の判断）。名前だけの話。",
                     "**もう直っていた**（AI の判断）。main ではもう起きない。", "もう直っていた 1 件（指摘3）、issue にした 1 件（指摘1）"):
            self.assertIn(text, report)
        self.assertNotIn("直す場所", report)

        # The question may wait, and what was decided stays decided.
        self.assertEqual(json.loads(self.record_merged().stdout)["records"], [])
        self.answer("Q1", "--option", "A")
        self.refused([], f"not in the input; put each in a question or in records:\n  {fp('d')} src/cart.py: d")
        self.record_merged([to_issue("d")])
        self.assertEqual((self.left_summaries(), self.titles()), ([], [title("a"), title("d")]))

    def test_every_finding_that_is_left_is_covered_once_and_no_other(self):
        self.merge(*IDEAS)
        self.refused([to_issue(RENAME)], "not in the input", f"{fp(SPLIT)} src/cart.py: {SPLIT}")
        self.refused([to_issue(RENAME)] * 2 + [to_issue(SPLIT)], "in the input more than once", fp(RENAME))
        self.refused([to_issue(RENAME)], "more than once", questions=[question(RENAME, SPLIT)])
        self.refused([to_issue(s) for s in (RENAME, SPLIT, CRASH)], "not left over", f"{fp(CRASH)}: no suggestion of this PR")
        self.record_as_owner(RENAME, "wontfix")
        self.refused([to_issue(s) for s in (RENAME, SPLIT)], f"{fp(RENAME)}: already decided (wontfix)")

    def test_another_disposition_is_refused_with_what_to_take(self):
        self.merge(*IDEAS)
        for disposition, instead in (("false_positive", "a wrong finding is a wontfix with not_wrong grounds"),
                                     ("fixed", "no code changes after the merge"), ("follow_up", "goes in a question"),
                                     (["issue"], "goes in a question"), (None, "goes in a question")):
            with self.subTest(disposition=disposition):
                self.refused([{"fingerprint": fp(RENAME), "disposition": disposition, "reason": "why"}],
                             "records[0].disposition: must be one of issue, wontfix, already_fixed, got "
                             f"{disposition!r}", instead)

    def test_the_problems_of_all_records_are_told_at_once(self):
        self.merge(*IDEAS)
        self.refused([
            to_issue(RENAME, title="あ" * 111, done=" ", problem="# 見出し\n\nhttps://example.com/x", cost="1"), "x",
            {"fingerprint": fp(SPLIT), "disposition": "already_fixed", "reason": "a" * 111, "grounds": NOT_WRONG},
        ], "records[0].issue: unknown key(s): cost", "records[1]: must be an object", "records[2]: unknown key(s): grounds")
        self.refused([
            to_issue(RENAME, title="あ" * 111, done=" ", problem="# 見出し\n\nhttps://example.com/x"),
            {"fingerprint": fp(SPLIT), "disposition": "wontfix", "reason": "a" * 111},
        ], "records[0].issue.title: at most 110 characters, got 111", "records[0].issue.done: must be a non-empty string",
            "records[0].issue.problem: line 1: a heading of level 1 or 2",
            "records[0].issue.problem: line 3: a URL that is not on github.com: https://example.com",
            "records[1].reason: at most 110 characters", "records[1].grounds: a worker's wontfix needs the step")

    def test_dry_run_prints_the_question_and_the_issue_and_records_nothing(self):
        self.merge(*IDEAS)
        before = self.logs()
        r = self.record_merged([to_issue(SPLIT)], [question(RENAME)], extra=["--dry-run"])
        self.assertIn("空のカートの注文は、どう断りますか？", r.stdout)
        self.assertIn(f"\n# {title(SPLIT)}\n\n<!-- crazy-diamond suggestion:{REPO}#1/{fp(SPLIT)} -->\n\n## 問題\n", r.stdout)
        self.assertEqual((self.logs(), self.issues(), self.saved()), (before, [], {}))

    def test_these_dispositions_are_only_for_a_merged_pr(self):
        self.verify(SHA1, *IDEAS)
        for disposition in ("issue", "already_fixed"):
            r = self.round(records=[{"fingerprint": fp(RENAME), "disposition": disposition, "reason": "why"}], code=2)
            self.assertIn("must be one of fixed, wontfix, false_positive", r.stderr)
            r = self.state_py("record-triage", "--repo", REPO, "--pr", "1", "--target-sha", SHA1, "--artifact", ARTIFACT,
                              "--fingerprint", fp(RENAME), "--disposition", disposition, "--actor", "worker", "--reason", "why",
                              code=2)
            self.assertIn("is only for a merged PR: use record-merged", r.stderr)

    def test_a_repository_that_is_not_configured_is_refused(self):
        self.merge(*IDEAS)
        self.on(repositories=[base.OTHER_REPO])
        self.refused([to_issue(RENAME), to_issue(SPLIT)], f"{REPO} is not in repositories")


class GroundsAfterTheMerge(RecordHome):
    RELEASED = changed(GONE, returns="by_release", no_trace_yet="残った行を数えて、0 件だった。")

    def setUp(self):
        super().setUp()
        self.merge((RENAME, "suggestion"))

    def decline(self, grounds):
        return [{"fingerprint": fp(RENAME), "disposition": "wontfix", "reason": "why", "grounds": grounds}]

    def test_a_decline_says_what_holds_for_code_that_runs(self):
        for grounds, problem in (
                (NOT_WRONG, ": unknown key(s): fix_places"),
                (changed(self.RELEASED, no_trace_yet=DROP), ": missing key(s): no_trace_yet"),
                (changed(self.RELEASED, returns="by_itself"), ": unknown key(s): no_trace_yet"),
                (changed(self.RELEASED, no_trace_yet="ない。"), ".no_trace_yet: at least 10 characters, got 3"),
                (changed(self.RELEASED, no_trace_yet="a\nb"), ".no_trace_yet: must be one line"),
                (changed(self.RELEASED, no_trace_yet=GONE["seen"]), ".no_trace_yet: says the same as seen"),
                (changed(self.RELEASED, run__wrong="x"), ".run.wrong: must be a whole line of output_file")):
            with self.subTest(problem):
                self.refused(self.decline(grounds), f"records[0].grounds{problem}")

    def test_what_is_accepted_is_saved_and_in_the_report(self):
        for grounds, evidence in ((self.RELEASED, "- **すでに跡が残っていないか**: 残った行を数えて、0 件だった。\n"), (GONE, "放っておいても戻る"),
                                  (changed(NOT_WRONG, fix_places=DROP), "- **確かめたチームの決まり**: AGENTS.md、docs/naming.md\n\n")):
            with self.subTest(evidence):
                self.setUp()
                self.on(report_to="github")
                self.record_merged(self.decline(grounds))
                saved = changed(grounds, run__output_file=DROP) if "run" in grounds else grounds
                self.assertEqual(self.triage()[-1]["grounds"], saved)
                self.assertIn(evidence, self.reports()[-1]["body"])
                self.assertEqual(self.left_summaries(), [])

    def test_before_the_merge_nothing_changed(self):
        self.verify(SHA2, (SPLIT, "suggestion"))
        for grounds, problem in ((self.RELEASED, ": unknown key(s): no_trace_yet"),
                                 (changed(NOT_WRONG, fix_places=DROP), ": missing key(s): fix_places")):
            r = self.round(records=[record(SPLIT, "wontfix", grounds=grounds)], sha=SHA2, code=2)
            self.assertIn(f"records[0].grounds{problem}", r.stderr)


if __name__ == "__main__":
    unittest.main()
