"""Behavior of harvest with GitHub issues as the tickets (tracker.adapter github-issues): the real github_adapter.py against
tests/fake_gh.py."""
import datetime
import json
import os
import unittest

from test_harvest import MERGED, REPO, BotHome, HookSteps, base_config, gh_url, issue, pr, stamp, to_yaml
from test_jobs import Factory, settle

ME, SOMEONE = "alice", "mallory-b"  # the fake gh is logged in as ME
NINE = f"{REPO}#9"
LANDED_OPEN = f"status_mismatch:{NINE}:landed:open"


def landed(number, body="", **more):
    return pr(number, state="MERGED", merged_at=MERGED, body=body, **more)


def timeline(*steps):
    """The events of these (kind, login) steps, all made now."""
    return [dict({"__typename": kind, "createdAt": stamp(), "actor": {"login": who}},
                 **({"stateReason": "COMPLETED"} if kind == "ClosedEvent" else {})) for kind, who in steps]


def hours_ago(hours):
    at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours)
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


def in_a_minute():
    """A time after every answer of the owner so far."""
    return hours_ago(-1 / 60)


class IssuesHome(HookSteps, BotHome):
    """A bot whose tickets are the issues of REPO, which closes one without asking when a landed PR says so."""

    def setUp(self):
        super().setUp()
        self.config["repositories"][REPO].update(issues="is:issue", prs="is:pr")
        self.config["tracker"] = {"adapter": "github-issues"}
        self.config["fix_status"] = {"github_moved": "auto"}
        del self.config["status_map"], self.config["untracked_statuses"]
        self.write_config()

    def begin(self, *items):
        self.gh["items"] = list(items)
        self.baseline()

    def mutations(self):
        return [(c["mutation"], c["input"]) for c in self.calls(self.gh_log) if "mutation" in c]

    def adapter(self, op, payload):
        r = self.script("github_adapter.py", op, stdin=json.dumps(payload))
        return r.returncode, json.loads(r.stdout)

    def assert_closes(self, *numbers):
        self.assertEqual(self.mutations(), [("closeIssue", {"issueId": f"{REPO}#{n}", "stateReason": "COMPLETED"})
                                            for n in numbers])


class CloseTest(IssuesHome):
    def test_an_issue_that_a_landed_pr_closes_is_closed_without_asking(self):
        self.begin(issue(9), pr(10, body="Closes #9"))
        self.assertEqual(self.events(), {})
        self.gh["items"][1] = landed(10, "Closes #9")
        self.assertEqual(self.events(), {})
        self.gh["items"][0] = issue(9, state="CLOSED", reason="COMPLETED")
        self.assertEqual(self.events(), {})
        self.assert_closes(9)

    def test_each_issue_that_one_pr_closes_is_closed(self):
        self.begin(issue(8), issue(9), pr(10, body="Closes #8, closes #9"))
        self.gh["items"][2] = landed(10, "Closes #8, closes #9")
        self.assertEqual(self.events(), {})
        self.assert_closes(8, 9)

    def test_an_issue_that_a_bot_opened_is_closed_as_a_persons_is(self):
        by_bot = dict(issue(9), author={"login": "github-actions"})
        self.begin(by_bot, pr(10, closes=[9]))
        self.gh["items"][1] = landed(10, closes=[9])
        self.assertEqual(self.events(), {})
        self.assert_closes(9)

    def test_by_default_the_owner_is_asked_first(self):
        del self.config["fix_status"]
        self.write_config()
        self.begin(issue(9), pr(10, body="Closes #9"))
        self.gh["items"][1] = landed(10, "Closes #9")
        [(key, ev)] = self.events().items()
        self.assertEqual((key, ev["action"], ev["cause"], ev["set_to"], ev["written"]),
                         (LANDED_OPEN, "ask", "github_moved", "completed", True))
        self.assertEqual((ev["ticket"]["url"], [i["key"] for i in ev["items"]]), (gh_url(9, "issues"), [f"{REPO}#10"]))
        self.assertEqual(self.mutations(), [])
        self.assertEqual(self.ledger("fix", key).returncode, 0)
        self.assertEqual(self.events(), {})
        self.assert_closes(9)

    def test_an_issue_that_a_merge_closes_while_the_run_reads_is_not_asked_about(self):
        del self.config["fix_status"]
        self.write_config()
        self.begin(issue(9), pr(10, body="Closes #9"))
        self.gh["then_items"] = [issue(9, state="CLOSED", reason="COMPLETED"), landed(10, "Closes #9")]
        self.assertEqual(self.events(), {})
        self.gh["items"] = self.gh.pop("then_items")
        self.assertEqual(self.events(), {})
        self.assertEqual(self.mutations(), [])

    def test_an_issue_that_a_merge_leaves_open_while_the_run_reads_is_asked_about(self):
        del self.config["fix_status"]
        self.write_config()
        self.begin(issue(9), pr(10, body="Closes #9"))
        self.gh["then_items"] = [issue(9), landed(10, "Closes #9")]
        self.assertEqual([(k, ev["action"]) for k, ev in self.events().items()], [(LANDED_OPEN, "ask")])

    def test_an_issue_waits_while_another_pr_that_closes_it_is_open(self):
        self.begin(issue(9), pr(10, body="Closes #9"), pr(11, body="Closes #9"))
        self.gh["items"][1] = landed(10, "Closes #9")
        self.assertEqual(self.events(), {})
        self.assertEqual(self.mutations(), [])

    def test_an_issue_closed_while_its_pr_is_open_is_told_and_not_reopened(self):
        self.begin(issue(9), pr(10, body="Closes #9"))
        self.gh["items"][0] = issue(9, state="CLOSED", reason="NOT_PLANNED")
        self.assertEqual(list(self.events()), [f"status_mismatch:{NINE}:open_pr:not_planned"])
        self.assertEqual(self.mutations(), [])

    def test_a_close_that_github_refuses_is_told_once(self):
        self.begin(issue(9), pr(10, body="Closes #9"))
        self.gh["items"][1] = landed(10, "Closes #9")
        self.gh["fail_mutation"] = "no permission"
        [ev] = self.events().values()
        self.assertIn("no permission", ev["not_fixed"])
        self.assertEqual(self.events(), {})
        self.assert_closes(9)


class PersonTest(IssuesHome):
    """A person closes or reopens the issue themselves."""

    def reopened_by(self, who):
        self.begin(issue(9, state="CLOSED", reason="COMPLETED"), landed(10, "Closes #9"))
        self.gh["items"][0] = dict(issue(9), updatedAt=stamp(), events=timeline(("ReopenedEvent", who)))
        [ev] = self.events().values()
        self.assertEqual((ev["key"], ev["action"]), (LANDED_OPEN, "ask"))
        self.assertEqual(self.mutations(), [])
        return ev["cause"]

    def test_an_issue_that_the_owner_reopened_stays_open_until_they_answer(self):
        self.assertEqual(self.reopened_by(ME), "owner_changed")

    def test_an_issue_that_someone_else_reopened_stays_open_until_the_owner_answers(self):
        self.assertEqual(self.reopened_by(SOMEONE), "other_changed")

    def test_an_issue_closed_and_reopened_since_the_last_run_is_asked_about(self):
        self.begin(issue(9), pr(10, body="Closes #9"))
        self.gh["items"] = [dict(issue(9), events=timeline(("ClosedEvent", SOMEONE), ("ReopenedEvent", SOMEONE))),
                            landed(10, "Closes #9")]
        [ev] = self.events().values()
        self.assertEqual((ev["action"], ev["cause"]), ("ask", "unknown"))
        self.assertIn(SOMEONE, ev["cause_detail"])
        self.assertEqual(self.mutations(), [])

    def assert_a_pr_closed_without_merging_asks_again(self):
        """A second PR that closes #9 opens, which ends the drift, and is closed without merging, which brings it back."""
        self.gh["items"][0]["events"][0]["createdAt"] = hours_ago(2)
        self.gh["items"].append(pr(11, body="Closes #9"))
        self.assertEqual(self.events(), {})
        self.gh["items"][2] = pr(11, state="CLOSED", body="Closes #9")
        events = self.events()
        self.assertEqual(self.mutations(), [])
        [(key, ev)] = events.items()
        self.assertEqual((key, ev["action"], ev["cause"]), (LANDED_OPEN, "ask", "unknown"))
        self.assertIn(SOMEONE, ev["cause_detail"])
        self.assertEqual(self.events(), {})
        self.assertEqual(self.mutations(), [])

    def test_a_reopened_issue_is_asked_about_again_after_a_pr_is_closed_without_merging(self):
        self.reopened_by(SOMEONE)
        self.assert_a_pr_closed_without_merging_asks_again()
        self.assertEqual(self.ledger("fix", LANDED_OPEN).returncode, 0)
        self.assertEqual(self.events(), {})
        self.assert_closes(9)

    def test_a_reopened_issue_that_the_owner_kept_open_is_asked_about_again_too(self):
        self.reopened_by(SOMEONE)
        self.assertEqual(self.ledger("keep", LANDED_OPEN).returncode, 0)
        self.assert_a_pr_closed_without_merging_asks_again()

    def test_a_reopened_issue_is_closed_without_asking_when_a_later_pr_lands(self):
        self.reopened_by(SOMEONE)
        self.gh["items"][0]["events"][0]["createdAt"] = hours_ago(2)
        self.gh["items"] += [pr(11, body="Closes #9"), pr(12, body="Closes #9")]
        self.assertEqual(self.events(), {})
        self.gh["items"][2] = pr(11, state="MERGED", merged_at=hours_ago(1), body="Closes #9")
        self.assertEqual(self.events(), {})
        self.assertEqual(self.mutations(), [])
        self.gh["items"][3] = pr(12, state="CLOSED", body="Closes #9")
        self.assertEqual(self.events(), {})
        self.assert_closes(9)

    def merge_a_stacked_pr_after_a_reopen(self):
        """#9 is reopened, and then a PR that closes it merges into the branch of an open PR for #8."""
        self.reopened_by(SOMEONE)
        self.gh["items"][0]["events"][0]["createdAt"] = hours_ago(2)
        self.gh["items"] += [issue(8), pr(11, body="Closes #8"), pr(12, base="feature/11", body="Closes #9")]
        self.assertEqual(self.events(), {})
        self.gh["items"][4] = pr(12, state="MERGED", base="feature/11", merged_at=hours_ago(1), body="Closes #9")
        self.assertEqual(self.events(), {})
        self.assertEqual(self.mutations(), [])

    def test_a_reopened_issue_is_asked_about_again_when_a_stacked_pr_never_lands(self):
        self.merge_a_stacked_pr_after_a_reopen()
        self.gh["items"][3] = pr(11, state="CLOSED", body="Closes #8")
        events = self.events()
        self.assertEqual(self.mutations(), [])
        self.assertEqual(sorted(ev["kind"] for ev in events.values()), ["all_prs_closed", "status_mismatch"])
        ev = events[LANDED_OPEN]
        self.assertEqual((ev["action"], ev["cause"]), ("ask", "unknown"))
        self.assertIn(SOMEONE, ev["cause_detail"])

    def test_a_reopened_issue_is_closed_without_asking_when_a_stacked_pr_lands(self):
        self.merge_a_stacked_pr_after_a_reopen()
        self.gh["items"][3] = pr(11, state="MERGED", merged_at=stamp(), body="Closes #8")
        self.assertEqual(self.events(), {})
        self.assert_closes(8, 9)


class LeftOpenTest(IssuesHome):
    """Nobody touches #9, which is open although #10, that closes it, landed before harvest first saw the two."""

    def first_seen(self):
        self.begin()
        self.gh["items"] = [issue(9), landed(10, "Closes #9")]
        self.assert_asks()

    def assert_asks(self):
        """One run asks the owner about #9, the next one is silent, and neither closes it."""
        events = self.events()
        self.assertEqual(self.mutations(), [])
        [(key, ev)] = events.items()
        self.assertEqual((key, ev["action"], ev["cause"]), (LANDED_OPEN, "ask", "unknown"))
        self.assertEqual(self.events(), {})
        self.assertEqual(self.mutations(), [])
        return ev["cause_detail"]

    def keep(self):
        self.assertEqual(self.ledger("keep", LANDED_OPEN).returncode, 0)

    def put(self, *prs):
        """These PRs as they are now, each of which closes #9, in a run that finds nothing to tell."""
        self.change(*prs)
        self.assertEqual(self.events(), {})

    def change(self, *prs):
        new = {p["number"] for p in prs}
        self.gh["items"] = [i for i in self.gh["items"] if i["number"] not in new] + list(prs)

    def assert_a_pr_closed_without_merging_asks(self):
        self.put(pr(11, body="Closes #9"))
        self.change(pr(11, state="CLOSED", body="Closes #9"))
        self.assertIn("no PR that closes the issue has merged since", self.assert_asks())

    def test_an_issue_that_the_owner_kept_open_is_asked_about_after_a_pr_is_closed_without_merging(self):
        self.first_seen()
        self.keep()
        self.assert_a_pr_closed_without_merging_asks()
        self.assertEqual(self.ledger("fix", LANDED_OPEN).returncode, 0)
        self.assertEqual(self.events(), {})
        self.assert_closes(9)

    def test_it_is_asked_about_each_time_a_pr_is_closed_without_merging(self):
        self.first_seen()
        self.keep()
        self.assert_a_pr_closed_without_merging_asks()
        self.keep()
        self.assert_a_pr_closed_without_merging_asks()

    def test_an_issue_that_the_owner_has_not_answered_about_is_asked_about_again(self):
        self.first_seen()
        self.assert_a_pr_closed_without_merging_asks()

    def test_an_issue_left_open_since_before_the_baseline_is_asked_about(self):
        self.begin(issue(9), landed(10, "Closes #9"))
        self.assert_a_pr_closed_without_merging_asks()

    def test_an_issue_left_open_while_another_pr_was_open_at_the_baseline_is_asked_about(self):
        self.begin(issue(9), landed(10, "Closes #9"), pr(11, body="Closes #9"))
        self.assert_a_pr_closed_without_merging_asks()

    def test_a_run_that_dies_after_it_asked_keeps_what_it_asked_about(self):
        del self.config["fix_status"]
        self.write_config()
        self.begin(issue(9), pr(10, body="Closes #9"))
        self.gh["items"][1] = landed(10, "Closes #9")
        self.precheck_dying_after("seen.json:2")  # it asked, and observed.json does not say so
        self.assertEqual(list(self.claim()), [LANDED_OPEN])
        self.release()
        self.assertEqual(self.events(), {})
        self.config["fix_status"] = {"github_moved": "auto"}
        self.write_config()
        self.assert_a_pr_closed_without_merging_asks()

    def test_a_merge_that_the_owner_kept_it_open_after_is_no_new_one(self):
        self.first_seen()
        self.change(pr(12, state="MERGED", merged_at=hours_ago(1), body="Closes #9"))
        self.keep()
        self.assert_a_pr_closed_without_merging_asks()

    def test_an_issue_kept_open_is_closed_without_asking_when_a_later_pr_lands(self):
        self.first_seen()
        self.keep()
        self.put(pr(11, body="Closes #9"))
        self.put(pr(11, state="MERGED", merged_at=in_a_minute(), body="Closes #9"))
        self.assert_closes(9)

    def test_an_issue_kept_open_is_closed_without_asking_when_the_last_open_pr_is_closed_after_a_later_one_landed(self):
        self.first_seen()
        self.keep()
        self.put(pr(11, body="Closes #9"), pr(12, body="Closes #9"))
        self.put(pr(11, state="MERGED", merged_at=in_a_minute(), body="Closes #9"))
        self.assertEqual(self.mutations(), [])
        self.put(pr(12, state="CLOSED", body="Closes #9"))
        self.assert_closes(9)

    def test_an_issue_not_answered_about_is_closed_without_asking_when_a_later_pr_lands(self):
        self.first_seen()
        self.put(pr(11, body="Closes #9"))
        self.put(pr(11, state="MERGED", merged_at=hours_ago(1), body="Closes #9"))
        self.assert_closes(9)

    def test_an_issue_kept_open_is_asked_about_when_a_stacked_pr_never_lands(self):
        self.first_seen()
        self.keep()
        self.gh["items"].append(issue(8))
        self.put(pr(11, body="Closes #8"), pr(12, base="feature/11", body="Closes #9"))
        self.put(pr(12, state="MERGED", base="feature/11", merged_at=in_a_minute(), body="Closes #9"))
        self.change(pr(11, state="CLOSED", body="Closes #8"))
        events = self.events()
        self.assertEqual(self.mutations(), [])
        self.assertEqual((events[LANDED_OPEN]["action"], events[LANDED_OPEN]["cause"]), ("ask", "unknown"))

    def test_an_issue_first_seen_before_its_stacked_pr_lands_is_closed_without_asking(self):
        stacked = pr(12, state="MERGED", base="feature/11", merged_at=hours_ago(1), body="Closes #9")
        self.begin(issue(8), issue(9), pr(11, body="Closes #8"), stacked)
        self.change(pr(11, state="MERGED", merged_at=stamp(), body="Closes #8"))
        self.assertEqual(self.events(), {})
        self.assert_closes(8, 9)


class AiTest(IssuesHome):
    """A PR that says no issue number."""

    def looked_for(self, number, body=""):
        """The agent looks for the issue of this new PR, and links it to #9."""
        self.gh["items"].append(pr(number, body=body))
        self.assertEqual(self.precheck().returncode, 0)
        [ev] = self.claim().values()
        self.assertEqual((ev["key"], ev["action"], ev["ai_try"]), (f"ticket_missing:{REPO}#{number}", "ai_only", True))
        self.release()

    def test_the_ai_looks_once_for_the_issue_of_a_pr_and_the_owner_is_not_told(self):
        self.begin(issue(9))
        self.looked_for(10, "Follow-up of #9")
        self.assertEqual(self.events(), {})
        self.gh["items"][1] = landed(10, "Follow-up of #9")
        self.assertEqual(self.events(), {})

    def test_the_owner_hears_of_a_pr_with_no_issue_once_they_ask_for_it(self):
        self.begin(issue(9))
        self.looked_for(10)
        self.config["actions"] = {"ticket_missing": "notify"}
        self.write_config()
        [ev] = self.events().values()
        self.assertEqual((ev["key"], ev["action"]), (f"ticket_missing:{REPO}#10", "notify"))

    def test_an_issue_that_only_the_ai_tied_to_a_landed_pr_is_asked_about(self):
        self.begin(issue(9))
        self.looked_for(10)
        self.assertEqual(self.ledger("ai-link", f"{REPO}#10", NINE, "same work").returncode, 0)
        self.assertEqual(list(self.events()), [f"link_ai_unconfirmed:{REPO}#10:{NINE}"])
        self.gh["items"][1] = landed(10)
        [ev] = self.events().values()
        self.assertEqual((ev["key"], ev["action"], ev["by_ai"], ev["written"]), (LANDED_OPEN, "ask", True, False))
        self.assertEqual(self.events(), {})
        self.assertEqual(self.mutations(), [])
        self.assertEqual(self.ledger("fix", LANDED_OPEN).returncode, 0)
        self.assertEqual(self.events(), {})
        self.assert_closes(9)

    def test_what_the_pr_says_later_beats_the_ais_link(self):
        self.begin(issue(8), issue(9))
        self.looked_for(10)
        self.assertEqual(self.ledger("ai-link", f"{REPO}#10", f"{REPO}#8", "same work").returncode, 0)
        self.events()
        self.gh["items"][2] = pr(10, body="Closes #9")
        self.assertEqual(self.events(), {})
        self.gh["items"][2] = landed(10, "Closes #9")
        self.assertEqual(self.events(), {})
        self.assert_closes(9)


class OwnerLinkTest(IssuesHome):
    def test_an_owners_link_is_written_on_the_issue_as_a_comment_and_closes_nothing_by_itself(self):
        self.config["tracker"]["append_links"] = "true"
        self.write_config()
        self.begin(issue(9), pr(10))
        self.assertEqual(self.ledger("link", gh_url(10), gh_url(9, "issues")).returncode, 0)
        self.assertEqual(self.events(), {})
        comment = f"## GitHub\n{gh_url(10)}"
        self.assertEqual(self.mutations(), [("addComment", {"subjectId": NINE, "body": comment})])
        self.gh["items"] = [dict(issue(9), comments=[{"viewerDidAuthor": True, "body": comment}]), landed(10)]
        [ev] = self.events().values()
        self.assertEqual((ev["key"], ev["action"], ev["by_ai"]), (LANDED_OPEN, "ask", False))

    def test_a_link_that_the_issue_does_not_show_is_told(self):
        self.begin(issue(9), pr(10))
        self.ledger("link", f"{REPO}#10", NINE)
        self.assertEqual(list(self.events()), [f"pr_link_missing:{NINE}:{REPO}#10"])


class JobsTest(Factory, IssuesHome):
    def test_the_job_of_an_issue_names_it_as_an_issue_and_stays_past_the_window_of_its_pr(self):
        del self.config["fix_status"]
        self.write_config()
        self.begin(issue(9))
        self.gh["items"] = [issue(9, closers=[(10, "MERGED")]), landed(10, "Closes #9")]
        [job] = self.scan().values()
        self.assertEqual((job["id"], job["subject"], job["state"]),
                         (settle("issue-9"), {"repository": REPO, "issue": 9}, "ready"))
        self.gh["hidden"] = [f"{REPO}#10"]
        self.assertEqual(self.states(), {settle("issue-9"): "ready"})
        self.take(settle("issue-9"))
        self.assertEqual(list(self.claim()), [LANDED_OPEN])
        self.release()
        self.assertEqual(self.states(), {settle("issue-9"): "asking"})
        self.gh["items"][0] = issue(9, state="CLOSED", reason="COMPLETED")
        self.assert_gone(settle("issue-9"))

    def test_an_issue_that_a_merge_closes_while_the_scan_reads_makes_no_job(self):
        del self.config["fix_status"]
        self.write_config()
        self.begin(issue(9), pr(10, body="Closes #9"))
        self.gh["then_items"] = [issue(9, state="CLOSED", reason="COMPLETED"), landed(10, "Closes #9")]
        self.assertEqual(self.scan(), {})

    def test_a_scan_closes_an_issue_and_look_does_not(self):
        self.begin(issue(9), pr(10, body="Closes #9"))
        self.gh["items"][1] = landed(10, "Closes #9")
        self.assertEqual(self.states("--look"), {})
        self.assertEqual(self.mutations(), [])
        self.assertEqual(self.states(), {})
        self.assert_closes(9)


class OtherConfigTest(IssuesHome):
    """A dry run of a config of GitHub issues, before config/automations/harvest.yaml is switched to it."""

    def setUp(self):
        super().setUp()
        self.other = os.path.join(self.home, "config", "automations", "issues.yaml")
        with open(self.other, "w", encoding="utf-8") as f:
            f.write(to_yaml(self.config) + "\n")
        self.gh["items"] = [issue(9), landed(10, "Closes #9")]

    def assert_finds_the_issue_left_open(self):
        r = self.precheck("--dry-run", "--config", self.other)
        self.assertEqual([line for line in r.stdout.splitlines() if not line.startswith("stats ")],
                         [f"drift new  {LANDED_OPEN}"], r.stdout + r.stderr)

    def test_it_reads_the_issues_while_the_bots_tickets_are_in_notion(self):
        self.config = base_config("notion-codex")
        self.write_config()
        self.assert_finds_the_issue_left_open()

    def test_it_reads_the_issues_while_the_bot_reads_those_of_another_repository(self):
        self.config["repositories"] = {"example-org/other": {"issues": "is:issue", "prs": "is:pr"}}
        self.gh["repos"].append("example-org/other")
        self.write_config()
        self.assert_finds_the_issue_left_open()

    def test_it_reads_the_issues_while_the_bot_has_no_config(self):
        os.remove(os.path.join(self.home, "config", "automations", "harvest.yaml"))
        self.assert_finds_the_issue_left_open()


class AdapterTest(IssuesHome):
    def test_an_id_of_another_repository_or_of_a_pr_is_no_ticket(self):
        self.gh["items"] = [issue(9), pr(10)]
        code, out = self.adapter("get", {"ids": [NINE.upper(), f"{REPO}#10", "example-org/other#1"]})
        self.assertEqual((code, [(t["id"], t.get("missing", False)) for t in out["tickets"]]),
                         (0, [(NINE, False), (f"{REPO}#10", True), ("example-org/other#1", True)]))

    def test_no_word_of_a_search_is_a_qualifier(self):
        self.gh["items"] = [issue(9)]
        code, out = self.adapter("search", {"query": 'fix repo:example-org/other "x"', "limit": 3})
        self.assertEqual((code, [t["id"] for t in out["tickets"]]), (0, [NINE]))
        self.assertEqual(self.calls(self.gh_log)[-1]["searches"],
                         [f"repo:{REPO} is:issue fix repo example-org/other  x "])

    def test_a_write_to_anything_but_an_issue_of_the_config_is_refused(self):
        self.gh["items"] = [issue(9), pr(10)]
        for tid, status in ((f"{REPO}#10", "completed"), ("example-org/other#1", "completed"), (NINE, "duplicate")):
            code, out = self.adapter("set_status", {"id": tid, "status": status, "from": "open", "since": stamp()})
            self.assertEqual((code, out["error"]["kind"]), (1, "refused"))
        self.assertEqual(self.adapter("append", {"id": NINE, "urls": ["text"]})[1]["error"]["kind"], "refused")
        self.assertEqual(self.mutations(), [])

    def test_more_issues_than_a_search_returns_stop_the_run(self):
        self.gh.update(items=[issue(9)], issue_count=1001)
        r = self.precheck()
        self.assertEqual(r.returncode, 10, r.stdout + r.stderr)
        self.assertIn("name fewer issues", r.stdout)

    def test_a_gh_that_is_not_logged_in_stops_the_run_as_such(self):
        self.gh["fail"] = {"exit": 4}
        self.assertEqual(self.precheck().returncode, 11)


class ConfigTest(BotHome):
    def assert_stops_with(self, *parts):
        r = self.precheck()
        self.assertEqual(r.returncode, 10, r.stdout + r.stderr)
        for part in parts:
            self.assertIn(part, r.stdout)

    def test_a_config_that_does_not_say_where_the_tickets_are_stops_with_10(self):
        del self.config["tracker"]
        self.write_config()
        self.assert_stops_with("tracker.adapter: missing", "notion-codex, github-issues")

    def test_an_empty_tracker_section_is_a_notion_one_with_nothing_in_it(self):
        del self.config["tracker"]
        self.write_config(to_yaml(self.config) + "\ntracker:\n")
        self.assert_stops_with("tracker.scope.view_url: missing", "tracker.codex.link_name: missing",
                               "tracker.title_property: missing", "tracker.status_property: missing")

    def test_issues_as_tickets_need_a_repository_whose_issues_are_read(self):
        self.config["tracker"] = {"adapter": "github-issues"}
        self.config["repositories"][REPO]["issues"] = ""
        self.write_config()
        self.assert_stops_with("is:issue")

    def test_only_a_missing_ticket_takes_ai_only(self):
        self.config["actions"] = {"ticket_missing": "ai_only", "status_mismatch": "ai_only"}
        self.write_config()
        r = self.precheck()
        self.assertIn("actions.status_mismatch: ai_only is not one of notify, ignore", r.stdout)
        self.assertNotIn("actions.ticket_missing", r.stdout)

    def test_each_bundled_adapter_refuses_the_config_of_the_other(self):
        r = self.script("github_adapter.py", "accounts", stdin="{}")
        self.assertEqual((r.returncode, json.loads(r.stdout)["error"]["kind"]), (1, "config"))
        self.config["tracker"] = {"adapter": "github-issues"}
        del self.config["status_map"], self.config["untracked_statuses"]
        self.write_config()
        r = self.script("notion_adapter.py", "accounts", stdin="{}")
        self.assertEqual((r.returncode, json.loads(r.stdout)["error"]["kind"]), (1, "config"))


if __name__ == "__main__":
    unittest.main()
