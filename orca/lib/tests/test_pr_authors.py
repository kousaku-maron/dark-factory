"""Tests for orca/lib/pr_authors.py."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from pr_authors import keep_wanted, parse_authors, search_terms  # noqa: E402

BOT = "dependabot[bot]"


def node(login, fork=False, kind="User"):
    return {"author": login and {"__typename": kind, "login": login}, "isCrossRepository": fork}


class Parse(unittest.TestCase):
    def test_the_default_is_the_viewer_alone(self):
        problems = []
        self.assertEqual(parse_authors(None, problems), ("@me",))
        self.assertEqual(problems, [])

    def test_logins_and_bots(self):
        problems, authors = [], ["@me", BOT, "Octo-Cat", "octo_corp", "7up"]
        self.assertEqual(parse_authors(authors, problems), tuple(authors))
        self.assertEqual(problems, [])

    def test_what_is_no_list_of_authors_is_a_problem(self):
        for value in ([], "", "@me", {"a": "b"}, 7, True):
            with self.subTest(value=value):
                problems = []
                parse_authors(value, problems)
                self.assertEqual(problems, [f"authors: must be a non-empty list, not {value!r}"])

    def test_each_bad_entry_is_named(self):
        bad = ["*", "octo*", "a b", "alice repo:x/y", "", "@you", "@me\n", "alice\n", "a/b", "[bot]", "a[bot]b", "a[bot][bot]",
               "app/dependabot", '"a"', "-alice", "é", None, 7, ["alice"]]
        problems = []
        parse_authors(["@me", *bad], problems)
        self.assertEqual(problems, [
            f'authors: must be "@me", a GitHub login, or a login with "[bot]", not {entry!r}' for entry in bad])


class Search(unittest.TestCase):
    def test_one_term_for_each_author(self):
        self.assertEqual(search_terms(("@me",)), "author:@me")
        self.assertEqual(search_terms(("@me", BOT)), "author:@me author:dependabot[bot]")


class KeepWanted(unittest.TestCase):
    def kept(self, authors, *nodes):
        return [nodes.index(n) for n in keep_wanted(list(nodes), authors, "Alice")]

    def test_with_the_viewer_alone_the_search_has_answered(self):
        nodes = [{"number": 1}, node("bob", fork=True), node(None)]
        self.assertIs(keep_wanted(nodes, ("@me",), "alice"), nodes)

    def test_a_fork_counts_only_for_the_viewer(self):
        self.assertEqual(self.kept(("@me", "bob", BOT), node("alice"), node("alice", fork=True), node("bob"),
                                   node("bob", fork=True), node("dependabot", kind="Bot"),
                                   node("dependabot", fork=True, kind="Bot")), [0, 1, 2, 4])

    def test_a_pr_that_does_not_say_whether_it_is_a_fork_is_dropped(self):
        unsaid = node("bob")
        del unsaid["isCrossRepository"]
        self.assertEqual(self.kept(("bob",), unsaid, node("bob", fork=None)), [])

    def test_the_viewer_without_me_is_an_author_like_the_others(self):
        self.assertEqual(self.kept(("bob",), node("alice")), [])
        self.assertEqual(self.kept(("alice",), node("alice"), node("alice", fork=True)), [0])

    def test_case_does_not_matter(self):
        self.assertEqual(self.kept(("BOB", "Dependabot[bot]"), node("Bob"), node("dependabot", kind="Bot")), [0, 1])

    def test_a_person_does_not_pass_for_a_bot_nor_a_bot_for_a_person(self):
        self.assertEqual(self.kept((BOT,), node("dependabot")), [])
        self.assertEqual(self.kept(("dependabot",), node("dependabot", kind="Bot")), [])

    def test_a_deleted_author_and_somebody_else_are_dropped(self):
        self.assertEqual(self.kept(("@me", "bob"), node(None), node("carol")), [])


if __name__ == "__main__":
    unittest.main()
