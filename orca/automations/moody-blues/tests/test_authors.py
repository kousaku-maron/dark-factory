"""Whose PRs moody-blues takes: yours, and with `authors` those of the people and bots it lists. The scripts run against
tests/fake_gh.py.
"""
import json
import os
import unittest

from test_moody_blues import REPO, SHA1, SHA2, SHA3, moody_blues, pr_node
from test_refusals import CONFIG, KEY, ScriptCase

LISTED = CONFIG + 'authors:\n  - "@me"\n  - bob\n  - "dependabot[bot]"\n'
BOT = {"__typename": "Bot", "login": "dependabot"}


def by(author, node):
    return {**node, "author": {"__typename": "User", "login": author} if isinstance(author, str) else author}


class Config(unittest.TestCase):
    def parse(self, **more):
        return moody_blues.parse_config({"repositories": [REPO], **more}, "/bot")

    def test_authors(self):
        self.assertEqual(self.parse().authors, ("@me",))
        self.assertEqual(self.parse(authors=None), self.parse())
        self.assertEqual(self.parse(authors=["@me", "dependabot[bot]"]).authors, ("@me", "dependabot[bot]"))
        for bad in ([], "@me", ["*"], ["@me", "a b"]):
            with self.subTest(bad=bad), self.assertRaisesRegex(moody_blues.ConfigError, "authors: must be"):
                self.parse(authors=bad)


class Precheck(ScriptCase):
    def precheck(self):
        """({key} of pending.json, {key} of heads.json) after a run."""
        pending = os.path.join(self.home, "state", "moody-blues", "pending.json")
        if os.path.exists(pending):
            os.remove(pending)
        r = self.run_script("precheck.py")
        self.assertIn(r.returncode, (0, 1), r.stderr)
        state = json.loads(self.run_script("state.py", "show").stdout)
        return ({pr["key"] for pr in (state["pending"] or {"prs": []})["prs"]}, set(state["heads"]["prs"]))

    def search_strings(self):
        return [arg[2:] for argv in self.read_calls() for arg in argv if arg.startswith("q=")]

    def test_the_search_without_the_setting(self):
        self.github()
        self.assertEqual(self.run_script("precheck.py").returncode, 1)
        self.assertEqual(self.search_strings(), [
            f"is:pr is:open author:@me archived:false sort:updated-desc repo:{REPO}"])

    def test_the_search_names_each_author(self):
        self.write_config(LISTED)
        self.github()
        self.assertEqual(self.run_script("precheck.py").returncode, 1)
        self.assertEqual(self.search_strings(), [
            "is:pr is:open author:@me author:bob author:dependabot[bot] archived:false sort:updated-desc "
            f"repo:{REPO}"])

    def test_a_fork_counts_only_when_it_is_yours(self):
        self.write_config(LISTED)
        nodes = [by("alice", pr_node(1, fork=True)), by("bob", pr_node(2, sha=SHA2)),
                 by("bob", pr_node(3, sha=SHA3, fork=True)), by(BOT, pr_node(4, sha="4444444")),
                 by(None, pr_node(5, sha="5555555")), by("carol", pr_node(6, sha="6666666"))]
        self.github(*nodes)
        self.assertEqual(self.run_script("precheck.py").returncode, 1)
        with open(os.path.join(self.home, "state", "moody-blues", "seen.json"), encoding="utf-8") as f:
            wanted = {KEY, f"{REPO}#2", f"{REPO}#4"}
            self.assertEqual(set(json.load(f)["prs"]), wanted)
        self.seed_seen()
        self.assertEqual(self.precheck(), (wanted, wanted))

    def test_the_open_prs_of_an_author_listed_later_are_verified(self):
        self.github(by("alice", pr_node(1, sha=SHA1)), by(BOT, pr_node(2, sha=SHA2)))
        self.assertEqual(self.run_script("precheck.py").returncode, 1)
        self.write_config(LISTED)
        self.assertEqual(self.precheck()[0], {f"{REPO}#2"})


if __name__ == "__main__":
    unittest.main()
