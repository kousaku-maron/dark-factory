"""The commit statuses moody-blues writes with publish_commit_status: which one each head gets, when it is written, and
what the owner hears when it cannot be. The scripts run against tests/fake_gh.py, which keeps each status it gets.
"""
import json
import os
import re
import time
import unittest
from unittest import mock

from test_authors import BOT, by
from test_moody_blues import (OTHER_REPO, REPO, SHA1, SHA2, SHA3, check_run, make_artifact, make_finding, make_past, model,
                              moody_blues, pr_node, status_ctx)
from test_refusals import CONFIG, INTERROGATE, KEY, ScriptCase
import commit_status
import pr_statuses
import state_files
import status_text
import turns
from commit_status import MAX_DESCRIPTION, marked_url

ON = CONFIG + "publish_commit_status: true\n"
STOP = "stopped (13 status): "
TAKEN = (f'something else writes the commit status "moody-blues" on {REPO}, so moody-blues leaves it alone; set another '
         "name in commit_status")
FORBIDDEN = "gh: Resource not accessible by personal access token (HTTP 403)"
REFUSED = (f'GitHub refuses the commit status "moody-blues" on {REPO} (HTTP 403); with 403 or 404, gh has no push access '
           "there")
CI_RUNS = [check_run("ci", None, status="IN_PROGRESS")]
CI_FAILED = [check_run("ci", "FAILURE")]
SUGGESTION = {"severity": "suggestion", "summary": "A clearer name"}

WAITS = ("pending", "検証の順番を待っています")
RUNS = ("pending", "検証しています")
CI_PENDING = ("pending", "CI の結果を待っています")
CI_STOPS = ("pending", "CI が成功したら検証します")
BASELINE = ("pending", "導入の前からあるコミットです。新しいコミットから検証します")
CANNOT_START = ("error", "検証を始められません。Bot の設定を確認してください")
PASSED = ("success", "マージを止める指摘はありません")
ONE_BLOCKS = ("failure", "マージを止める指摘が 1 件あります")


def mark(automation, name="moody-blues", state="SUCCESS"):
    return {**status_ctx(name, state), "description": "x",
            "targetUrl": marked_url(f"https://github.com/{REPO}/pull/1", automation)}


class Config(unittest.TestCase):
    def parse(self, **more):
        return moody_blues.parse_config({"repositories": [REPO], **more}, "/bot")

    def test_the_settings(self):
        self.assertEqual((self.parse().publish_commit_status, self.parse().commit_status), (False, "moody-blues"))
        cfg = self.parse(publish_commit_status="true", commit_status="検証 / moody-blues")
        self.assertEqual((cfg.publish_commit_status, cfg.commit_status), (True, "検証 / moody-blues"))
        for key, bad in (*(("commit_status", bad) for bad in
                           ("", " ", None, True, False, "true", "false", "a\nb", "a\n", "a\r", " a", "a ", 7, ["a"])),
                         *(("publish_commit_status", bad) for bad in ("yes", "", None, 1))):
            with self.subTest(key=key, bad=bad), self.assertRaisesRegex(moody_blues.ConfigError, f"^{key}: must be"):
                self.parse(**{key: bad})


class StatusCase(ScriptCase):
    def setUp(self):
        super().setUp()
        self.write_config(ON + INTERROGATE)
        self.seed_seen()

    def precheck(self, *args, code=None, **kwargs):
        """The run of a precheck that finds no pending.json, and only its own calls in the log of gh."""
        for path in (self.log, self.state_path("pending")):
            if os.path.exists(path):
                os.remove(path)
        r = self.run_script("precheck.py", *args, **kwargs)
        if code is not None:
            self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r

    @property
    def missing_skill(self):
        return "--agent", "claude", "--skills-home", self.skills_home.name

    def state_path(self, name):
        return os.path.join(self.home, "state", "moody-blues", f"{name}.json")

    def state(self, name):
        return state_files.read_json(self.state_path(name))

    def posts(self):
        """[(endpoint, state)] of the statuses the last precheck wrote or tried to."""
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8") as f:
            entries = [json.loads(line) for line in f]
        return [(e["argv"][3], json.loads(e["stdin"])["state"]) for e in entries if "POST" in e["argv"]]

    def statuses(self, name="moody-blues"):
        """{PR number: (state, description)} of what GitHub has under that name."""
        with open(self.fixture, encoding="utf-8") as f:
            nodes = json.load(f)["prs"]
        return {n["number"]: (c["state"].lower(), c["description"]) for n in nodes for commit in n["commits"]["nodes"]
                for c in (commit["commit"]["statusCheckRollup"] or {"contexts": {"nodes": []}})["contexts"]["nodes"]
                if c.get("context") == name}

    def write(self, **artifact):
        r = self.run_script("state.py", "write-artifact", stdin_text=json.dumps(
            make_artifact(**{"pr_number": 1, **artifact})))
        self.assertEqual(r.returncode, 0, r.stderr)

    def failed(self, failures, **record):
        self.write_state("workers.json", json.dumps({KEY: {
            "state": "failed", "head_sha": SHA1, "failures": failures, "failed_at": state_files.now_iso(), **record}}))


class WhatAHeadGets(StatusCase):
    def test_a_pr_that_waits_for_ci_or_its_turn(self):
        self.seed_seen({f"{REPO}#5": "5555555"})
        self.github(pr_node(1), pr_node(2, sha=SHA2, contexts=CI_RUNS), pr_node(3, sha=SHA3, contexts=CI_FAILED),
                    pr_node(4, sha="4444444", has_rollup=False), pr_node(5, sha="5555555"))
        self.precheck(code=0)
        self.assertEqual(self.statuses(), {1: WAITS, 2: CI_PENDING, 3: CI_STOPS, 4: CI_PENDING, 5: BASELINE})

    def test_a_worker_runs_on_this_head_or_an_older_one(self):
        self.github(pr_node(1))
        self.precheck(code=0)
        self.assertEqual(self.run_script("state.py", "next").returncode, 0)
        self.precheck(code=1)
        self.assertEqual(self.statuses(), {1: RUNS})
        self.github(pr_node(1, sha=SHA2))
        self.precheck(code=1)
        self.assertEqual(self.statuses(), {1: WAITS})

    def test_workers_that_leave_no_result_are_an_error_from_the_third_on(self):
        for failures, expected in ((2, WAITS), (3, ("error", "検証が 3 回続けて、結果を残さずに終わりました"))):
            with self.subTest(failures=failures):
                self.github(pr_node(1))
                self.failed(failures)
                self.precheck()
                self.assertEqual(self.statuses(), {1: expected})

    def test_the_result(self):
        for findings, expected in (
                ([], PASSED), ([make_finding(**SUGGESTION)], ("success", f"{PASSED[1]}（提案 1 件）")),
                ([make_finding(), make_finding(summary="Another"), make_finding(**SUGGESTION)],
                 ("failure", "マージを止める指摘が 2 件あります"))):
            with self.subTest(expected=expected):
                self.setUp()
                self.github(pr_node(1))
                self.write(findings=findings)
                self.precheck(code=1)
                self.assertEqual(self.statuses(), {1: expected})

    def test_a_clean_base_merge_does_not_pass_while_an_earlier_finding_stands(self):
        self.write(findings=[make_finding()])
        self.write(target_sha=SHA2, skills_run=[], review_mode="incremental", previous_sha=SHA1)
        self.github(pr_node(1, sha=SHA2))
        self.precheck(code=1)
        self.assertEqual(self.statuses(), {1: ONE_BLOCKS})
        self.write(target_sha=SHA3, past_findings=[
            make_past("F1", status="resolved", checked_by="verifier", status_note="It no longer happens")])
        self.github(pr_node(1, sha=SHA3))
        self.precheck(code=1)
        self.assertEqual(self.statuses(), {1: PASSED})

    def test_a_head_the_branch_went_back_to_has_its_own_result(self):
        self.write(findings=[make_finding()])
        self.write(target_sha=SHA2, past_findings=[
            make_past("F1", status="resolved", checked_by="verifier", status_note="It no longer happens")])
        self.github(pr_node(1))
        self.precheck(code=1)
        self.assertEqual(self.statuses(), {1: ONE_BLOCKS})

    def test_an_artifact_that_cannot_be_read(self):
        self.write_saved(f"example-org__example-app__1__{SHA1}.json", "{")
        self.github(pr_node(1))
        self.precheck(code=1)
        self.assertEqual(self.statuses(), {1: ("error", "検証の記録を読めません")})

    def test_a_pr_that_is_left_out_gets_none(self):
        self.write_config(ON + "exclude:\n  labels:\n    - skip\npath_globs:\n  - \"db/**\"\n")
        # test-reads: nothing
        many = [f"src/{i}.py" for i in range(100)]
        self.seed_seen({f"{REPO}#{n}": sha for n, sha in ((3, SHA3), (8, "8888888"), (9, "9999999"))})
        self.github(
            pr_node(1, labels=["skip"], files=["db/a.sql"]), pr_node(2, sha=SHA2, files=["src/a.py"]),
            pr_node(3, sha=SHA3, files=["src/a.py"]), pr_node(4, sha="4444444", files=["src/a.py"], contexts=CI_FAILED),
            # Nobody has asked for the files after the first 100 while CI runs or failed, nor for the baseline.
            pr_node(5, sha="5555555", files=many, files_total=101, contexts=CI_RUNS),
            pr_node(6, sha="6666666", files=many, files_total=101, contexts=CI_FAILED),
            pr_node(7, sha="7777777", files=many, files_total=101),
            pr_node(8, sha="8888888", files=many, files_total=101),
            pr_node(9, sha="9999999", files=["db/a.sql"]), pr_node(10, sha="aaaaaaa", files=["db/a.sql"], contexts=CI_FAILED),
            pr_files={f"{REPO}#7": [*many, "db/a.sql"]})
        self.precheck(code=0)
        self.assertEqual(self.statuses(), {7: WAITS, 9: BASELINE, 10: CI_STOPS})
        waiting = {n: self.state("heads")["prs"][f"{REPO}#{n}"]["waiting"] for n in (1, 2, 3, 9)}
        left_out = "never verified at this head (exclude or path_globs)"
        self.assertEqual(waiting, {1: left_out, 2: left_out, 3: left_out, 9: "never verified at this head (baseline)"})

    def test_a_pr_left_out_while_a_worker_runs_gets_none(self):
        self.write_config(ON + "exclude:\n  labels:\n    - skip\n")
        self.github(pr_node(1))
        self.precheck(code=0)
        self.assertEqual(self.run_script("state.py", "next").returncode, 0)
        for sha in (SHA1, SHA2):
            with self.subTest(sha=sha):
                self.github(pr_node(1, sha=sha, labels=["skip"]))
                self.precheck(code=1)
                self.assertEqual(self.statuses(), {})

    def test_a_fork_of_a_listed_author_gets_none(self):
        self.write_config(ON + 'authors:\n  - "@me"\n  - "dependabot[bot]"\n')
        self.github(by("alice", pr_node(1, fork=True)), by(BOT, pr_node(2, sha=SHA2)),
                    by(BOT, pr_node(3, sha=SHA3, fork=True)))
        self.precheck(code=0)
        self.assertEqual(self.statuses(), {1: WAITS, 2: WAITS})

    def test_prs_with_one_head_get_the_worst_status_once(self):
        self.write(pr_number=2)
        self.write(pr_number=3, findings=[make_finding()])
        for order in ((2, 3, 1), (1, 3, 2)):
            with self.subTest(order=order):
                self.github(*(pr_node(n) for n in order))
                self.precheck(code=0)
                self.assertEqual(self.posts(), [(f"/repos/{REPO}/statuses/{SHA1}", "failure")])
                self.assertEqual(self.statuses(), dict.fromkeys(order, ONE_BLOCKS))
                self.precheck(code=0)
                self.assertEqual(self.posts(), [])

    def test_every_sentence_fits_on_github_in_one_line(self):
        texts = [v for k, v in vars(status_text).items() if k.isupper()]
        texts += [status_text.no_result(10**6), status_text.blocked(10**6), status_text.passed(10**6)]
        for text in texts:
            self.assertTrue(text.splitlines() == [text] and len(text) <= MAX_DESCRIPTION, text)


class Writing(StatusCase):
    def test_a_second_run_writes_nothing_and_the_status_does_not_change_the_ci(self):
        self.github(pr_node(1), pr_node(2, sha=SHA2, contexts=CI_FAILED))
        self.precheck(code=0)
        self.assertEqual(len(self.posts()), 2)
        with open(self.fixture, encoding="utf-8") as f:
            contexts = json.load(f)["prs"][0]["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"]
        self.assertEqual(contexts[-1]["targetUrl"], f"https://github.com/{REPO}/pull/1#automation-status=moody-blues")
        self.precheck(code=0)
        self.assertEqual(self.posts(), [])
        self.assertEqual([(pr["key"], pr["ci"]) for pr in self.state("pending")["prs"]], [(KEY, "green")])

    def test_the_configured_name(self):
        self.write_config(ON + 'commit_status: "bot / verification"\n')
        self.github(pr_node(1, contexts=[check_run("ci"), mark("crazy-diamond")]))
        self.precheck(code=0)
        self.assertEqual(self.statuses("bot / verification"), {1: WAITS})
        self.assertEqual(self.statuses(), {1: ("success", "x")})

    def test_a_status_that_says_something_else_is_replaced(self):
        self.github(pr_node(1, contexts=[check_run("ci"), mark("moody-blues")]))
        self.precheck(code=0)
        self.assertEqual(self.statuses(), {1: WAITS})

    def test_the_first_run_writes_none_and_the_next_one_does(self):
        os.remove(self.state_path("seen"))
        self.github(pr_node(1))
        self.precheck(code=1)
        self.assertEqual(self.statuses(), {})
        self.precheck(code=1)
        self.assertEqual(self.statuses(), {1: BASELINE})

    def test_a_dry_run_only_says_what_it_would_write(self):
        self.github(pr_node(1))
        r = self.precheck("--dry-run", code=0)
        self.assertEqual(self.posts(), [])
        self.assertIn(f'would write the commit status "moody-blues" of {KEY}: {": ".join(WAITS)}\n', r.stderr)
        self.assertEqual([pr["key"] for pr in json.loads(r.stdout)["prs"]], [KEY])

    def test_without_the_setting_nothing_is_written_and_a_stop_goes_away(self):
        self.write_config(CONFIG + INTERROGATE)
        self.write_state("stop.json", json.dumps({"kind": "status"}))
        self.github(pr_node(1), pr_node(2, sha=SHA2, contexts=[check_run("ci"), mark(None)]))
        self.precheck(code=0)
        self.assertEqual(self.posts(), [])
        self.assertEqual(self.state_files(), ["heads.json", "pending.json", "seen.json", "state.lock", "workers.json"])
        self.precheck(*self.missing_skill, code=0)
        self.assertFalse(os.path.exists(self.log))

    def test_the_setting_changes_no_state_file(self):
        def files_with(config):
            self.setUp()
            self.write_config(config)
            self.github(pr_node(1), pr_node(2, sha=SHA2, contexts=CI_FAILED))
            self.precheck(code=0)
            texts = {}
            for name in self.state_files():
                with open(os.path.join(self.home, "state", "moody-blues", name), encoding="utf-8") as f:
                    texts[name] = re.sub(r"\d{4}-\d\d-\d\dT[0-9:+]+", "TIME", f.read().replace(self.home, "HOME"))
            return texts
        self.assertEqual(files_with(CONFIG), files_with(ON))


class Problems(StatusCase):
    def test_a_name_that_something_else_writes_is_left_alone_and_told(self):
        for other in (mark("crazy-diamond"), {**status_ctx("moody-blues"), "description": None}):
            with self.subTest(other=other):
                self.setUp()
                self.github(pr_node(1, contexts=[check_run("ci"), other]), pr_node(2, sha=SHA2, contexts=CI_FAILED))
                self.write()
                r = self.precheck(code=13)
                self.assertEqual(self.posts(), [(f"/repos/{REPO}/statuses/{SHA2}", "pending")])
                self.assertEqual(r.stdout.splitlines()[-1], STOP + TAKEN)
                self.assertEqual({k: self.state("stop")[k] for k in ("code", "kind", "message", "reported")},
                                 {"code": 13, "kind": "status", "message": TAKEN, "reported": False})

    def wakes(self):
        """The exit code of the Automation's precheck: 0 wakes the agent."""
        if os.path.exists(self.state_path("pending")):
            os.remove(self.state_path("pending"))
        return self.run_script("automation-precheck.sh").returncode

    def test_a_refused_write_is_told_once_and_verification_goes_on(self):
        self.github(pr_node(1), pr_node(2, sha=SHA2, contexts=CI_FAILED), refuse_statuses={REPO: FORBIDDEN})
        r = self.precheck(code=0)
        self.assertEqual([pr["key"] for pr in json.loads(r.stdout)["prs"]], [KEY])
        self.assertIn(REFUSED, r.stderr)
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual((self.state("stop")["message"], self.state("stop")["reported"]), (REFUSED, False))

        # Nothing is left to start, and the head and the PR that show the refusal are others.
        self.github(pr_node(3, sha=SHA3, contexts=CI_FAILED), refuse_statuses={REPO: FORBIDDEN})
        self.assertEqual(self.wakes(), 0)
        self.assertEqual(self.run_script("state.py", "ack-stop", self.state("stop")["since"], "7").returncode, 0)
        self.assertEqual([self.wakes(), self.wakes()], [1, 1])
        self.assertTrue(self.state("stop")["reported"])

        # PRs to start wake the agent, and the stop does not come back after them.
        self.github(pr_node(1), refuse_statuses={REPO: FORBIDDEN})
        self.assertEqual(self.wakes(), 0)
        self.assertTrue(self.state("stop")["reported"])

        self.github(pr_node(1, contexts=CI_FAILED))
        self.precheck(code=1)
        self.assertIsNone(self.state("stop"))

    def test_a_refusal_in_one_repository_does_not_stop_the_others(self):
        self.write_config(ON.replace(CONFIG, f"repositories:\n  - {REPO}\n  - {OTHER_REPO}\n"))
        self.github(pr_node(1, contexts=CI_FAILED), pr_node(2, sha=SHA2, repo=OTHER_REPO, contexts=CI_FAILED),
                    repos=[REPO, OTHER_REPO], refuse_statuses={REPO: FORBIDDEN})
        self.assertEqual(self.precheck(code=13).stdout.splitlines()[-1], STOP + REFUSED)
        self.assertEqual(self.statuses(), {2: CI_STOPS})

    def test_another_failure_is_only_a_warning_and_tried_again(self):
        node = pr_node(1, contexts=CI_FAILED)
        self.github(node, refuse_statuses={REPO: "gh: Bad Gateway (HTTP 502)"})
        for kind, kept in (("status", True), ("api", False)):
            with self.subTest(kind=kind):
                self.write_state("stop.json", json.dumps({"kind": kind, "reported": True}))
                self.assertIn("HTTP 502", self.precheck(code=1).stderr)
                self.assertEqual(self.state("stop") is not None, kept)
        self.github(node)
        self.precheck(code=1)
        self.assertEqual(self.statuses(), {1: CI_STOPS})
        self.assertIsNone(self.state("stop"))

    def test_a_run_that_does_not_judge_the_statuses_keeps_only_a_status_stop(self):
        self.github(pr_node(1))
        for kind, kept in (("status", True), ("api", False)):
            for args, pending in (((), True), (self.missing_skill, False)):
                with self.subTest(kind=kind, args=args):
                    self.write_state("stop.json", json.dumps({"kind": kind, "reported": True}))
                    if pending:
                        self.write_state("pending.json", json.dumps({"prs": []}))
                        self.assertIn("busy", self.run_script("precheck.py").stdout)
                    else:
                        self.precheck(*args, code=0)
                    self.assertEqual(self.state("stop") is not None, kept)


class NoWorkerCanStart(StatusCase):
    def setUp(self):
        super().setUp()
        self.github(pr_node(1), pr_node(2, sha=SHA2, contexts=CI_FAILED), pr_node(3, sha=SHA3))
        self.write(pr_number=3, target_sha=SHA3)

    def break_launch(self):
        with open(os.path.join(self.home, "bot.json"), "w", encoding="utf-8") as f:
            f.write("{")

    def test_a_missing_skill(self):
        for code in (0, 1):
            self.precheck(*self.missing_skill, code=code)
            self.assertEqual(self.statuses(), {1: CANNOT_START, 2: CI_STOPS, 3: PASSED})
            self.assertEqual(self.run_script("state.py", "ack-missing-skills", "7").returncode, 0)
        self.assertEqual(self.posts(), [])
        self.assertEqual(self.state_files(), ["missing_skills.json", "seen.json", "state.lock"])

    def test_a_worker_model_that_cannot_be_resolved(self):
        self.break_launch()
        self.precheck(code=10)
        self.assertEqual(self.statuses(), {1: CANNOT_START, 2: CI_STOPS, 3: PASSED})
        self.assertEqual(self.state("stop")["kind"], "config")
        self.assertEqual(self.state_files(), ["seen.json", "state.lock", "stop.json"])

    def test_what_fails_on_github_is_only_a_warning(self):
        self.break_launch()
        for more, warning in (({"fail": {"exit": 1, "stderr": "boom"}}, "gh exited 1: boom"),
                              ({"refuse_statuses": {REPO: FORBIDDEN}}, REFUSED)):
            with self.subTest(warning=warning):
                self.github(pr_node(1), **more)
                r = self.precheck(code=10)
                self.assertIn(f"warning: commit statuses: {warning}\n", r.stderr)
                self.assertEqual(self.state("stop")["kind"], "config")

    def test_before_the_first_run_and_without_the_setting_github_is_not_read(self):
        self.break_launch()
        os.remove(self.state_path("seen"))
        self.precheck(code=10)
        self.assertFalse(os.path.exists(self.log))
        self.seed_seen()
        self.write_config(CONFIG)
        self.precheck(code=10)
        self.assertFalse(os.path.exists(self.log))


class Time(unittest.TestCase):
    """pr_statuses.publish with a clock of the test, in which each write takes a while."""

    def publish(self, *, age, write_seconds, prs=4):
        """The timeouts of the writes, and what publish returned."""
        cfg = moody_blues.parse_config({"repositories": [REPO], "publish_commit_status": True}, "/bot")
        nodes = [model.parse_pr(pr_node(n, sha=f"{n}" * 7)) for n in range(1, prs + 1)]
        board = mock.Mock(prs={pr.key: pr for pr in nodes}, standings={pr.key: turns.CI_RUNS for pr in nodes}, records={})
        clock, timeouts = [100.0 + age], []

        def write(*_, timeout):
            timeouts.append(timeout)
            clock[0] += write_seconds
        with mock.patch.object(time, "monotonic", lambda: clock[0]), \
                mock.patch.object(commit_status, "write_commit_status", write), mock.patch("sys.stderr"):
            return timeouts, pr_statuses.publish(cfg, board, 100.0)

    def test_each_write_gets_the_rest_of_ten_seconds(self):
        self.assertEqual(self.publish(age=2, write_seconds=4), ([10, 6, 2], ([], False)))
        self.assertEqual(self.publish(age=2, write_seconds=1), ([10, 9, 8, 7], ([], True)))

    def test_no_write_starts_or_lasts_past_45_seconds(self):
        self.assertEqual(self.publish(age=42, write_seconds=2), ([3, 1], ([], False)))
        self.assertEqual(self.publish(age=46, write_seconds=2), ([], ([], False)))


if __name__ == "__main__":
    unittest.main()
