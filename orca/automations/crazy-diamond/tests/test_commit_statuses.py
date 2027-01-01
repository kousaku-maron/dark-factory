"""The commit statuses crazy-diamond writes with publish_commit_status: when each one is written over the life of a PR, and
what the owner hears when it cannot be. test_status_judgment.py has which one a PR gets. The scripts run against
tests/fake_gh.py, which keeps each status it gets.
"""
import json
import os
import re
import time
import unittest

from test_crazy_diamond import REPO, check, comment, pr_node, running
from test_status_judgment import HEAD, NEXT_HEAD, PASSED, mark, thread
from test_stack_order import StackCase, key
import crazy_diamond  # on sys.path since the tests above
import github
import pr_search

DONE = ("success", "残っているものはありません")
NEW = ("pending", "新しいコミットを確認しています")
WAITS = ("pending", "対応の順番を待っています")
RUNS = ("pending", "worker が対応しています")
HELD = ("pending", "ほかの作業が終わるのを待っています")
CANNOT_START = ("error", "worker を始められません。Bot の設定を確認してください")
ONE_COMMENT = ("failure", "残っています: 終わっていないコメント 1 件")
CONFLICTS = ("failure", "残っています: コンフリクト")
FORBIDDEN = "gh: Resource not accessible by personal access token (HTTP 403)"
REFUSED = (f'GitHub refuses the commit status "crazy-diamond" on {REPO} (HTTP 403); with 403 or 404, gh has no push '
           "access there")
TAKEN = (f'something else writes the commit status "crazy-diamond" on {REPO}, so crazy-diamond leaves it alone; set '
         "another name in commit_status")


def pr(number=1, sha=HEAD, checks=(PASSED,), **fields):
    return pr_node(number, sha=sha, checks=checks, **fields)


class Config(unittest.TestCase):
    def parse(self, **more):
        return crazy_diamond.parse_config({"repositories": [REPO], **more}, "/bot")

    def test_the_settings(self):
        self.assertEqual((self.parse().publish_commit_status, self.parse().commit_status), (False, "crazy-diamond"))
        cfg = self.parse(publish_commit_status="true", commit_status="修正 / bot")
        self.assertEqual((cfg.publish_commit_status, cfg.commit_status), (True, "修正 / bot"))
        for name, bad in (("commit_status", ""), ("commit_status", True), ("commit_status", "a\nb"),
                          ("publish_commit_status", "yes"), ("publish_commit_status", None)):
            with self.subTest(name=name, bad=bad), self.assertRaisesRegex(crazy_diamond.ConfigError, f"^{name}: must be"):
                self.parse(**{name: bad})


class StatusCase(StackCase):
    """PR 1 at HEAD is in the baseline, and one precheck has seen it."""

    def setUp(self):
        super().setUp()
        self.on()
        self.baseline(pr())

    def on(self, **extra):
        self.config(publish_commit_status="true", **extra)

    def nodes(self):
        with open(self.fixture) as f:
            return json.load(f)["prs"]

    def statuses(self, name="crazy-diamond"):
        """{PR number: (state, description)} of what GitHub has under that name."""
        return {n["number"]: (c["state"].lower(), c["description"]) for n in self.nodes()
                for c in n["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"]
                if c.get("context") == name}

    def posts(self, calls=0):
        """[(endpoint, state)] of the statuses written, or tried, after that many calls of gh."""
        return [(c["full_argv"][3], json.loads(c["stdin"])["state"]) for c in self.calls()[calls:]
                if "POST" in c.get("full_argv", [])]

    def after(self, *nodes, code=1, **extra):
        """The statuses after a precheck with these PRs, or with GitHub as it is."""
        if nodes:
            self.set_prs(*nodes, **extra)
        r = self.precheck()
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return self.statuses()

    def break_launch(self):
        with open(os.path.join(self.home, "bot.json"), "w") as f:
            f.write("{")


class TheLifeOfAPr(StatusCase):
    def test_from_a_conflict_to_success(self):
        conflict = pr(mergeable="CONFLICTING")
        self.assertEqual(self.after(conflict, code=0), {1: WAITS})
        self.route_all()
        self.assertEqual(self.after(code=0), {1: WAITS})
        self.route_all()
        self.start_all()
        self.assertEqual(self.after(), {1: RUNS})
        self.assertEqual(self.after(pr(sha=NEXT_HEAD)), {1: RUNS})
        self.done(1, sha=NEXT_HEAD)
        self.assertEqual(self.after(), {1: DONE})

    def test_while_github_works_out_the_conflicts_nothing_is_said_to_wait_for_a_worker(self):
        """GitHub does that for every PR each time main moves."""
        self.assertEqual(self.after(pr(mergeable="UNKNOWN")), {1: ("pending", "待っています: コンフリクトの有無の確認")})
        self.assertEqual(self.after(pr()), {1: DONE})

    def test_what_a_worker_left_is_a_failure(self):
        for change, left in (({"mergeable": "CONFLICTING"}, CONFLICTS), ({"comments": [comment("C1")]}, ONE_COMMENT),
                             ({"checks": [check("lint")]}, ("failure", "残っています: CI の失敗 1 件"))):
            with self.subTest(change):
                self.baseline(pr())
                self.assertEqual(self.tick(pr(**change))[0], [key(1)])
                self.done(1, sha=HEAD)
                self.assertEqual(self.after(), {1: left})

    def test_a_push_is_first_only_seen(self):
        """GitHub lists the checks of a push some seconds after it."""
        self.assertEqual(self.after(), {1: DONE})
        self.assertEqual(self.after(pr(sha=NEXT_HEAD, checks=[])), {1: NEW})
        self.assertEqual(self.after(), {1: ("pending", "待っています: CI の結果")})
        self.assertEqual(self.after(pr(sha=NEXT_HEAD, checks=[running("ci")])), {1: ("pending", "待っています: CI の結果")})
        self.assertEqual(self.after(pr(sha=NEXT_HEAD)), {1: DONE})

    def test_a_hold(self):
        self.assertEqual(self.after(), {1: DONE})
        self.assertEqual(self.run_script("state.py", "hold", REPO, "1", "--for", "1h").returncode, 0)
        self.assertEqual(self.after(), {1: HELD})
        self.assertEqual(self.after(pr(mergeable="CONFLICTING")), {1: HELD})
        self.assertEqual(self.run_script("state.py", "release", REPO, "1").returncode, 0)
        self.assertEqual(self.after(code=0), {1: WAITS})

    def test_a_comment_from_before_the_setting_counts_until_it_is_finished(self):
        self.config()
        self.baseline(pr(threads=[thread(comment("C1"))]))
        self.on()
        self.assertEqual(self.after(), {1: ONE_COMMENT})
        self.assertEqual(self.state_file("seen.json")["prs"][key(1)]["open_comments"], {"C1": "2026-12-14T01:00:00Z"})
        self.assertEqual(self.after(pr(threads=[thread(comment("C1"), resolved=True)])), {1: DONE})
        self.assertEqual(self.state_file("seen.json")["prs"][key(1)]["open_comments"], {})

    def test_the_comments_before_the_newest_page_count(self):
        said = [comment(f"M{i}", author="alice", at="2026-12-14T00:00:00Z") for i in range(5)]
        for where in ({"comments": [comment("C1"), *said]}, {"threads": [thread(comment("C1"), *said)]},
                      {"reviews": [{**comment("C1", body="x"), "state": "COMMENTED"}, *said]},
                      {"threads": [thread(comment("C1")), *({**thread(m), "id": f"T-{m['id']}"} for m in said)]}):
            with self.subTest(list(where)):
                self.baseline(pr(**where))
                self.assertEqual(self.after(pr(**where), talk_page=2), {1: ONE_COMMENT})
                self.assertEqual(self.after(pr(**where), talk_page=2, no_older=True),
                                 {1: ("pending", "待っています: コメントの読み込み")})
                self.write_fixture({k: v for k, v in self.fx.items() if k not in ("talk_page", "no_older")})

    def test_the_older_comments_are_read_once_every_change_is_saved(self):
        changed = pr(mergeable="CONFLICTING", comments=[comment("M1", author="alice"), comment("M2", author="alice")])
        self.after(changed, code=0, talk_page=1, older_after=os.path.join(self.state, "pending.json"))
        self.assertEqual(self.state_file("seen.json")["prs"][key(1)]["open_comments"], {})

    def test_the_older_comments_are_not_waited_for_without_end(self):
        node = {"id": "PR_1", "comments": {"nodes": [], "pageInfo": {"hasPreviousPage": True, "startCursor": "1"}}}
        with self.assertRaisesRegex(github.GhError, "no time is left"):
            pr_search.complete_talk([node], time.monotonic())

    def test_an_excluded_pr_gets_none_and_keeps_the_one_it_has(self):
        self.on(exclude={"labels": ["skip"]})
        self.assertEqual(self.after(pr(labels=["skip"])), {})
        self.assertEqual(self.tick(pr(mergeable="CONFLICTING"))[0], [key(1)])
        calls = len(self.calls())
        self.assertEqual(self.after(pr(labels=["skip"])), {})
        self.assertEqual(self.after(pr(labels=["skip"], checks=[PASSED, mark("crazy-diamond", "SUCCESS")])), {1: ("success", "")})
        self.assertEqual(self.posts(calls), [])


def without_what_differs(saved):
    """What a state file holds, without open_comments, times, and the random names of runs."""
    if isinstance(saved, dict):
        return {k: without_what_differs(v) for k, v in saved.items() if k not in ("open_comments", "run", "dispatch")}
    if isinstance(saved, list):
        return [without_what_differs(v) for v in saved]
    return "TIME" if isinstance(saved, str) and re.match(r"\d{4}-\d\d-\d\dT", saved) else saved


class Writing(StatusCase):
    def test_a_second_run_writes_nothing_and_judges_the_same(self):
        self.after()
        calls = len(self.calls())
        self.assertEqual(self.after(), {1: DONE})
        self.assertEqual(self.posts(calls), [])
        [context] = [c for c in self.nodes()[0]["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"]
                     if c.get("context") == "crazy-diamond"]
        self.assertEqual(context["targetUrl"], f"https://github.com/{REPO}/pull/1#automation-status=crazy-diamond")

    def test_the_first_run_writes_none(self):
        self.assertEqual(self.posts(), [])
        self.assertEqual(self.statuses(), {})

    def test_the_configured_name(self):
        self.on(commit_status="bot / fixes")
        self.after()
        self.assertEqual((self.statuses("bot / fixes"), self.statuses()), ({1: DONE}, {}))

    def test_prs_with_one_head_get_the_worst_status_once(self):
        for order in ((1, 2), (2, 1)):
            nodes = [pr(n, mergeable="CONFLICTING" if n == 2 else "MERGEABLE") for n in order]
            self.baseline(*nodes)
            calls = len(self.calls())
            self.assertEqual(self.after(), {1: CONFLICTS, 2: CONFLICTS})
            self.assertEqual(self.posts(calls), [(f"/repos/{REPO}/statuses/{HEAD}", "failure")])

    def test_while_an_agent_works_only_a_success_is_taken_back(self):
        two = {"number": 2, "sha": NEXT_HEAD}
        self.baseline(pr(), pr(**two))
        self.assertEqual(self.after(), {1: DONE, 2: DONE})
        self.set_prs(pr(comments=[comment("C1")]), pr(**two))
        self.assertEqual(self.precheck().returncode, 0)  # pending.json is there now
        old = mark("crazy-diamond", "SUCCESS")
        calls = len(self.calls())
        self.assertIn("busy", self.assert_busy(
            pr(comments=[comment("C1")], checks=[PASSED, old]),
            pr(checks=[PASSED, old], comments=[comment("C2")], **two)))
        self.assertEqual(self.statuses(), {1: WAITS, 2: WAITS})
        self.assertEqual(len(self.posts(calls)), 2)
        calls = len(self.calls())
        self.assert_busy(pr(checks=[PASSED, mark("crazy-diamond", "FAILURE")]), pr(**two))
        self.assertEqual(self.posts(calls), [])

    def assert_busy(self, *nodes):
        self.set_prs(*nodes)
        before = {name: self.state_file(name) for name in ("seen.json", "heads.json", "pending.json", "workers.json")}
        r = self.precheck()
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual({name: self.state_file(name) for name in before}, before)
        return r.stdout

    def test_without_the_setting_nothing_is_written_or_read_for_it(self):
        self.config()
        calls = len(self.calls())
        self.assertEqual(self.after(pr(comments=[comment("M1", author="alice"), comment("M2", author="alice")]), talk_page=1), {})
        self.assertEqual(len(self.calls()) - calls, 1)
        self.assertNotIn("open_comments", self.state_file("seen.json")["prs"][key(1)])

    def test_the_setting_changes_nothing_but_the_open_comments(self):
        def history():
            """What the scripts do about a few changes, and all they save."""
            self.baseline(pr(), pr(2, sha=NEXT_HEAD, head="feature/2", base="feature/1"))
            did = []
            for changed in ({"mergeable": "CONFLICTING"}, {"checks": [check("lint"), running("ci")]},
                            {"checks": [check("lint")], "comments": [comment("C1")]}, {}):
                started, owner = self.tick(pr(**changed), pr(2, sha=NEXT_HEAD, head="feature/2", base="feature/1", **changed))
                did.append((started, owner))
                for number in [int(k[-1]) for k in started[:1]]:
                    self.done(number, sha=HEAD if number == 1 else NEXT_HEAD)
                did.append({name: without_what_differs(self.state_file(name)) for name in os.listdir(self.state)
                            if name.endswith(".json")})
            return did
        on = history()
        self.assertTrue(self.posts())
        self.config()
        self.assertEqual(history(), on)


class Problems(StatusCase):
    def test_a_name_that_something_else_writes_is_left_alone_and_told(self):
        self.after(pr(checks=[PASSED, {**mark("moody-blues", "SUCCESS"), "context": "crazy-diamond"}]), code=13)
        self.assertEqual(self.posts(), [])
        self.assertEqual({k: self.state_file("stop.json")[k] for k in ("code", "kind", "message", "reported")},
                         {"code": 13, "kind": "status", "message": TAKEN, "reported": False})

    def wakes(self):
        """The exit code of the Automation's precheck: 0 wakes the agent."""
        return self.run_script("automation-precheck.sh", cwd=self.home).returncode

    def test_a_refused_write_is_told_once_and_the_work_goes_on(self):
        refused = {"refuse_statuses": {REPO: FORBIDDEN}}
        self.after(pr(mergeable="CONFLICTING"), code=0, **refused)
        self.assertEqual([e["kind"] for e in self.state_file("pending.json")["events"]], ["conflict"])
        self.assertEqual((self.state_file("stop.json")["message"], self.state_file("stop.json")["reported"]), (REFUSED, False))
        self.route_all()
        self.start_all()
        self.assertEqual(self.wakes(), 0)
        self.assertEqual(self.run_script("state.py", "ack-stop", self.state_file("stop.json")["since"], "7").returncode, 0)
        self.assertEqual([self.wakes(), self.wakes()], [1, 1])
        self.assertTrue(self.state_file("stop.json")["reported"])
        self.after(pr(), refuse_statuses={})
        self.assertIsNone(self.state_file("stop.json"))

    def test_another_failure_is_only_a_warning_and_tried_again(self):
        self.set_prs(pr(), refuse_statuses={REPO: "gh: Bad Gateway (HTTP 502)"})
        r = self.precheck()
        self.assertEqual((r.returncode, self.state_file("stop.json")), (1, None))
        self.assertIn("HTTP 502", r.stderr)
        self.assertEqual(self.after(pr(), refuse_statuses={}), {1: DONE})

    def test_no_worker_can_start(self):
        two = pr(2, sha=NEXT_HEAD, comments=[comment("C1")])
        self.baseline(pr(), two)
        self.after()
        self.break_launch()
        self.assertEqual(self.after(pr(), two, code=10), {1: DONE, 2: CANNOT_START})
        self.assertEqual(self.state_file("stop.json")["kind"], "config")

    def test_a_run_that_stops_on_github_leaves_the_statuses(self):
        self.after()
        self.set_prs(*self.nodes(), fail={"exit": 1, "stderr": "boom"})
        self.assertEqual(self.precheck().returncode, 12)
        self.assertEqual(self.statuses(), {1: DONE})


if __name__ == "__main__":
    unittest.main()
