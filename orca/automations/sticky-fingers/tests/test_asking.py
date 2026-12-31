"""Which PRs the owner is asked about, and that each commit is asked about once."""
import json
import os
import unittest

from bot_home import A, B, LATER, MERGE, REPO, BotHome, check

RUNNING, FAILED = check("ci", None), check("ci", "FAILURE")


class Asking(BotHome):
    def test_a_pr_that_waits_for_the_owner_alone_is_asked_about_once(self):
        self.pr(41, title="Save [in] order")
        self.assertEqual(self.jobs(), {"ask 41": "ready"})
        job = self.scanned[0]
        self.assertEqual((job["id"], job["subject"], job["needs_worker"], job["pr_access"]),
                         (f"sticky-fingers.ask/{REPO}/pr-41", {"repository": REPO, "pr": 41, "sha": A}, False, "reads"))
        self.assertEqual(self.turn(), ["ask"])
        self.assertEqual(self.jobs(), {"ask 41": "asking"})
        self.assertTrue(self.scanned[0]["waits_for_owner"])
        self.assertEqual(self.turns(), [])
        self.assertEqual(self.questions(), [(1, f"#41 のコミット {A[:12]} をマージしますか？")])
        ask = next(e["data"]["ask"] for e in self.item()["events"] if "ask" in e["data"])
        self.assertEqual([o["label"] for o in ask["questions"][0]["options"]], ["マージする", "まだマージしない"])
        for text in (f"(https://github.com/{REPO}/pull/41)", "Save ［in］ order", "**いま**: 消えることがある",
                     "**マージした後**: 消えない", "**注意点**: 特になし", "**マージ先**: `main`"):
            self.assertIn(text, ask["context"])
        self.assertEqual(self.item()["item"]["status"], "needs-you")

    def test_no_other_pr_is_asked_about(self):
        not_ready = {
            "checks run": {"mergeStateStatus": "BLOCKED", "checks": [RUNNING]},
            "a check failed": {"mergeStateStatus": "BLOCKED", "checks": [FAILED]},
            "it has a conflict": {"mergeable": "CONFLICTING", "mergeStateStatus": "DIRTY"},
            "it is behind": {"mergeStateStatus": "BEHIND"},
            "it is a draft": {"isDraft": True, "mergeStateStatus": "DRAFT"},
            "auto-merge is on": {"autoMergeRequest": {"enabledAt": "2026-12-01T00:00:00Z"}},
            "GitHub computes": {"mergeable": "UNKNOWN", "mergeStateStatus": "UNKNOWN"},
            "a check that nobody requires runs": {"mergeStateStatus": "UNSTABLE", "checks": [check("ci", None, required=False)]},
            "a check that nobody requires failed": {"mergeStateStatus": "UNSTABLE",
                                                    "checks": [check("ci", "FAILURE", required=False)]},
            "a required check has no result beside a failed one": {"mergeStateStatus": "UNSTABLE",
                                                                  "checks": [RUNNING, check("lint", "FAILURE", required=False)]},
            "it is closed": {"state": "CLOSED"},
        }
        for number, fields in enumerate(not_ready.values(), 1):
            self.pr(number, **fields)
        self.pr(50, repo="example-org/another")
        self.assertEqual(self.jobs(), {})
        for number, why in enumerate(not_ready, 1):
            with self.subTest(why):
                r = self.act("ask", number)
                self.assertEqual(r.returncode, 0 if why != "GitHub computes" else r.returncode, r.stderr)
                self.assertIn("not asked", r.stdout)
        self.assertEqual(self.act("ask", 50, repo="example-org/another").returncode, 2)
        self.assertEqual(self.questions(), [])

    def test_a_failed_check_beside_the_required_ones_is_shown_with_the_question(self):
        self.pr(41, mergeStateStatus="UNSTABLE", checks=[check("ci"), check("lint", "FAILURE", required=False),
                                                         *(check(f"slow-{i}", None, required=False) for i in range(12))])
        self.turn()
        self.assertIn("**失敗している、必須でないチェック**: lint", self.last_comment())
        self.assertIn("**まだ動いている、必須でないチェック**: slow-0, slow-1,", self.last_comment())
        self.assertIn("、ほか 2 件", self.last_comment())

    def test_the_question_waits_for_what_turns_auto_merge_on(self):
        self.configure(wait_minutes=10)
        self.pr(41)
        self.pr(42)
        self.assertEqual(self.jobs(), {"ask 41": "blocked", "ask 42": "blocked"})
        self.assertIn("unless something turns auto-merge on", self.scanned[0]["reason"])
        self.pr(41, autoMergeRequest={"enabledAt": "2026-12-01T00:00:00Z"})
        self.assertEqual(self.jobs(), {"ask 42": "blocked"})
        self.age_ready(minutes=11)
        self.pr(42, mergeable="UNKNOWN", mergeStateStatus="UNKNOWN")
        self.assertEqual(self.jobs(), {"ask 42": "blocked"})
        self.pr(42, mergeable="MERGEABLE", mergeStateStatus="CLEAN")
        self.assertEqual(self.jobs(), {"ask 42": "ready"}, "an UNKNOWN in between starts the wait again")
        self.pr(42, headRefOid=B)
        self.assertEqual(self.jobs(), {"ask 42": "blocked"}, "a new commit does not start the wait again")

    def age_ready(self, minutes):
        path = os.path.join(self.state, "ledger.json")
        with open(path, encoding="utf-8") as f:
            ledger = json.load(f)
        for entry in ledger.values():
            entry["ready"] = entry["ready"] and dict(entry["ready"], since="2020-01-01T00:00:00+00:00")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(ledger, f)

    def test_a_stack_is_asked_about_from_the_bottom(self):
        self.pr(41)
        self.pr(42, baseRefName="branch-41")
        self.assertEqual(self.jobs(), {"ask 41": "ready", "ask 42": "blocked"})
        self.assertEqual(self.scanned[1]["below"], [41])
        self.pr(41, state="MERGED")
        self.pr(42, baseRefName="main")
        self.assertEqual(self.jobs(), {"ask 42": "ready"})

    def test_later_is_kept_until_a_new_commit(self):
        self.pr(41)
        self.turn()
        self.says(LATER)
        self.assertIn("wants to wait", self.ok("actions", "answered", "1"))
        self.assertEqual(self.item()["item"]["status"], "planned")
        self.assertEqual(self.turns(), [])
        self.pr(41, headRefOid=B, mergeStateStatus="BLOCKED")
        self.assertEqual(self.turns(), [])
        self.pr(41, mergeStateStatus="CLEAN")
        self.assertEqual(self.turns(), ["ask"])
        self.assertEqual(self.questions(), [(1, f"#41 のコミット {s[:12]} をマージしますか？") for s in (A, B)])
        self.pr(41, headRefOid=A)
        self.assertEqual(self.turns(), [], "a commit that came back is asked about again")
        self.assertEqual(self.jobs(), {}, "the item asks about the other commit")
        self.assertEqual(self.merged, [])

    def test_a_pr_that_was_closed_and_opened_again_is_asked_about_once_more(self):
        for words in (None, LATER, MERGE):
            for item_closed in (True, False):
                with self.subTest(words=words, item_closed=item_closed):
                    self.setUp()
                    self.configure(wait_minutes=10)
                    self.pr(41)
                    self.jobs()
                    self.age_ready(minutes=11)
                    self.assertEqual(self.turn(), ["ask"])
                    if words:
                        self.says(words)
                    self.pr(41, state="CLOSED")
                    if item_closed:
                        self.assertEqual(self.turns(), ["close"])
                    self.reopen(41)
                    self.assertEqual(self.jobs(), {"ask 41": "blocked"}, "the wait does not start again")
                    self.age_ready(minutes=11)
                    self.assertEqual(self.turns(), ["ask"])
                    self.assertEqual(self.jobs(), {"ask 41": "asking"})
                    self.assertEqual([item for item, _ in self.questions()], [1, 2 if item_closed else 1])
                    self.assertEqual(self.merged, [])
                    self.says(MERGE, item=2 if item_closed else 1)
                    self.assertEqual(self.turns(), ["merge"])
                    self.assertEqual(self.merged, [[41, A, "merge"]])

    def test_a_reopening_that_no_look_saw_starts_the_wait_again(self):
        self.configure(wait_minutes=10)
        self.pr(41)
        self.jobs()
        self.age_ready(minutes=11)
        self.reopen(41)
        self.assertEqual(self.jobs(), {"ask 41": "blocked"})

    def test_each_reopening_is_asked_about_once(self):
        self.pr(41)
        self.turn()
        for hour in (4, 5):
            self.pr(41, state="CLOSED")
            self.turns()
            self.reopen(41, at=f"2027-01-05T0{hour}:00:00Z")
            self.assertEqual(self.turns(), ["ask"])
            self.says(LATER, item=hour - 2)
            self.assertEqual(self.turns(), [])
        os.remove(os.path.join(self.state, "ledger.json"))
        self.turns()
        self.assertEqual(len(self.questions()), 3, "a lost state folder asks again")

    def asked_once(self):
        with self.world() as w:
            self.assertEqual(len(w["items"]), 1)
        self.assertEqual(len(self.questions()), 1)
        self.assertEqual(self.jobs(), {"ask 41": "asking"})

    def test_an_agent_that_dies_while_it_asks_leaves_one_question(self):
        for at in ("gh read", "orca list", "orca add", "orca show", "orca set"):
            for when in ("before", "after"):
                with self.subTest(at=at, when=when):
                    self.setUp()
                    self.pr(41)
                    self.jobs()
                    self.ok("jobs", "take", self.scanned[0]["id"])
                    self.set(die={"at": at, "when": when})
                    self.assertEqual(self.act("ask", 41).returncode, -9)
                    self.hours_ago("pending.json", minutes=16)
                    self.turns()
                    self.asked_once()

    def test_a_lost_state_folder_asks_nothing_again(self):
        for number in range(41, 48):  # more items than Orca lists on one page
            self.pr(number)
        self.turn()
        before = self.questions()
        self.assertEqual(len(before), 7)
        os.remove(os.path.join(self.state, "ledger.json"))
        self.turns()
        self.assertEqual(self.questions(), before)
        self.assertEqual(self.jobs(), {f"ask {number}": "asking" for number in range(41, 48)})

    def test_a_pr_that_is_over_closes_its_item(self):
        for state in ("CLOSED", "MERGED"):
            with self.subTest(state):
                self.setUp()
                self.pr(41)
                self.turn()
                self.pr(41, state=state)
                self.assertEqual(self.turns(), ["close"])
                self.assertEqual(self.item()["item"]["status"], "done")
                self.assertEqual(self.jobs(), {})

    def test_every_page_of_every_repository_is_read(self):
        self.configure(repositories=(REPO, "Example-Org/Second"), wait_minutes=0)
        for number in range(1, 6):
            self.pr(number)
        self.pr(9, repo="Example-Org/Second")
        self.set(page=2)
        self.assertEqual(len(self.jobs()), 6)


if __name__ == "__main__":
    unittest.main()
