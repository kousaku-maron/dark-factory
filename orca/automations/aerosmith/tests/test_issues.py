"""Which issues issues.py takes, and what it prints of them. The real script runs against a fake gh that executes the
GraphQL queries it gets (tests/fake_gh_graphql.py).

Text that must not be printed is STRANGE, and run_issues checks that no run prints it.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
sys.path.insert(0, SCRIPTS)
import issue_trust  # noqa: E402

REPO = "example-org/example-app"
FORK = "stranger/example-app"
STRANGE = "words-of-a-stranger"
AUTHORS = ("@me", "teammate", "github-actions[bot]")

ASSIGNED = "担当者が付いている"
EDITED = "一覧にない人が本文か題名を変えた"
UNREAD = "本文か題名を変えた人を全部は読めない"
TAKEN, UNLISTED = "拾う", "拾わない（作者が一覧にない）"


def user(login):
    return {"__typename": "User", "login": login}


OWNER, TEAMMATE, STRANGER = user("owner"), user("teammate"), user("stranger")
CI = {"__typename": "Bot", "login": "github-actions"}


def waits(*reasons):
    return f"待つ（{'、'.join(reasons)}）"


def pull_open(*numbers, repo=REPO):
    return "開いた PR がある: " + " ".join(f"https://github.com/{repo}/pull/{n}" for n in numbers)


def edits(*editors):
    """The fields of a text that these people changed, the newest change first."""
    return {"lastEditedAt": "2026-12-02T00:00:00Z", "userContentEdits": [{"editor": e} for e in editors]}


def issue(number, author=OWNER, **fields):
    return {"number": number, "state": "OPEN", "title": f"Title {number}", "body": f"Body {number}", "author": author,
            "repository": {"nameWithOwner": REPO}, "lastEditedAt": None, "userContentEdits": [], "assignedActors": [],
            "closedByPullRequestsReferences": [], "timelineItems": [], "comments": [], **fields}


def renames(*actors):
    return [{"__typename": "RenamedTitleEvent", "actor": a} for a in actors]


def pull(number, author, repo=REPO, head=REPO, **fields):
    return {"__typename": "PullRequest", "url": f"https://github.com/{repo}/pull/{number}", "state": "OPEN",
            "body": STRANGE, "author": author, "repository": {"nameWithOwner": repo},
            "headRepository": head and {"nameWithOwner": head}, **fields}


def mentions(*sources):
    return [{"__typename": "CrossReferencedEvent", "source": s} for s in sources]


def comment(author, body, **fields):
    return {"author": author, "body": body, "createdAt": "2026-12-01T00:00:00Z", "lastEditedAt": None,
            "userContentEdits": [], **fields}


class Issues(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="aerosmith-issues.")
        self.addCleanup(shutil.rmtree, self.home)
        self.fixture, self.log = os.path.join(self.home, "gh.json"), os.path.join(self.home, "calls.jsonl")
        os.makedirs(os.path.join(self.home, "bin"))
        gh = os.path.join(self.home, "bin", "gh")
        with open(gh, "w") as f:
            f.write(f'#!/bin/sh\nexec "{sys.executable}" "{os.path.join(HERE, "fake_gh_graphql.py")}" "$@"\n')
        os.chmod(gh, 0o755)

    def github(self, *issues, **fixture):
        with open(self.fixture, "w", encoding="utf-8") as f:
            json.dump({"me": "owner", "repository": {"nameWithOwner": REPO, "issues": list(issues)}, **fixture}, f)

    def run_issues(self, *args, authors=AUTHORS, repo=REPO):
        with open(self.log, "w"):
            pass
        cmd = [sys.executable, os.path.join(SCRIPTS, "issues.py"), *args, "--repository", repo]
        env = dict(os.environ, HOME=self.home, FAKE_GH_FIXTURE=self.fixture, FAKE_GH_LOG=self.log,
                   PATH=os.path.join(self.home, "bin") + os.pathsep + os.environ["PATH"])
        p = subprocess.run(cmd + [a for name in authors for a in ("--author", name)], capture_output=True, text=True,
                           env=env, timeout=120)
        self.assertNotIn(STRANGE, p.stdout + p.stderr)
        self.assertNotIn("Traceback", p.stderr)
        return p

    def answers(self):
        """All that gh gave issues.py in the last run."""
        with open(self.log, encoding="utf-8") as f:
            return "\n".join(json.loads(line)["stdout"] for line in f)

    def judged(self, *issues, authors=AUTHORS, repo=REPO, **fixture):
        """{number: what `read` says of the issue}, which `list` must say too."""
        self.github(*issues, **fixture)
        listed = self.run_issues("list", authors=authors, repo=repo)
        self.assertEqual((listed.returncode, listed.stderr), (0, ""))
        *lines, total = listed.stdout.splitlines()
        rows = dict(line.split(" | ")[0].split(" ", 1) for line in lines)
        out = {}
        for i in issues:
            number = str(i["number"])
            p = self.run_issues("read", number, authors=authors, repo=repo)
            head, said = p.stdout.splitlines()[0].split(" | ")[0].split(" ", 1)
            self.assertEqual((head, p.stderr), (f"#{number}", ""))
            self.assertEqual(p.returncode, 0 if said == TAKEN else 1, p.stdout)
            self.assertEqual(rows.get(head), None if said == UNLISTED or i["state"] != "OPEN" else said)
            out[i["number"]] = said
        self.assertIn(f"作者が一覧にない issue が {list(out.values()).count(UNLISTED)} 件", total)
        return out

    def assert_judged(self, said, fields, **fixture):
        """An issue by the owner with these fields is judged so."""
        self.assertEqual(self.judged(issue(1, **fields), **fixture), {1: said})


class Authors(Issues):
    def test_the_issue_of_a_listed_author_is_taken(self):
        self.assertEqual(self.judged(issue(1), issue(2, TEAMMATE)), {1: TAKEN, 2: TAKEN})

    def test_the_text_of_an_unlisted_author_is_never_asked_for(self):
        self.github(issue(1), issue(2, STRANGER, title=STRANGE, body=STRANGE, comments=[comment(OWNER, "Comment 2")]))
        p = self.run_issues("list")
        self.assertEqual(p.stdout.splitlines(), ["#1 拾う | owner | Title 1",
                                                 "拾う 1 件、待つ 0 件、拾わない 0 件。ほかに、作者が一覧にない issue が 1 件"])
        self.assertIn("Body 1", self.answers())
        self.assertNotIn(STRANGE, self.answers())
        p = self.run_issues("read", "2")
        self.assertEqual((p.returncode, p.stdout), (1, f"#2 {UNLISTED}\n"))
        self.assertNotIn(STRANGE, self.answers())
        self.assertNotIn("Comment 2", self.answers())

    def test_the_issue_of_a_deleted_account_is_never_taken(self):
        for authors in (AUTHORS, ("ghost",)):
            with self.subTest(authors):
                self.assertEqual(self.judged(issue(1, None, title=STRANGE, body=STRANGE), authors=authors),
                                 {1: UNLISTED})

    def test_a_bot_is_taken_and_a_person_with_its_name_is_not(self):
        person = issue(2, user("github-actions"), title=STRANGE, body=STRANGE)
        self.assertEqual(self.judged(issue(1, CI), person), {1: TAKEN, 2: UNLISTED})

    def test_a_person_is_taken_and_a_bot_with_the_same_name_is_not(self):
        bot = issue(2, {"__typename": "Bot", "login": "teammate"}, title=STRANGE, body=STRANGE)
        self.assertEqual(self.judged(issue(1, TEAMMATE), bot), {1: TAKEN, 2: UNLISTED})

    def test_a_mannequin_or_an_organization_with_a_listed_name_is_never_taken(self):
        self.assertEqual(self.judged(*(issue(n, {"__typename": kind, "login": "teammate"}, title=STRANGE, body=STRANGE)
                                       for n, kind in enumerate(("Mannequin", "Organization"), 1))),
                         {1: UNLISTED, 2: UNLISTED})

    def test_without_an_author_only_the_gh_user_is_trusted(self):
        self.assertEqual(self.judged(issue(1), issue(2, TEAMMATE, title=STRANGE), authors=()), {1: TAKEN, 2: UNLISTED})

    def test_the_gh_user_is_trusted_only_when_listed(self):
        self.assertEqual(self.judged(issue(1, title=STRANGE), issue(2, TEAMMATE), authors=("teammate",)),
                         {1: UNLISTED, 2: TAKEN})


class Edits(Issues):
    TEXT = {"title": STRANGE, "body": STRANGE}

    def test_a_text_that_only_listed_people_changed_is_taken(self):
        self.assert_judged(TAKEN, dict(edits(TEAMMATE, CI, OWNER), timelineItems=renames(TEAMMATE, CI)))

    def test_a_body_that_an_unlisted_person_edited_waits(self):
        self.assert_judged(waits(EDITED), dict(self.TEXT, **edits(STRANGER, OWNER)))

    def test_a_body_that_an_unlisted_person_edited_waits_after_a_listed_one_edited_it_too(self):
        self.assert_judged(waits(EDITED), dict(self.TEXT, **edits(OWNER, STRANGER, OWNER)))

    def test_a_title_that_an_unlisted_person_changed_waits(self):
        for actors in ((STRANGER,), (STRANGER, OWNER), (OWNER, STRANGER)):
            with self.subTest(actors):
                self.assert_judged(waits(EDITED), dict(self.TEXT, timelineItems=renames(*actors)))

    def test_a_change_by_a_deleted_account_waits(self):
        self.assert_judged(waits(EDITED), dict(self.TEXT, **edits(None, OWNER)))
        self.assert_judged(waits(EDITED), dict(self.TEXT, timelineItems=renames(None)))

    def test_more_edits_of_the_body_than_were_read_wait(self):
        self.assert_judged(TAKEN, edits(*[OWNER] * 100))
        self.assert_judged(waits(UNREAD), dict(self.TEXT, **edits(*[OWNER] * 100, STRANGER)))

    def test_more_changes_of_the_title_than_were_read_wait(self):
        self.assert_judged(TAKEN, dict(timelineItems=renames(*[OWNER] * 100)))
        self.assert_judged(waits(UNREAD), dict(self.TEXT, timelineItems=renames(*[OWNER] * 100, STRANGER)))

    def test_an_edit_that_github_does_not_explain_waits(self):
        for name, unexplained in (("edited, with no edits", edits()), ("no list of edits", {"userContentEdits": None}),
                                  ("a null edit", dict(edits(OWNER), userContentEdits=[None, {"editor": OWNER}]))):
            with self.subTest(name):
                self.assert_judged(waits(UNREAD), dict(self.TEXT, **unexplained))

    def test_the_title_is_not_shown_and_nothing_else_is_read_out(self):
        self.github(issue(1, comments=[comment(OWNER, "Comment 1")], **self.TEXT, **edits(STRANGER, OWNER)))
        self.assertEqual(self.run_issues("list").stdout.splitlines()[0],
                         f"#1 {waits(EDITED)} | owner | （題名は出さない）")
        p = self.run_issues("read", "1")
        self.assertEqual((p.returncode, p.stdout), (1, f"#1 {waits(EDITED)}\n"))
        self.assertIn(STRANGE, self.answers())
        self.assertNotIn("Comment 1", self.answers())


class PullRequests(Issues):
    CLOSES, PART = f"{STRANGE} Closes #1", f"{STRANGE} Part of #1"

    def test_a_strangers_pull_request_from_a_fork_never_holds_an_issue_up(self):
        fork = pull(7, STRANGER, head=FORK, body=self.CLOSES)
        self.assert_judged(TAKEN, dict(closedByPullRequestsReferences=[fork]))
        self.assert_judged(TAKEN, dict(timelineItems=mentions(fork, dict(fork, body=self.PART))))
        self.assertIn(STRANGE, self.answers())

    def test_a_strangers_pull_request_in_another_repository_never_holds_an_issue_up(self):
        body = f"Closes {REPO}#1, part of {REPO}#1"
        for name, head in (("from there", FORK), ("from a branch of this one", REPO)):
            with self.subTest(name):
                other = pull(7, STRANGER, repo=FORK, head=head, body=body)
                self.assert_judged(TAKEN, dict(closedByPullRequestsReferences=[other], timelineItems=mentions(other)))

    def test_a_strangers_pull_request_from_a_deleted_fork_never_holds_an_issue_up(self):
        gone = pull(7, STRANGER, head=None, body=self.CLOSES)
        self.assert_judged(TAKEN, dict(closedByPullRequestsReferences=[gone], timelineItems=mentions(gone)))

    def test_a_pull_request_of_a_deleted_account_counts_only_from_a_branch_here(self):
        self.assert_judged(TAKEN, dict(closedByPullRequestsReferences=[pull(7, None, head=FORK)]))
        self.assert_judged(waits(pull_open(7)), dict(closedByPullRequestsReferences=[pull(7, None)]))

    def test_a_listed_authors_pull_request_from_a_fork_holds_the_issue_up(self):
        for head in ("teammate/example-app", None):
            mine = pull(7, TEAMMATE, head=head, body=self.CLOSES)
            with self.subTest(head):
                self.assert_judged(waits(pull_open(7)), dict(closedByPullRequestsReferences=[mine]))
                self.assert_judged(waits(pull_open(7)), dict(timelineItems=mentions(mine)))

    def test_a_listed_bots_pull_request_counts_only_from_a_branch_here(self):
        for repo, head in ((FORK, FORK), (FORK, REPO), (REPO, FORK)):
            with self.subTest(repo=repo, head=head):
                away = pull(7, CI, repo=repo, head=head, body=f"Closes {REPO}#1, part of {REPO}#1")
                self.assert_judged(TAKEN, dict(closedByPullRequestsReferences=[away], timelineItems=mentions(away)))
        self.assert_judged(waits(pull_open(7)), dict(timelineItems=mentions(pull(7, CI, body=self.CLOSES))))

    def test_a_number_too_long_to_read_does_not_stop_the_list(self):
        self.assert_judged(TAKEN, dict(timelineItems=mentions(pull(7, TEAMMATE, body=f"Part of #{'1' * 5000}"))))

    def test_an_unlisted_colleagues_pull_request_from_a_branch_here_holds_the_issue_up(self):
        colleagues = pull(7, user("colleague"), body=self.CLOSES)
        self.assert_judged(waits(pull_open(7)), dict(closedByPullRequestsReferences=[colleagues]))
        self.assert_judged(waits(pull_open(7)), dict(timelineItems=mentions(colleagues)))

    def test_part_of_an_issue_holds_it_up(self):
        for body in (self.PART, f"Part of: {REPO}#1", f"part of https://github.com/{REPO}/issues/1"):
            with self.subTest(body):
                self.assert_judged(waits(pull_open(7)), dict(timelineItems=mentions(pull(7, TEAMMATE, body=body))))

    def test_a_pull_request_that_only_mentions_the_issue_does_not_hold_it_up(self):
        for body in ("See #1", "Closes #11", "Part of #2, see #1", "Closes other/example-app#1", "`Closes #1`"):
            with self.subTest(body):
                self.assert_judged(TAKEN, dict(timelineItems=mentions(pull(7, TEAMMATE, body=body))))

    def test_a_number_alone_is_an_issue_of_the_pull_requests_own_repository(self):
        there = pull(7, TEAMMATE, repo="teammate/tool", head="teammate/tool", body="See this. Closes #1")
        self.assert_judged(TAKEN, dict(timelineItems=mentions(there)))
        named = dict(there, body=f"Closes {REPO}#1")
        self.assert_judged(waits(pull_open(7, repo="teammate/tool")), dict(timelineItems=mentions(named)))

    def test_a_closed_or_merged_pull_request_does_not_hold_an_issue_up(self):
        for state in ("CLOSED", "MERGED"):
            done = pull(7, TEAMMATE, body=self.CLOSES, state=state)
            with self.subTest(state):
                self.assert_judged(TAKEN, dict(closedByPullRequestsReferences=[done], timelineItems=mentions(done)))

    def test_an_issue_that_mentions_the_issue_does_not_hold_it_up(self):
        self.assert_judged(TAKEN, dict(timelineItems=mentions({"__typename": "Issue"})))

    def test_each_pull_request_is_named_once(self):
        both = pull(7, TEAMMATE, body=self.CLOSES)
        self.assert_judged(waits(pull_open(7, 8)), dict(
            closedByPullRequestsReferences=[both], timelineItems=mentions(both, both, pull(8, OWNER, body=self.PART))))


class OtherReasons(Issues):
    def test_an_assigned_issue_waits(self):
        for actor in (STRANGER, CI):
            with self.subTest(actor):
                self.assert_judged(waits(ASSIGNED), dict(assignedActors=[actor]))

    def test_the_issue_of_an_automation_is_not_taken(self):
        self.assert_judged("拾わない（Automation が立てた issue）", dict(
            body="<!-- some-bot suggestions:example-org/example-app#3 -->\nText.", assignedActors=[OWNER]))

    def test_a_closed_issue_is_not_listed_and_waits_when_it_is_read(self):
        self.assert_judged(waits("閉じている"), dict(state="CLOSED"))

    def test_all_the_reasons_that_hold_are_named(self):
        fields = dict(assignedActors=[OWNER], closedByPullRequestsReferences=[pull(7, TEAMMATE)], title=STRANGE,
                      body=STRANGE, **edits(STRANGER, OWNER))
        self.assert_judged(waits(ASSIGNED, pull_open(7), EDITED), fields)
        self.assert_judged(waits("閉じている", ASSIGNED, pull_open(7), EDITED), dict(fields, state="CLOSED"))


class Comments(Issues):
    LEFT_OUT = "（一覧にない人が書いたか、変えたもの。または、変えた人を全部は読めないもの）"

    def test_the_text_and_every_trusted_comment_are_read_out(self):
        self.github(issue(1, comments=[comment(TEAMMATE, "First"), comment(CI, "Second", **edits(OWNER, CI))]))
        p = self.run_issues("read", "1")
        self.assertEqual((p.returncode, p.stdout), (0, "\n\n".join((
            "#1 拾う | owner | Title 1", "Body 1", "コメント | teammate | 2026-12-01T00:00:00Z\nFirst",
            "コメント | github-actions[bot] | 2026-12-01T00:00:00Z\nSecond",
            f"読んでいないコメント: 0 件{self.LEFT_OUT}")) + "\n"))

    def test_a_comment_an_unlisted_person_wrote_or_changed_is_only_counted(self):
        for name, left_out in (("written", comment(STRANGER, STRANGE)),
                               ("written by a deleted account", comment(None, STRANGE)),
                               ("written, and edited by a listed person", comment(STRANGER, STRANGE, **edits(OWNER))),
                               ("edited", comment(OWNER, STRANGE, **edits(STRANGER, OWNER))),
                               ("edited, then by a listed person", comment(OWNER, STRANGE, **edits(OWNER, STRANGER))),
                               ("edited, by whom is not said", comment(OWNER, STRANGE, **edits()))):
            with self.subTest(name):
                self.github(issue(1, comments=[left_out, comment(OWNER, "Mine")]))
                p = self.run_issues("read", "1")
                self.assertEqual((p.returncode, p.stdout), (0, "\n\n".join((
                    "#1 拾う | owner | Title 1", "Body 1", "コメント | owner | 2026-12-01T00:00:00Z\nMine",
                    f"読んでいないコメント: 1 件{self.LEFT_OUT}")) + "\n"))
                self.assertIn(STRANGE, self.answers())

    def test_an_issue_that_waits_is_read_out_too(self):
        self.github(issue(1, assignedActors=[OWNER]))
        p = self.run_issues("read", "1")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(p.stdout.split("\n\n")[:2], [f"#1 {waits(ASSIGNED)} | owner | Title 1", "Body 1"])


class Pages(Issues):
    """Pages of 2, with what decides on the last one."""

    def test_the_issues_of_every_page_are_listed_newest_first(self):
        self.github(*(issue(n) for n in range(1, 6)), issue(6, STRANGER), page_size=2)
        self.assertEqual([line.split(" ")[0] for line in self.run_issues("list").stdout.splitlines()],
                         ["#5", "#4", "#3", "#2", "#1", "拾う"])

    def test_a_pull_request_on_the_last_page_holds_the_issue_up(self):
        others = [pull(n, STRANGER, head=FORK, body="Closes #1") for n in range(2, 6)]
        mine = pull(7, TEAMMATE, body="Closes #1")
        for field, last in (("closedByPullRequestsReferences", [*others, mine]),
                            ("timelineItems", mentions(*others, mine))):
            with self.subTest(field):
                self.assert_judged(waits(pull_open(7)), {field: last}, page_size=2)
                self.assert_judged(TAKEN, {field: last[:-1]}, page_size=2)

    def test_the_comments_of_every_page_are_read(self):
        mine = [comment(OWNER, f"Comment {n}") for n in range(4)]
        self.github(issue(1, comments=[*mine, comment(STRANGER, STRANGE)]), page_size=2)
        said = self.run_issues("read", "1").stdout
        self.assertEqual([n for n in range(4) if f"\nComment {n}\n" in said], [0, 1, 2, 3])
        self.assertIn("読んでいないコメント: 1 件", said)


class IncompleteAnswers(Issues):
    def assert_no_answer(self, *args):
        p = self.run_issues(*args)
        self.assertEqual((p.returncode, p.stdout), (3, ""))
        self.assertIn("GitHub から全部は読めなかった", p.stderr)

    def fields(self):
        return dict(title=STRANGE, body=STRANGE, comments=[comment(STRANGER, STRANGE)],
                    closedByPullRequestsReferences=[pull(7, STRANGER, head=FORK)])

    def test_a_partial_answer_judges_nothing_and_quotes_none_of_it(self):
        for code, stderr, silent in ((1, "gh: Something went wrong", False), (0, "", False), (1, "", True)):
            for field in ("userContentEdits", "closedByPullRequestsReferences", "headRepository"):
                with self.subTest(field, code=code, silent=silent):
                    self.github(issue(2), issue(1, **self.fields()),
                                broken={"issue": 1, "field": field, "exit": code, "stderr": stderr, "silent": silent})
                    self.assert_no_answer("list")
                    self.assertIn(STRANGE, self.answers())
                    self.assert_no_answer("read", "1")

    def test_a_partial_answer_about_the_comments_reads_nothing_out(self):
        for code in (0, 1):
            with self.subTest(code):
                self.github(issue(1), broken={"issue": 1, "field": "comments", "exit": code})
                self.assert_no_answer("read", "1")
                self.assertEqual(self.run_issues("list").returncode, 0)

    def test_a_null_in_a_list_or_for_one_judges_nothing(self):
        for field in ("closedByPullRequestsReferences", "timelineItems", "comments"):
            for value in ([None], None):
                with self.subTest(field, value=value):
                    self.github(issue(2), issue(1, **{field: value}))
                    self.assert_no_answer("read", "1")
                    if field != "comments":
                        self.assert_no_answer("list")
        self.github(issue(2), None)
        self.assert_no_answer("list")

    def test_an_issue_or_a_repository_that_is_not_there_is_no_answer(self):
        self.github(issue(1))
        self.assert_no_answer("read", "2")
        self.assertEqual(self.run_issues("list", repo="example-org/other").returncode, 3)

    def test_the_judgment_alone_ignores_an_unlisted_author(self):
        names = issue_trust.trusted(("@me",), "owner")
        self.assertEqual(issue_trust.judge({"author": STRANGER}, [], [], names),
                         issue_trust.Verdict(issue_trust.IGNORE, (issue_trust.UNLISTED,)))

    def test_a_query_that_lost_a_field_trusts_nobody(self):
        names = issue_trust.trusted(("@me",), "owner")
        whole = issue(1, renames={"nodes": [], "pageInfo": {"hasNextPage": False}}, assignedActors={"totalCount": 0},
                      userContentEdits={"nodes": [], "pageInfo": {"hasNextPage": False}})
        fork = pull(7, STRANGER, head=FORK)
        self.assertEqual(issue_trust.judge(whole, [fork], [fork], names).action, issue_trust.TAKE)
        for field in ("number", "state", "body", "author", "repository", "lastEditedAt", "userContentEdits", "renames",
                      "assignedActors"):
            with self.subTest(field), self.assertRaises(KeyError):
                issue_trust.judge({k: v for k, v in whole.items() if k != field}, [], [], names)
        for field in ("state", "author", "repository", "headRepository"):
            with self.subTest(pull=field), self.assertRaises(KeyError):
                issue_trust.judge(whole, [{k: v for k, v in fork.items() if k != field}], [], names)


class Names(Issues):
    def test_the_case_of_a_login_or_a_repository_makes_no_difference(self):
        self.assertEqual(self.judged(issue(1, user("TeamMate")), issue(2, user("Owner"), **edits(user("TEAMMATE"))),
                                     issue(3, CI), authors=("teamMATE", "@me", "GitHub-Actions[bot]"),
                                     repo="Example-Org/EXAMPLE-app"), {1: TAKEN, 2: TAKEN, 3: TAKEN})
        here = pull(7, user("colleague"), repo="Example-Org/example-app", head="example-org/Example-App",
                    body="Closes EXAMPLE-org/example-APP#1")
        said = waits(pull_open(7, repo="Example-Org/example-app"))
        self.assert_judged(said, dict(closedByPullRequestsReferences=[here]))
        self.assert_judged(said, dict(timelineItems=mentions(here)))


class Usage(Issues):
    def test_a_wrong_command_line_reads_nothing(self):
        self.github(issue(1))
        for args, given in ((("list",), dict(authors=("two words",))), (("list",), dict(authors=("teammate", "*"))),
                            (("list",), dict(authors=("",))), (("list",), dict(repo="example-app")),
                            (("list",), dict(repo=f"https://github.com/{REPO}")), (("read",), {}),
                            (("read", "one"), {}), (("read", "0"), {}), ((), {}), (("take", "1"), {})):
            with self.subTest(args, **given):
                p = self.run_issues(*args, **given)
                self.assertEqual((p.returncode, p.stdout, self.answers()), (2, "", ""))
                self.assertNotEqual(p.stderr, "")


if __name__ == "__main__":
    unittest.main()
