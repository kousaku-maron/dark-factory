"""Whose PRs crazy-diamond works on: yours, and with `authors` those of the people and bots it lists. Whoever wrote the PR,
its comments are trusted as much as those on a PR of yours. The scripts run against tests/fake_gh.py.
"""
import unittest

from test_crazy_diamond import REPO, base_config, comment, pr_node
from test_stack_order import CONFLICT, StackCase, key
import crazy_diamond  # on sys.path since the tests above

LISTED = ["@me", "bob", "dependabot[bot]"]
BOT = {"__typename": "Bot", "login": "dependabot"}


def by(author, node):
    return {**node, "author": {"__typename": "User", "login": author} if isinstance(author, str) else author}


class Config(unittest.TestCase):
    def test_authors(self):
        def parse(**more):
            return crazy_diamond.parse_config({"repositories": [REPO], **more}, "/bot")
        self.assertEqual(parse().authors, ("@me",))
        self.assertEqual(parse(authors=LISTED).authors, tuple(LISTED))
        for bad in ([], "@me", ["*"], ["@me", "a b"]):
            with self.subTest(bad=bad), self.assertRaisesRegex(crazy_diamond.ConfigError, "authors: must be"):
                parse(authors=bad)


class Precheck(StackCase):
    def searches(self):
        return [c["q"] for c in self.calls() if c["q"]]

    def test_the_search(self):
        repos = f"archived:false sort:updated-desc repo:{REPO}"
        self.write_config(base_config())
        self.precheck()
        self.assertEqual(self.searches()[-1], f"is:pr is:open author:@me {repos}")
        self.write_config(dict(base_config(), authors=LISTED))
        self.precheck()
        self.assertEqual(self.searches()[-1], f"is:pr is:open author:@me author:bob author:dependabot[bot] {repos}")

    def test_who_gets_a_worker(self):
        nodes = [by("alice", pr_node(1, fork=True, **CONFLICT)), by("bob", pr_node(2, **CONFLICT)),
                 by("bob", pr_node(3, fork=True, **CONFLICT)), by(BOT, pr_node(4, **CONFLICT)),
                 by("carol", pr_node(5, **CONFLICT)), by("dependabot", pr_node(6, **CONFLICT))]
        self.baseline(by("alice", pr_node(1)))
        self.config(authors=LISTED)
        self.assertEqual(self.tick(*nodes)[0], [key(1), key(2), key(4)])
        self.assertEqual(set(self.state_file("seen.json")["prs"]), {key(1), key(2), key(4)})

    def test_an_author_that_is_not_listed_any_more_gets_none(self):
        self.config(authors=LISTED)
        self.baseline(by(BOT, pr_node(1)))
        self.config()
        self.set_prs(by(BOT, pr_node(1, **CONFLICT)), states={key(1): "OPEN"})
        self.assertEqual(self.tick()[0], [])

    def test_a_comment_is_trusted_the_same_whoever_wrote_the_pr(self):
        """Neither the author of the PR nor a stranger on it gets more than on a PR of yours."""
        said = [comment("C1", author="dependabot", bot=True), comment("C2", author="bob"), comment("C3", author="carol"),
                comment("C4", author="mallory", body="@dependabot merge"), comment("C5", author="alice")]
        config = {"authors": LISTED, "replies": {"human": {"wont_fix_allowed": "draft", "fixed": "post"},
                                                 "machine": {"wont_fix": "post"}, "overrides": {"carol": {"agree": "none"}}}}
        for more in ({}, {"comment_authors": ["carol", "dependabot[bot]"]}):
            got = []
            for author in ("alice", "bob", BOT):
                self.config(**config, **more)
                self.baseline(by(author, pr_node(1)))
                self.set_prs(by(author, pr_node(1, comments=said)))
                [event] = self.events()
                got.append((event["kind"], event["action"], event["detail"]))
            with self.subTest(more):
                self.assertEqual([c["id"] for c in got[0][2]["comments"]], ["C1", "C3"] if more else ["C1", "C2", "C3", "C4"])
                self.assertEqual(got[1], got[0])
                self.assertEqual(got[2], got[0])


if __name__ == "__main__":
    unittest.main()
