"""source: github, from the open issue to the merged PR: which issues the precheck takes, what it does with one
that somebody works on, and the config. The real scripts run against the fake gh and orca."""
import json
import os
import subprocess
import sys
import unittest

from github_home import ONE, GitHubHome, branch, github_config, triaged
from test_aerosmith import A, AUTOMATION, REPO, SCRIPTS, base_config, issue, key, pr, row

BUNDLE, SECOND = f"{ONE}-b1", f"{ONE}-b2"
OWNER, CI, STRANGER = ["User", "owner"], ["Bot", "github-actions"], ["User", "stranger"]
LATER = "2026-12-10T10:30:00Z"
STRANGE = "words-of-a-stranger"


class Repository(GitHubHome):
    """The bot is new, and the repository has no open issue."""

    def setUp(self):
        super().setUp()
        os.remove(os.path.join(self.state, "state.json"))
        self.write_gh({"branches": ["main"]})

    def precheck(self):
        return self.run_script("precheck.py")

    def open_issue(self, number=1, author=CI, **fields):
        self.edit_issue(number, **dict({"state": "OPEN", "author": author, "title": f"Title {number}"}, **fields))

    def delete_issue(self, number=1):
        left = {url: i for url, i in self.gh["issues"].items() if url != issue(number)}
        self.write_gh(dict(self.gh, issues=left, missing=[number]))

    def read(self, number=1, *more):
        """What a worker runs before it starts, and again before it opens its PR."""
        return subprocess.run([sys.executable, os.path.join(SCRIPTS, "issues.py"), "read", str(number), "--home", self.home,
                               *more], capture_output=True, text=True, env=self.env(), timeout=120)

    def list_issues(self):
        """The lines of what the owner sees, the total last."""
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "issues.py"), "list", "--home", self.home],
                           capture_output=True, text=True, env=self.env(), timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.splitlines()

    def ready_pr(self, url, name, body):
        self.open_pr(url, name, isDraft=False, reviewDecision="REVIEW_REQUIRED", body=body)

    def known(self):
        return self.tasks() if self.ledger() else {}


class FromTheIssueToItsEnd(Repository):
    def one_round(self, n, url):
        """A worker of the n-th round reads the issue, opens a PR that is ready, and reports it; the PR merges on its own."""
        b = self.begin(f"w{n}")
        self.assertEqual((b["bundle"], b["branch"], b["pr"], b["base"]), (f"{ONE}-b{n}", branch(1, n), None, None))
        self.assertEqual([(t["id"], t["label"], t["action"]) for t in b["tasks"]], [(ONE, "maintenance", "repair")])
        self.assertEqual(self.read().returncode, 0)
        self.ready_pr(url, b["branch"], "Closes #1\n")
        self.assertEqual(self.read().returncode, 0, "its own PR is no reason to stop")
        self.assertIsNone(self.tick(), "nor is it for the precheck")
        r = self.done(b["bundle"], pr=url, handled=[ONE])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["links"],
                         {"status": "ok", "missing": {}, "extra": [], "closes_on_merge": True})
        self.assertIsNone(self.tick())
        self.merge(url, f"2026-12-{9 + n}T10:00:00Z")
        self.assertIsNone(self.tick())
        self.assertEqual((self.tasks(), self.bundle(b["bundle"])["state"]), ({ONE: "merged"}, "merged"))

    def test_an_issue_of_a_bot_goes_the_same_way_as_one_of_a_person(self):
        for name, author in {"a person": OWNER, "a bot": CI}.items():
            with self.subTest(name):
                self.open_issue(author=author)
                self.assertEqual(self.precheck().returncode, 0)
                batch, _ = self.agent_run()
                self.assertEqual(([(t["id"], t["needs"]) for e in batch["triage"] for t in e["tasks"]], batch["route"]),
                                 ([(ONE, ["label"])], []))
                self.one_round(1, pr(101))
                for state in ("CLOSED", "OPEN"):
                    self.edit_issue(1, state=state, said=[[*author, LATER, "Still failing."]])
                    self.assertIsNone(self.tick(), "a comment does not bring it back")
                self.edit_issue(1, state="OPEN", reopened=[LATER])
                self.assertEqual(self.tick()["route"], [ONE])
                self.one_round(2, pr(102))
            self.setUp()

    def test_issues_of_a_bot_with_one_title_do_not_wait_for_each_other(self):
        self.at_once(2)
        for number in (1, 2, 3):
            self.open_issue(number, title="Tests fail on main")
        self.tick()
        self.assertEqual([self.begin(f"w{number}")["bundle"] for number in (1, 2)], [BUNDLE, f"{key(2)}-b1"])
        for number in (1, 2):
            self.ready_pr(pr(100 + number), branch(number, 1), f"Closes #{number}\n")
            self.assertEqual(self.done(f"{key(number)}-b1", pr=pr(100 + number), handled=[key(number)]).returncode, 0)
        self.assertEqual(self.begin("w3")["bundle"], f"{key(3)}-b1")

    def test_a_pr_may_merge_before_its_worker_reports(self):
        self.open_issue()
        self.tick()
        self.ready_pr(pr(101), self.begin("w1")["branch"], "Closes #1\n")
        self.merge(pr(101))
        self.assertIsNone(self.tick(), "the worker is not told to stop")
        self.assertEqual(self.done(BUNDLE, pr=pr(101), handled=[ONE]).returncode, 0)
        self.assertIsNone(self.tick())
        self.assertEqual(self.tasks(), {ONE: "merged"})

    def test_a_part_that_was_left_goes_on_in_the_same_pr_without_a_question(self):
        self.open_issue(author=OWNER)
        self.tick()
        self.ready_pr(pr(101), self.begin("w1")["branch"], "Part of #1\n")
        self.done(BUNDLE, pr=pr(101), handled=[])
        self.precheck()
        _, [route] = self.agent_run()
        self.assertEqual((route["to"], route["pr_state"]), ("reopen", "review"))
        self.assertEqual(self.begin("w2")["pr"]["url"], pr(101))


class WhichIssues(Repository):
    OWNERS = github_config(issues={"authors": ['"@me"', '"github-actions[bot]"'], "assignee": "@me"})

    def test_one_that_is_not_to_be_taken_stays_out(self):
        for name, fields in {"a stranger's": {"author": STRANGER}, "another bot's": {"author": ["Bot", "another"]},
                             "closed": {"state": "CLOSED"}}.items():
            with self.subTest(name):
                self.open_issue(**fields)
                self.assertIsNone(self.tick())
                self.assertEqual(self.known(), {})
                self.write_gh({"branches": ["main"]})
        self.open_issue()
        self.edit_pr(pr(50), body="Closes #1\n", author="teammate")
        self.assertIsNone(self.tick())
        self.edit_pr(pr(50), state="CLOSED")
        self.assertEqual(triaged(self.tick()), [ONE], "nobody works on it now")

    def test_a_skipped_one_stays_skipped(self):
        self.open_issue(author=OWNER)
        self.precheck()
        self.agent_run(default="feature")
        self.assertIsNone(self.tick())
        self.assertEqual(self.tasks(), {ONE: "skipped"})
        self.assertEqual(self.list_issues(), [
            "#1 拾わない（記録だけ: ラベル feature） | owner | Title 1",
            "拾う 0 件、待つ 0 件、拾わない 1 件。ほかに、作者が一覧にない issue が 0 件"])

    def test_one_that_the_owner_stops_by_hand_stays_out(self):
        self.open_issue()
        self.tick()
        self.assertIn("stop its bundle", self.run_script("state.py", "stop-task", ONE, "I fix it myself").stderr)
        self.ok("stop", BUNDLE, "I fix it\nmyself")
        self.assertIsNone(self.tick())
        self.assertEqual(self.tasks(), {ONE: "stopped"})
        self.assertEqual(self.list_issues(), [
            "#1 拾わない（止まっている: I fix it myself） | github-actions[bot] | Title 1",
            "拾う 0 件、待つ 0 件、拾わない 1 件。ほかに、作者が一覧にない issue が 0 件"])
        self.ok("reopen-task", ONE)
        self.assertIn("#1 拾う", self.list_issues()[0])
        self.assertEqual(self.tick()["route"], [ONE])

    def test_one_that_waits_leaves_the_queue_and_comes_back(self):
        self.write_config(self.OWNERS)
        self.open_issue(assigned=[OWNER])
        self.tick()
        self.edit_issue(1, assigned=[])
        self.assertIsNone(self.tick())
        self.assertEqual((self.tasks(), self.bundle()["state"]), ({ONE: "open"}, "stopped"))
        self.edit_issue(1, assigned=[STRANGER, OWNER])
        self.tick()
        self.assertEqual(self.begin("w1")["bundle"], SECOND)

    def test_a_worker_at_work_is_told_once(self):
        for name, changes, reason in (("not assigned", {"assigned": []}, "アサインされていない"),
                                      ("closed", {"state": "CLOSED"}, "the issue is closed")):
            with self.subTest(name):
                self.write_config(self.OWNERS)
                self.open_issue(assigned=[OWNER])
                self.tick()
                self.begin("w1")
                self.edit_issue(1, **changes)
                [entry] = self.tick()["changed"]
                self.assertEqual((entry["id"], entry["bundles"]), (ONE, [BUNDLE]))
                self.assertIn(reason, entry["reason"])
                self.assertIsNone(self.tick())
                self.assertEqual(self.read().returncode, 1)
            self.setUp()

    def test_a_deleted_one_that_waits_ends_and_the_others_go_on(self):
        self.open_issue()
        self.tick()
        self.open_issue(2)
        self.delete_issue()
        self.assertEqual(triaged(self.tick()), [key(2)])
        self.assertEqual((self.tasks(), self.bundle()["state"]), ({ONE: "closed", key(2): "bundled"}, "stopped"))
        self.assertIn("no issue with this number", self.ledger()["tasks"][ONE]["reason"])
        self.assertEqual(self.begin("w1")["bundle"], f"{key(2)}-b1")
        self.assertIsNone(self.tick())

    def test_a_deleted_one_ends_once_its_worker_reports_no_pr(self):
        self.open_issue()
        self.tick()
        self.begin("w1")
        self.delete_issue()
        self.assertEqual([entry["id"] for entry in self.tick()["changed"]], [ONE])
        self.assertEqual(self.done(BUNDLE, left=[ONE]).returncode, 0)
        self.assertIsNone(self.tick())
        self.assertEqual(self.tasks(), {ONE: "closed"})

    def test_one_off_the_list_stays_open_when_github_gives_no_answer_about_it(self):
        self.open_issue()
        self.tick()
        self.delete_issue()
        before = self.ledger()
        for broken in ({"fail": [issue(1)]}, {"no_access": [REPO]}):
            with self.subTest(broken):
                self.write_gh(dict(self.gh, missing=[], **broken))
                self.assertEqual(self.precheck().returncode, 13)
                self.assertEqual(self.ledger(), before)
            self.write_gh({k: v for k, v in self.gh.items() if k not in broken})

    def test_nothing_changes_when_github_gives_no_answer(self):
        self.open_issue()
        self.tick()
        before = self.ledger()
        for broken in ("states: [OPEN]", "closedByPullRequestsReferences", "user"):
            with self.subTest(broken):
                self.write_gh(dict(self.gh, fail=[broken]))
                self.assertEqual(self.precheck().returncode, 13)
                self.assertEqual(self.ledger(), before)

    def test_the_list_shows_what_the_bot_will_do(self):
        self.open_issue()
        self.open_issue(2)
        self.open_issue(3, author=STRANGER, title=STRANGE)
        self.tick()
        self.ready_pr(pr(101), self.begin("w1")["branch"], "Part of #1\nPart of #2\n")
        listed = "\n".join(self.list_issues())
        self.assertIn("#1 拾う", listed)
        self.assertIn("#2 待つ（開いた PR がある", listed, "the PR for issue 1 fixes issue 2 too")
        self.assertNotIn(STRANGE, listed)


class TheConfig(Repository):
    def stops(self, *said):
        r = self.precheck()
        self.assertEqual(r.returncode, 10, r.stdout + r.stderr)
        for text in said:
            self.assertIn(text, r.stdout)

    def stops_and_takes_nothing(self, *said):
        before = self.ledger()
        self.stops(*said)
        self.assertEqual((self.ledger(), self.known(), self.state_file("pending.json")), (before, {}, None))

    def test_what_belongs_to_the_other_source_is_refused(self):
        self.write_config(github_config(codex={"home": "x"}, notion={"title_property": "Name"}, jev={"enabled": "false"},
                                        adapter="x"))
        self.stops(*(f"{k}: not used with source: github" for k in ("codex", "notion", "jev", "adapter")))
        self.write_config(dict(base_config(), issues={"authors": ['"@me"']}))
        self.stops("issues: not used with source: notion")

    def test_a_wrong_value_is_named(self):
        self.write_config(github_config(source="gitlab"))
        self.stops("source: must be notion or github, not gitlab")
        self.write_config(github_config(repository="example-app"))
        self.stops("repository: must be OWNER/REPO")
        self.write_config(github_config(issues={"authors": ['"some one"'], "labels": ["x"]}))
        self.stops("issues.authors: ", "issues.labels: unknown key")
        self.write_config(github_config(issues={"assignee": "some one"}))
        self.stops("issues.assignee: must be ")

    def test_only_the_owners_issues_are_taken_by_default(self):
        config = github_config()
        del config["issues"]
        self.write_config(config)
        self.open_issue()
        self.open_issue(2, author=OWNER)
        self.tick()
        self.assertEqual(list(self.known()), [key(2)])

    def test_the_assignee_can_be_another_account(self):
        self.write_config(github_config(issues={"assignee": "teammate"}))
        self.open_issue(author=OWNER)
        self.open_issue(2, author=OWNER, assigned=[["User", "teammate"]])
        self.tick()
        self.assertEqual(list(self.known()), [key(2)])
        self.assertEqual((self.read(1).returncode, self.read(2).returncode), (1, 0))
        self.assertEqual(self.read(1, "--assignee", "owner").returncode, 2, "the config of the bot alone decides")

    def test_there_is_no_baseline(self):
        r = self.run_script("precheck.py", "--baseline")
        self.assertEqual(r.returncode, 10)
        self.assertIn("takes no baseline", r.stdout)

    def test_two_bots_do_not_take_the_issues_of_one_repository(self):
        other = os.path.join(self.home, "bots", "another", "config", "automations")
        os.makedirs(other)
        for repository, code in ((REPO.upper(), 10), ("example-org/other", 1)):
            with open(os.path.join(other, "aerosmith.yaml"), "w") as f:
                f.write(f'repository: "{repository}"\n')
            self.assertEqual(self.precheck().returncode, code)

    def test_a_bot_does_not_change_its_source(self):
        self.open_issue()
        self.tick()
        self.write_config(base_config())
        self.stops("work from another source than notion")
        os.remove(os.path.join(self.state, "state.json"))
        self.baseline()
        self.write_fixture(dict(self.fx, rows=[row(A)]))
        self.tick()
        self.write_config(github_config())
        self.stops("work from another source than github")

    def test_a_bot_that_took_no_issue_yet_does_not_change_to_notion(self):
        self.assertIsNone(self.tick())
        self.write_fixture(dict(self.fx, rows=[row(A)]))
        self.write_config(base_config())
        self.stops_and_takes_nothing("work from another source than notion")
        self.assertEqual(self.run_script("precheck.py", "--baseline").returncode, 10)
        self.assertEqual(self.known(), {})
        self.write_config(github_config())
        self.assertIsNone(self.tick(), "it goes on with the source it had")

    def test_a_bot_that_took_no_ticket_yet_does_not_change_to_github(self):
        self.write_fixture(dict(self.fx, rows=[]))
        self.write_config(base_config())
        self.baseline()
        self.open_issue()
        self.write_config(github_config())
        self.stops_and_takes_nothing("work from another source than github")

    def test_a_state_that_names_no_source_stops_and_says_what_to_add(self):
        self.assertIsNone(self.tick())
        ledger = self.ledger()
        ledger.pop("source", None)
        self.save("state", ledger)
        self.open_issue()
        self.stops_and_takes_nothing("state.json", '"source": "github"', '"source": "notion"')
        self.save("state", dict(ledger, source="github"))
        self.assertEqual(triaged(self.tick()), [ONE])


class Manual(unittest.TestCase):
    def read(self, name):
        with open(os.path.join(AUTOMATION, "skills", "aerosmith", name), encoding="utf-8") as f:
            return f.read()

    def test_the_text_of_an_issue_is_read_only_through_issues_py(self):
        self.assertIn("[issues.md](issues.md)", self.read("SKILL.md"))
        self.assertIn("issues.py read <N> --home", self.read("issues.md"))

    def test_the_pr_of_a_repair_and_of_an_issue_from_github_is_ready(self):
        self.assertIn("Open it ready for review, not as a draft", self.read("SKILL.md"))

    def test_the_owner_who_leaves_an_issue_of_a_bot_is_told_to_close_it(self):
        report = self.read("SKILL.md").split("## 7. When a worker reports")[1].split("\n## ")[0]
        without_pr, stopped = (next(line for line in report.splitlines() if line.startswith(n)) for n in ("2. ", "3. "))
        self.assertIn("close the issue on GitHub, because while it stays open, the next failure is not fixed", without_pr)
        self.assertIn("When a bot opened the issue, this question too says what step 2 says about closing it", stopped)

    def test_the_owner_is_not_told_to_close_an_issue_that_opens_again(self):
        report = self.read("SKILL.md").split("## 7. When a worker reports")[1].split("\n## ")[0]
        without_pr = next(line for line in report.splitlines() if line.startswith("2. "))
        self.assertIn("When the issue itself says that it opens again until something in the repository has changed", without_pr)
        self.assertIn("do not say to close it", without_pr)
        self.assertIn("until that has changed, the next check opens the same issue again", without_pr)
        self.assertIn("To leave it as it is, leave the issue open, because while it is open, no new one opens", without_pr)


if __name__ == "__main__":
    unittest.main()
