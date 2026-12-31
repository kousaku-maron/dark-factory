"""That a commit is merged only when the owner said so on the item, about this commit, whatever died or changed meanwhile."""
import json
import os
import unittest

from bot_home import A, B, LATER, MERGE, REPO, BotHome


class Merging(BotHome):
    def setUp(self):
        super().setUp()
        self.pr(41)
        self.assertEqual(self.turn(), ["ask"])

    def test_the_answer_merges_that_commit(self):
        self.says(MERGE)
        self.assertIn("Do nothing", self.ok("actions", "answered", "1"))
        self.assertEqual(self.merged, [])
        self.assertEqual(self.jobs(), {"merge 41": "ready"})
        self.assertEqual((self.scanned[0]["pr_access"], self.scanned[0]["priority"]), ("changes", 1))
        self.assertEqual(self.turns(), ["merge"])
        self.assertEqual(self.merged, [[41, A, "merge"]])
        self.assertEqual(self.item()["item"]["status"], "done")
        self.assertEqual(self.jobs(), {})

    def test_a_question_of_another_station_about_the_pr_leaves_the_answer(self):
        """The other stations take the open item that links the PR, or add one."""
        with self.world() as w:
            url = w["prs"][f"{REPO}#41"]["url"]
        if not self.orca("list", "--link", url)["items"]:
            self.orca("add", "--title", "PR 41", "--link", url)
        theirs = self.orca("list", "--link", url)["items"][0]["number"]
        self.orca("set", theirs, "--status", "needs-you", "--comment-file", "-", "--ask", "Which one?", "--option", "This one",
                  text="Another question")
        self.says(MERGE)
        self.assertEqual(self.turns(), ["merge"])
        self.assertEqual(self.merged, [[41, A, "merge"]])

    def refused(self, why):
        """The command says no and changes nothing, and no job would merge."""
        self.assertNotIn("merge 41", self.jobs(), why)
        before = self.item()
        r = self.act("merge", 41)
        self.assertEqual(r.returncode, 3, why + r.stdout + r.stderr)
        self.assertEqual((self.merged, self.item()), ([], before), why)

    def test_nothing_but_the_owners_newest_words_allows_a_merge(self):
        self.refused("nobody answered")
        self.says(MERGE, actor="bot")
        self.refused("a bot said it")
        self.says("マージしていいよ")
        self.refused("the owner used other words")
        self.assertEqual(self.jobs(), {"ask 41": "asking"})
        self.says(MERGE)
        self.says("やっぱり待って")
        self.refused("the owner took it back in their own words")
        self.says(MERGE)
        self.says(LATER)
        self.refused("the owner took it back")
        self.says(MERGE, answers="e1")
        self.refused("it answers another question")

    def test_a_state_that_claims_a_yes_merges_nothing(self):
        path = os.path.join(self.state, "ledger.json")
        with open(path, encoding="utf-8") as f:
            ledger = json.load(f)
        entry = ledger[f"{REPO}#41"]
        for broken in ({**entry, "answer": MERGE, "allowed": True},
                       {**entry, "asked": {A: "2026-12-01T00:00:00+00:00", B: "2026-12-02T00:00:00+00:00"}},
                       {**entry, "taken": {"action": "merge", "sha": A, "at": "2020-01-01T00:00:00+00:00"}},
                       {**entry, "item": None}):
            with open(path, "w", encoding="utf-8") as f:
                json.dump({f"{REPO}#41": broken}, f)
            self.refused(str(broken))
        with open(os.path.join(self.state, "pending.json"), "w", encoding="utf-8") as f:
            json.dump({"generated_at": "x", "jobs": [{"id": "x", "action": "merge", "pr": f"{REPO}#41", "sha": A}]}, f)
        self.refused("a pending.json that nobody took")

    def test_the_item_of_another_pr_allows_nothing(self):
        self.pr(42)
        self.turn()
        self.says(MERGE, item=2)
        path = os.path.join(self.state, "ledger.json")
        with open(path, encoding="utf-8") as f:
            ledger = json.load(f)
        ledger[f"{REPO}#41"]["item"] = 2
        with open(path, "w", encoding="utf-8") as f:
            json.dump(ledger, f)
        self.refused("the yes is about PR 42")

    def test_an_item_that_the_owner_closed_allows_nothing(self):
        self.says(MERGE)
        with self.world() as w:
            w["items"]["1"]["item"]["closedAt"] = 1
        self.refused("the owner closed the item")

    def test_a_new_commit_is_asked_about_and_never_merged_on_the_old_answer(self):
        self.says(MERGE)
        self.jobs()
        self.ok("jobs", "take", self.scanned[0]["id"])
        self.pr(41, headRefOid=B)
        self.assertIn("not merged", self.act("merge", 41).stdout)
        self.assertIn("新しいコミットが積まれていた", self.last_comment())
        self.assertEqual(self.act("merge", 41, sha=B).returncode, 3)
        self.ok("state", "claim")
        os.remove(os.path.join(self.state, "processing.json"))
        self.assertEqual(self.turns(), ["ask"])
        self.assertEqual(self.merged, [])
        self.says(MERGE)
        self.assertEqual(self.turns(), ["merge"])
        self.assertEqual(self.merged, [[41, B, "merge"]])

    def test_an_answer_from_before_a_reopening_merges_nothing(self):
        self.says(MERGE)
        self.jobs()
        self.ok("jobs", "take", self.scanned[0]["id"])
        self.reopen(41)
        self.assertIn("not merged", self.act("merge", 41).stdout)
        self.assertIn("開き直されていた", self.last_comment())
        self.assertEqual(self.act("merge", 41).returncode, 3)
        self.assertEqual(self.merged, [])

    def test_an_answer_to_the_question_from_before_a_reopening_says_so(self):
        self.reopen(41)
        self.says(MERGE)
        self.assertEqual(self.jobs(), {"ask 41": "ready"})
        self.assertIn("not merged", self.ok("actions", "answered", "1"))
        self.assertIn("開き直されていた", self.last_comment())
        self.assertEqual(self.turns(), ["ask"])
        self.assertEqual(self.merged, [])

    def test_an_answer_that_comes_after_a_new_commit_says_so(self):
        self.pr(41, headRefOid=B, mergeStateStatus="BLOCKED")
        self.says(MERGE)
        self.assertEqual(self.turns(), [])
        self.assertIn("not merged", self.ok("actions", "answered", "1"))
        self.assertIn("新しいコミットが積まれていた", self.last_comment())
        self.assertEqual(self.merged, [])

    def test_a_commit_that_lands_during_the_merge_is_not_merged(self):
        self.says(MERGE)
        self.set(push=B)
        self.assertIn("not merged", self.act("merge", 41).stdout)
        self.assertIn("新しいコミットが積まれていた", self.last_comment())
        self.assertEqual(self.turns(), ["ask"])
        self.assertEqual(self.merged, [])

    def test_a_pr_that_changed_since_the_question_is_not_merged(self):
        for why, fields in {
            "コンフリクトがあった": {"mergeable": "CONFLICTING", "mergeStateStatus": "DIRTY"},
            "必須のチェック": {"mergeStateStatus": "BLOCKED"},
            "ドラフトに戻っていた": {"isDraft": True},
            "自動マージがオン": {"autoMergeRequest": {"enabledAt": "2026-12-01T00:00:00Z"}},
        }.items():
            with self.subTest(why):
                self.setUp()
                self.says(MERGE)
                self.pr(41, **fields)
                self.assertEqual(self.turns(), ["merge"])
                self.assertIn(why, self.last_comment())
                self.pr(41, mergeable="MERGEABLE", mergeStateStatus="CLEAN", isDraft=False, autoMergeRequest=None)
                self.assertEqual(self.turns(), [], "the answer was used up")
                self.assertEqual((self.merged, len(self.questions())), ([], 1))
                self.says(MERGE)
                self.assertEqual(self.turns(), ["merge"], "the owner can say it again")
                self.assertEqual(self.merged, [[41, A, "merge"]])

    def test_a_yes_counts_for_the_target_that_the_owner_saw(self):
        self.says(MERGE)
        self.pr(41, baseRefName="release")
        self.assertEqual(self.turns(), ["merge"])
        self.assertIn("マージ先のブランチが変わっていた", self.last_comment())
        self.assertIn("**マージ先**: `release`", self.last_comment())
        self.assertEqual(self.merged, [])
        self.says(MERGE)
        self.pr(41, baseRefName="main")
        self.assertEqual(self.turns(), ["merge"])
        self.assertEqual(self.merged, [], "this yes was about release")
        self.says(MERGE)
        self.assertEqual(self.turns(), ["merge"])
        self.assertEqual(self.merged, [[41, A, "merge"]])

    def test_a_yes_that_the_owner_takes_back_while_the_merge_waits_merges_nothing(self):
        self.says(MERGE)
        self.set(wait_meanwhile=LATER)
        self.assertEqual(self.act("merge", 41).returncode, 3)
        self.assertEqual(self.merged, [])

    def test_a_commit_that_starts_the_same_is_another_commit(self):
        twin = A[:12] + "c" * 28
        self.says(MERGE)
        self.pr(41, headRefOid=twin)
        self.assertNotIn("merge 41", self.jobs())
        self.assertEqual(self.act("merge", 41, sha=twin).returncode, 3)
        self.assertEqual(self.turns(), ["ask"])
        self.assertEqual((self.merged, len(self.questions())), ([], 2))

    def test_the_same_number_and_commit_in_another_repository_is_another_pr(self):
        other = "example-org/second"
        self.configure(repositories=(REPO, other), wait_minutes=0)
        self.pr(41, repo=other)
        self.assertEqual(self.turn(), ["ask"])
        self.says(MERGE)
        path = os.path.join(self.state, "ledger.json")
        with open(path, encoding="utf-8") as f:
            ledger = json.load(f)
        ledger[f"{other}#41"]["item"] = 1
        with open(path, "w", encoding="utf-8") as f:
            json.dump(ledger, f)
        self.assertEqual(self.act("merge", 41, repo=other).returncode, 3)
        self.assertEqual(self.merged, [])

    def test_a_merge_that_died_at_any_point_ends_right(self):
        """What the owner allowed is merged once. What they did not allow stays, also with a new commit in between."""
        for at in ("orca show", "gh read", "gh merge", "orca done"):
            for when in ("before", "after"):
                for pushed in (False, True):
                    with self.subTest(at=at, when=when, pushed=pushed):
                        self.setUp()
                        self.says(MERGE)
                        self.jobs()
                        self.ok("jobs", "take", self.scanned[0]["id"])
                        self.set(die={"at": at, "when": when})
                        self.assertEqual(self.act("merge", 41).returncode, -9)
                        was_merged = bool(self.merged)
                        if pushed:
                            self.pr(41, headRefOid=B)
                        self.hours_ago("pending.json", minutes=16)
                        self.turns()
                        self.assertEqual(self.merged, [[41, A, "merge"]] if was_merged or not pushed else [])
                        if self.merged:
                            self.assertEqual((self.item()["item"]["status"], self.jobs()), ("done", {}))
                        else:
                            self.assertEqual(self.jobs(), {"ask 41": "asking"})

    def test_a_refusal_that_died_uses_up_the_answer_or_is_made_again(self):
        for when in ("before", "after"):
            with self.subTest(when):
                self.setUp()
                self.says(MERGE)
                self.pr(41, mergeable="CONFLICTING", mergeStateStatus="DIRTY")
                self.set(die={"at": "orca set", "when": when})
                self.assertEqual(self.act("merge", 41).returncode, -9)
                self.turns()
                self.assertEqual(self.last_comment().count("コンフリクトがあった"), 1)
                self.pr(41, mergeable="MERGEABLE", mergeStateStatus="CLEAN")
                self.turns()
                self.assertEqual(self.merged, [])

    def test_a_merge_whose_answer_was_lost_is_not_made_twice(self):
        self.says(MERGE)
        self.set(lose_answer=True)
        self.assertEqual(self.act("merge", 41).returncode, 1)
        self.assertEqual(self.turns(), ["close"])
        self.assertEqual(len(self.merged), 1)

    def test_the_owner_reads_why_github_refused(self):
        self.says(MERGE)
        for why in ("Merge commits are not allowed on this repository. (HTTP 405)", "Not Found (HTTP 404)"):
            self.set(fail={"gh merge": f"gh: {why}"})
            self.says(MERGE)
            self.assertEqual(self.turns(), ["merge"])
            self.assertIn(why, self.last_comment())

    def test_another_merge_just_before_leaves_the_answer(self):
        self.says(MERGE)
        self.set(fail={"gh merge": "gh: Base branch was modified. Review and try the merge again. (HTTP 405)"})
        self.assertEqual(self.turn(), ["merge"])
        self.set(fail={})
        self.assertEqual(self.turns(), ["merge"])
        self.assertEqual(self.merged, [[41, A, "merge"]])

    def test_a_merge_waits_for_github_to_compute(self):
        self.says(MERGE)
        self.pr(41, computing=1)
        self.assertEqual(self.act("merge", 41).returncode, 0)
        self.assertEqual(len(self.merged), 1)

    def test_a_merge_that_always_fails_does_not_wake_an_agent_each_minute(self):
        self.says(MERGE)
        self.set(fail={"gh merge": "gh: the connection was closed"})
        self.assertEqual(self.turn(), ["merge"])
        self.assertEqual(self.jobs(), {"merge 41": "blocked"})
        self.assertIn("did not finish it", self.scanned[0]["reason"])
        self.later()
        self.assertEqual(self.jobs(), {"merge 41": "ready"})

    def test_the_method_of_the_config(self):
        self.configure(merge_method="squash")
        self.says(MERGE)
        self.turns()
        self.assertEqual(self.merged, [[41, A, "squash"]])


if __name__ == "__main__":
    unittest.main()
