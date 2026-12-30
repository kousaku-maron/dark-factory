"""An issue that a bot, such as CI, opened: a repair whose PR leaves it open for the bot. Real scripts against the fake
gh, in the bot home of test_aerosmith.BotHome."""
import json
import os
import subprocess
import unittest

import test_aerosmith
from test_aerosmith import A, AUTOMATION, base_config, base_fixture, body, issue, key, pr, row

ONE, TWO, BODY = key(1), key(2), body(A)
REPAIR = f"{ONE}-b1"
SHA = "0123456789abcdef0123456789abcdef01234567"


class BotIssues(test_aerosmith.BotHome):
    """Ticket A has a body task and issues 1 and 2, all unlabeled. A bot opened issue 1."""

    def setUp(self):
        super().setUp()
        self.write_config(dict(base_config(), max_parallel_workers=9))
        self.write_fixture(dict(base_fixture(), rows=[row(A, text=f"{issue(1)} {issue(2)}")]))
        self.run_the_precheck()
        self.edit_task(ONE, opened_by_bot=True)

    def edit_task(self, tid, **changes):
        ledger = self.ledger()
        ledger["tasks"][tid].update(changes)
        with open(os.path.join(self.state, "state.json"), "w") as f:
            json.dump(ledger, f)

    def run_the_precheck(self):
        """A precheck whose batch is claimed and released, so that the next one is not busy; returns the batch."""
        self.assertEqual(self.precheck().returncode, 0)
        batch = self.ok("claim")
        self.ok("release", batch["generated_at"])
        return batch

    def start_repair(self):
        self.run_the_precheck()
        self.ok("route")
        b = self.start()
        self.assertEqual(b["bundle"], REPAIR)
        return b

    def result(self, code, bundle=REPAIR, **report):
        """`done` with the report, which must exit with `code`; returns its links, and stderr in self.said."""
        r = self.done(bundle, **dict({"pr": pr(5), "handled": [ONE]}, **report))
        self.said = r.stderr
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return json.loads(r.stdout)["links"]

    def run_the_given_command(self):
        [command] = [line for line in self.said.splitlines() if "gh pr edit" in line]
        subprocess.run(["sh", "-c", command], check=True, env=self.env(), capture_output=True)


class FromStartToClose(BotIssues):
    def test_it_is_a_repair_whose_pr_leaves_it_open_until_its_bot_closes_it(self):
        batch = self.run_the_precheck()
        self.assertEqual([t["id"] for e in batch["triage"] for t in e["tasks"]], [BODY, TWO])
        self.assertIn(ONE, batch["route"])
        for t, lab in ((BODY, "feature"), (TWO, "feature")):
            self.ok("label", t, lab)
        self.assertEqual(self.ok("route")["routes"][0]["mode"], "new_pr")
        b = self.start()
        self.assertEqual([(t["id"], t["action"], t["opened_by_bot"]) for t in b["tasks"]], [(ONE, "repair", True)])

        self.edit_pr(pr(5), state="OPEN", isDraft=True, body="What changed.\n\nPart of #1\n")
        self.assertEqual(self.result(0), {"status": "ok", "missing": {}, "extra": [], "closes_on_merge": None})
        self.assertEqual((self.tasks()[ONE], self.said), ("in_pr", ""))

        self.edit_pr(pr(5), state="MERGED")
        self.assertEqual(self.precheck().returncode, 1, "the merge wakes no agent")
        self.assertEqual(self.tasks()[ONE], "merged")
        self.assertEqual(self.ledger()["bundles"][REPAIR]["state"], "merged")

        for name, state in (("before CI runs", "OPEN"), ("after CI closes it", "CLOSED")):
            with self.subTest(name):
                self.write_gh(dict(self.gh, issues={issue(1): state}))
                before = self.ledger()
                self.assertEqual(self.precheck().returncode, 1)
                self.assertIsNone(self.state_file("pending.json"))
                self.assertIsNone(self.state_file("stop.json"))
                self.assertEqual(self.ok("route")["routes"], [])
                self.assertIsNone(self.start())
                self.assertEqual(self.ledger(), before)
                self.assertEqual(self.result(0)["status"], "ok", "the same report again asks for no closing line")


class TheActionIsTheProgramsChoice(BotIssues):
    def test_no_label_makes_it_anything_else(self):
        for name in ("bug", "improvement", "feature", "verification"):
            with self.subTest(name):
                self.edit_task(ONE, state="unlabeled", label=None, action=None, goal=None)
                self.assertEqual(self.ok("label", ONE, name),
                                 {"id": ONE, "label": name, "action": "repair", "state": "open"})
                self.assertEqual(self.ledger()["tasks"][ONE]["goal"]["key"], ONE)

    def test_no_goal_pr_is_looked_for(self):
        self.write_gh({"issues": {issue(1): {"body": "since #100"}}, "prs": {pr(100): {"state": "MERGED"}}})
        self.run_the_precheck()
        self.assertEqual(self.ledger()["tasks"][ONE]["candidates"], [])
        r = self.run_script("state.py", "target", ONE, "100", "--source", "inferred", "--evidence", "x")
        self.assertIn("it takes no goal", r.stderr)

    def test_a_stopped_one_opens_again_as_a_repair(self):
        self.run_the_precheck()
        self.ok("stop-task", ONE, "somebody works on it")
        self.assertEqual(self.ok("reopen-task", ONE)["state"], "open")
        self.assertEqual(self.ledger()["tasks"][ONE]["action"], "repair")

    def test_one_that_closes_before_the_work_is_closed(self):
        self.write_gh({"issues": {issue(1): "CLOSED"}})
        self.run_the_precheck()
        self.assertEqual(self.tasks()[ONE], "closed")


class ItsPrDoesNotCloseIt(BotIssues):
    def test_a_closing_line_is_to_be_replaced(self):
        self.start_repair()
        self.edit_pr(pr(5), state="OPEN", body="Closes #1\n")
        found = self.result(3)
        self.assertEqual((found["missing"], found["extra"]), ({ONE: "Part of #1"}, [ONE]))
        self.assertIn("closing keyword", self.said)
        self.run_the_given_command()
        self.edit_pr(pr(5), body=self.gh["prs"][pr(5)]["body"].replace("Closes #1", ""))
        self.assertEqual(self.result(0)["status"], "ok")

    def test_a_missing_line_is_named_and_the_command_adds_it(self):
        self.start_repair()
        self.edit_pr(pr(5), state="OPEN", body="What changed.\n")
        found = self.result(3)
        self.assertEqual((found["missing"], found["extra"]), ({ONE: "Part of #1"}, []))
        self.assertIn(f"does not have the line for {ONE}", self.said)
        self.assertIn("in the report as well", self.said)
        self.assertEqual(self.tasks()[ONE], "in_pr", "the report is recorded all the same")
        self.run_the_given_command()
        self.assertEqual(self.gh["prs"][pr(5)]["body"], "Part of #1\n\nWhat changed.\n\n")
        self.result(0)

    def test_every_way_to_close_it_counts_beside_the_line_too(self):
        self.start_repair()
        for name, entry in {"the line": {"body": "Part of #1\n\nCloses #1\n"},
                            "a keyword GitHub has not linked yet": {"body": "Part of #1\n\nFixes #1 at last\n"},
                            "the title": {"body": "Part of #1\n", "title": "Fix #1: wait for the save"},
                            "a link on the PR": {"body": "Part of #1\n", "links": [issue(1)]},
                            "another base": {"body": "Part of #1\n\nResolves #1\n", "baseRefName": "release/x"}}.items():
            with self.subTest(name):
                self.write_gh({"prs": {pr(5): dict(entry, state="OPEN")}})
                found = self.result(3)
                self.assertEqual((found["missing"], found["extra"]), ({}, [ONE]))
                self.assertNotIn("gh pr edit", self.said)

    def test_one_fixed_in_part_is_not_closed_either_and_goes_on_in_the_same_pr(self):
        self.start_repair()
        self.edit_pr(pr(5), state="OPEN", isDraft=True, body="Closes #1\n", title="Fix #1")
        self.assertEqual(self.result(3, handled=[])["extra"], [ONE])
        self.edit_pr(pr(5), title="Wait for the save", body="Part of #1\n", baseRefName="release/x")
        self.assertIsNone(self.result(0, handled=[])["closes_on_merge"])
        self.run_the_precheck()
        self.assertEqual(self.ok("route")["routes"][0]["to"], "reopen")

    def test_a_merge_that_closed_it_is_for_the_owner(self):
        self.start_repair()
        self.edit_pr(pr(5), state="MERGED", body="Closes #1\n")
        found = self.result(3)
        self.assertEqual((found["missing"], found["extra"]), ({}, [ONE]))
        self.assertIn("check that it is open", self.said)
        self.assertNotIn("by hand", self.said)

    def test_after_the_merge_a_missing_line_no_longer_matters(self):
        self.start_repair()
        self.edit_pr(pr(5), state="MERGED", body="What changed.\n")
        self.assertEqual(self.result(0)["status"], "ok")

    def test_its_fix_gets_a_comment_like_any_other(self):
        self.write_config(dict(base_config(), max_parallel_workers=9, post_fix_comments="true"))
        self.start_repair()
        self.write_gh({"files": [f"{SHA}/a.py"], "prs": {pr(5): {"state": "OPEN", "isDraft": True,
                                                                "body": "Part of #1\n"}}})
        self.result(0, handled=[])
        self.start_repair()
        self.result(0, fixes={ONE: {"commit": SHA, "path": "a.py", "lines": "1", "reason": "It waits."}})
        [comment] = self.gh["comments"][pr(5)]
        self.assertIn("issue #1: It waits.", comment)


class BesideOtherIssues(BotIssues):
    """PR 5 is the repair of issue 1 and caused issue 2."""

    def setUp(self):
        super().setUp()
        self.start_repair()
        self.edit_pr(pr(5), state="OPEN", isDraft=True, headRefName="fix/one", body="Part of #1\n")
        self.result(0)
        self.ok("label", TWO, "bug")
        self.ok("target", TWO, "5", "--source", "inferred", "--evidence", "x")
        self.ok("route")
        self.assertEqual(self.start()["bundle"], "pr#5-b1")

    def test_each_issue_has_the_line_of_its_own_kind(self):
        self.edit_pr(pr(5), body="Part of #1\nCloses #2\n")
        self.assertEqual(self.result(0, "pr#5-b1", handled=[TWO]),
                         {"status": "ok", "missing": {}, "extra": [], "closes_on_merge": True})
        self.assertEqual(self.result(0)["status"], "ok")

    def test_the_other_line_does_not_do_for_an_issue_no_bot_opened(self):
        self.edit_pr(pr(5), body="Part of #1\nPart of #2\n")
        self.assertEqual(self.result(3, "pr#5-b1", handled=[TWO])["missing"], {TWO: "Closes #2"})

    def test_the_second_worker_may_not_close_the_bots_issue_either(self):
        self.edit_pr(pr(5), body="Part of #1\nCloses #1\nCloses #2\n")
        found = self.result(3, "pr#5-b1", handled=[TWO])
        self.assertEqual((found["missing"], found["extra"]), ({}, [ONE]))


class InAPrOfAnotherBundle(BotIssues):
    """PR 7 is of the ticket's bundle, and issue 1 has no PR yet."""

    def start_the_ticket(self, *tids):
        self.start_repair()
        for t in (BODY, TWO):
            self.ok("label", t, "bug" if t in tids else "feature")
        if TWO in tids:
            self.ok("target", TWO, "none", "--source", "inferred", "--evidence", "x")
        self.ok("route")
        self.assertEqual(self.start()["bundle"], f"{A}-b1")

    def test_it_may_not_be_closed(self):
        self.start_the_ticket(BODY, TWO)
        self.edit_pr(pr(7), state="OPEN", body="Closes #1\nCloses #2\n")
        found = self.result(3, f"{A}-b1", pr=pr(7), handled=[BODY, TWO])
        self.assertEqual((found["missing"], found["extra"]), ({}, [ONE]))

    def test_also_not_when_the_bundle_has_no_issue(self):
        self.start_the_ticket(BODY)
        self.edit_pr(pr(7), state="OPEN", body="Closes #1\n")
        self.assertEqual(self.result(3, f"{A}-b1", pr=pr(7), handled=[BODY])["extra"], [ONE])


class FromNotion(BotIssues):
    def test_an_issue_a_ticket_names_is_no_bot_issue_whoever_opened_it(self):
        self.write_gh({"issues": {issue(3): {"author": {"is_bot": True, "login": "app/github-actions"}}}})
        self.edit_rows(**{A: {"body": f"{issue(1)} {issue(2)} {issue(3)}", "edited": "2026-12-02T00:00:00.000Z"}})
        batch = self.run_the_precheck()
        needs = {t["id"]: t["needs"] for e in batch["triage"] for t in e["tasks"]}
        self.assertEqual(needs[key(3)], ["label", "target"])
        self.assertNotIn("opened_by_bot", self.ledger()["tasks"][key(3)])


class Manual(unittest.TestCase):
    def test_the_worker_is_told_the_line_and_where_no_keyword_may_be(self):
        folder = os.path.join(AUTOMATION, "skills", "aerosmith")
        with open(os.path.join(folder, "SKILL.md")) as f:
            self.assertIn('[repair.md](repair.md) gives under "When a bot opened the issue".', f.read())
        with open(os.path.join(folder, "repair.md")) as f:
            repair = f.read()
        self.assertIn("\n## When a bot opened the issue\n", repair)
        self.assertIn("Give the issue a `Part of #N` line of its own in the description, and no `Closes` line", repair)
        self.assertIn("in the description, the title, or a commit message", repair)
