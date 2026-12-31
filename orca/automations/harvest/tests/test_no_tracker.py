"""Behavior of harvest with no tracker section in its config, against the fakes of test_harvest.py and a fake codex."""
import json
import os
import signal
import unittest

from test_harvest import (MERGED, REPO, T1, T2, BotHome, FixStatusHome, HookSteps, gh_url, harvest_write, issue, pr,
                          ticket, to_yaml, write_skills)

CLOSE_ISSUE = {"close-issue": {"when": "detect", "kinds": ["issue_left_open"], "skill": "example-close-issue"}}


class FakeCodexHome(HookSteps, BotHome):
    @property
    def codex(self):
        return os.path.join(self.bin, "codex")

    def setUp(self):
        super().setUp()
        with open(self.codex, "w", encoding="utf-8") as f:
            f.write('#!/bin/sh\necho "$*" >> "$0.log"\nexit 1\n')
        os.chmod(self.codex, 0o755)

    def env(self):
        return dict(super().env(), CODEX_BIN=self.codex)

    def drop_tracker(self):
        del self.config["tracker"]
        self.write_config()

    def assert_no_tracker_call(self):
        self.assertEqual(self.read("last-run")["tracker_calls"], 0)
        self.assertEqual(self.calls(self.tr_log), [])
        self.assertFalse(os.path.exists(self.codex + ".log"))


class NoTrackerTest(FakeCodexHome):
    def setUp(self):
        super().setUp()
        write_skills(self.home, "example-close-issue")
        self.config["hooks"] = CLOSE_ISSUE
        del self.config["status_map"]
        self.drop_tracker()

    def test_items_without_a_ticket_are_no_drift(self):
        self.gh["items"] = [issue(1)]
        r = self.precheck()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("baseline: recorded 0 drifts", r.stdout)
        self.assert_no_tracker_call()
        self.gh["items"] += [issue(2), pr(3), pr(4, state="MERGED", merged_at=MERGED)]
        self.assertEqual(self.events(), {})
        self.assertEqual(self.read("last-run")["items"], 4)
        self.assert_no_tracker_call()

    def test_a_landed_pr_whose_issue_is_still_open_runs_the_detect_hook_once(self):
        self.config["repositories"][REPO]["issues"] = ""
        self.write_config()
        self.gh.update(items=[issue(9), pr(10, body="Closes #9")], hidden=[f"{REPO}#9"])
        self.baseline()
        self.gh["items"][1] = pr(10, state="MERGED", merged_at=MERGED, body="Closes #9")
        [ev] = self.events().values()
        self.assertEqual((ev["kind"], ev["hook"]["name"], ev["subject"]),
                         ("hook_due", "close-issue", gh_url(9, "issues")))
        self.assertEqual([i["key"] for i in ev["drift"]["items"]], [f"{REPO}#9", f"{REPO}#10"])
        self.assertEqual(self.events(), {})
        self.assertEqual(self.events(), {})

        harvest_write(os.path.join(self.state, "pending.json"), {"generated_at": "x", "events": [ev]})
        self.claim()
        self.run_hook(ev["run"], ok=True, summary="closed the issue")
        self.release()
        self.gh["items"][0] = issue(9, state="CLOSED", reason="COMPLETED")
        self.assertEqual(self.events(), {})
        self.assertEqual(self.events(), {})
        self.assert_no_tracker_call()

    def test_the_notion_adapter_refuses_before_it_starts_codex(self):
        r = self.script("notion_adapter.py", "accounts", stdin="{}")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(json.loads(r.stdout), {"error": {"kind": "config",
                                                          "message": "the config has no tracker section"}})
        self.assertFalse(os.path.exists(self.codex + ".log"))


class TrackerSectionTest(FakeCodexHome):
    def assert_stops_with(self, *missing):
        r = self.precheck()
        self.assertEqual(r.returncode, 10, r.stdout + r.stderr)
        for key in missing:
            self.assertIn(f"{key}: missing", r.stdout)

    def test_an_empty_tracker_section_stops_with_10(self):
        del self.config["tracker"]
        self.write_config(to_yaml(self.config) + "\ntracker:\n")
        self.assert_stops_with("tracker.scope.view_url", "tracker.codex.link_name", "tracker.title_property",
                               "tracker.status_property")

    def test_a_tracker_without_a_view_url_stops_with_10(self):
        del self.config["tracker"]["scope"]["view_url"]
        self.write_config()
        self.assert_stops_with("tracker.scope.view_url")

    def test_the_notion_adapter_starts_codex_for_a_config_with_a_tracker(self):
        self.script("notion_adapter.py", "accounts", stdin="{}")
        self.assertTrue(os.path.exists(self.codex + ".log"))


class StateFromTrackerTest(FakeCodexHome):
    def test_old_links_and_cached_items_do_not_hold_back_the_detect_hook(self):
        write_skills(self.home, "example-close-issue")
        self.config["hooks"] = CLOSE_ISSUE
        self.write_config()
        self.gh.update(items=[issue(9, state="CLOSED", reason="COMPLETED")], hidden=[f"{REPO}#9"])
        self.tracker["tickets"] = [ticket(T1, "Done", urls=[gh_url(9, "issues")])]
        self.baseline()
        self.assertEqual(self.read("observed")["items"][f"{REPO}#9"]["state"], "CLOSED")
        self.assertEqual(self.ledger("ai-link", f"{REPO}#9", T2, "same work").returncode, 0)
        self.drop_tracker()
        self.gh["items"] = [issue(9), pr(10, state="MERGED", merged_at=MERGED, body="Closes #9")]
        [ev] = self.events().values()
        self.assertEqual((ev["kind"], ev["subject"]), ("hook_due", gh_url(9, "issues")))
        self.assertEqual(self.events(), {})
        self.assert_no_tracker_call()


class StatusWritesLeftTest(FakeCodexHome, FixStatusHome):
    def test_an_unsettled_write_and_an_answered_hook_about_one_do_not_call_the_tracker(self):
        write_skills(self.home, "example-tell-fix", "example-announce")
        self.config["hooks"] = {
            "tell-fix": {"when": "after_write", "skill": "example-tell-fix", "then": "announce"},
            "announce": {"when": "after_hook", "option": "Post the announcement", "skill": "example-announce"}}
        self.write_config()
        self.gh["items"].append(pr(3, draft=True))
        self.tracker["tickets"].append(ticket(T2, "In progress", urls=[gh_url(3)]))
        self.assertEqual(self.events(), {})
        self.gh["items"][0] = pr(2, state="MERGED", merged_at=MERGED)
        self.assertEqual(self.precheck().returncode, 0)
        [due] = self.claim().values()
        self.run_hook(due["run"], ok=True, draft="T1 is Done now")
        self.release()
        self.landed("Done")
        then = self.answer(due["run"], "announce")
        self.gh["items"][1] = pr(3, state="MERGED", merged_at=MERGED)
        self.tracker["kill_after_write"] = True
        self.assertEqual(self.precheck().returncode, -signal.SIGKILL)
        self.assertEqual([w["ticket"] for w in self.read("observed")["pending"].values()], [T2])

        self.drop_tracker()
        os.remove(self.tr_log)
        self.assertEqual(list(self.events()), [f"hook_outdated:{then}"])
        self.assert_no_tracker_call()
        self.assertEqual(self.events(), {})
        self.assert_no_tracker_call()


if __name__ == "__main__":
    unittest.main()
