"""Tests that scripts/review_prompt.py prints the prompt of a review and the rules for it, and refuses files that do not
fit. The tests of reviews.py are in test_reviews.py."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from test_moody_blues import AUTOMATION, SCRIPTS
import review_prompt
import reviews

PROMPTS = os.path.join(AUTOMATION, "prompts")
CODEX_ONLY = "(`AGENTS.override.md`, `AGENTS.md`, then configured fallback filenames)"
EVERY_AGENT = "(such as `AGENTS.md` or `CLAUDE.md`)"
RULES = "\n# Rules of moody-blues for this review\n\nThese rules are added to the text above.\n\n"
CODEX_RULES = RULES + (
    "- Do this review yourself. Start no subagent and no other agent for it.\n"
    "- Write the `original_severity` of each finding exactly as the review gave it. `P0`, `P1`: saved as `blocking`. `P2`, "
    "`P3`: saved as `suggestion`. `null`, when the review gave none: saved as `suggestion`.\n")


def read(*path):
    with open(os.path.join(*path), encoding="utf-8", newline="") as f:
        return f.read()


class ShippedPrompt(unittest.TestCase):
    def test_codex_review_is_the_original_with_only_the_texts_for_codex_replaced_and_the_rules(self):
        before, after = read(PROMPTS, "codex-review", "upstream.md").split(CODEX_ONLY)
        self.assertEqual(review_prompt.build("codex-review"), before + EVERY_AGENT + after + CODEX_RULES)

    def test_the_license_and_the_notice_are_there(self):
        self.assertIn("Apache License", read(PROMPTS, "codex-review", "LICENSE"))
        self.assertTrue(read(PROMPTS, "codex-review", "NOTICE").startswith("OpenAI Codex\nCopyright"))


class CopiedFolder(unittest.TestCase):
    """A copy of the prompts/ of the automation, which a test may break."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="mb-prompt.")
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.prompts = os.path.join(self.root, "prompts")
        self.folder = os.path.join(self.prompts, "codex-review")
        shutil.copytree(PROMPTS, self.prompts)

    def write(self, name, text):
        with open(os.path.join(self.folder, name), "w", encoding="utf-8", newline="") as f:
            f.write(text)

    def write_review(self, **changes):
        self.write("review.json", json.dumps({**json.loads(read(PROMPTS, "codex-review", "review.json")), **changes}))

    def refused(self, name, action):
        """The problem that action finds in the file."""
        with self.assertRaises(reviews.ReviewError) as ctx:
            action("codex-review", self.prompts)
        path, _, problem = str(ctx.exception).partition(": ")
        self.assertEqual(path, os.path.join(self.folder, name))
        return problem


class Building(CopiedFolder):
    def write_original(self, text):
        """Another original, with the sha256 that belongs to it."""
        self.write("upstream.md", text)
        self.write("upstream.json", json.dumps({"sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}))

    def write_entries(self, *entries):
        self.write("substitutions.json", json.dumps([
            {"pattern": pattern, "replacement": replacement, "why": why} for pattern, replacement, why in entries]))

    def assert_refused(self, name, problem):
        self.assertIn(problem, self.refused(name, review_prompt.build))

    def built(self):
        return review_prompt.build("codex-review", self.prompts)

    def test_an_original_that_changed_by_one_byte(self):
        text = read(self.folder, "upstream.md")
        self.write("upstream.md", text[:-1] + " ")
        self.assert_refused("upstream.md", "but upstream.json says ec60e7f3")

    def test_a_pattern_is_in_the_original_exactly_once(self):
        self.write_original("one two two\n")
        for pattern, count in (("three", 0), ("two", 2)):
            with self.subTest(pattern=pattern):
                self.write_entries((pattern, "x", "y"))
                self.assert_refused("substitutions.json", "[0].pattern must be in upstream.md exactly once, but is there "
                                                          f"{count} times")

    def test_an_entry_does_not_disturb_a_later_one(self):
        self.write_original("one two three\n")
        self.write_entries(("one", "1", "y"), ("three", "3", "y"))
        self.assertEqual(self.built(), "1 two 3\n" + CODEX_RULES)
        for first, count in ((("one two", "1", "y"), 0), (("one", "two", "y"), 2)):
            with self.subTest(first=first):
                self.write_entries(first, ("two", "2", "y"))
                self.assert_refused("substitutions.json", "[1].pattern must be in the text that the entries before it leave "
                                                          f"exactly once, but is there {count} times")

    def test_an_entry_has_three_texts(self):
        self.write_original("one\n")
        for why in ("", " \n", None):
            with self.subTest(why=why):
                self.write_entries(("one", "1", why))
                self.assert_refused("substitutions.json", "[0].why must be a non-blank string")
        for entry in ({"pattern": "one", "replacement": "1"},
                      {"pattern": "one", "replacement": "1", "why": "y", "note": "n"}, "one"):
            with self.subTest(entry=entry):
                self.write("substitutions.json", json.dumps([entry]))
                self.assert_refused("substitutions.json", "[0] must have exactly the keys pattern, replacement, why")

    def test_a_file_that_is_no_json(self):
        self.write("substitutions.json", "[")
        self.assert_refused("substitutions.json", "invalid JSON")

    def test_the_rules_follow_from_review_json(self):
        self.write_original("one")
        self.write_entries()
        self.write_review(worker_rules=["First.", "Second."], severities={"Nit": "suggestion"},
                          without_severity="blocking")
        given = "- Write the `original_severity` of each finding exactly as the review gave it. "
        self.assertEqual(self.built(), "one\n" + RULES + "- First.\n- Second.\n" + given + "`Nit`: saved as `suggestion`. "
                         "`null`, when the review gave none: saved as `blocking`.\n")
        self.write_review(worker_rules=[], severities={})
        self.assertEqual(self.built(), "one\n" + RULES + given +
                         "`null`, when the review gave none: saved as `suggestion`.\n")


class Command(CopiedFolder):
    def run_command(self, scripts, *args):
        """The command as a bot runs it: through a symlink of scripts/ in its home, here in a locale without UTF-8."""
        home = tempfile.mkdtemp(dir=self.root)
        os.symlink(scripts, os.path.join(home, "scripts"))
        env = dict(os.environ, LC_ALL="C", PYTHONUTF8="0", PYTHONCOERCECLOCALE="0")
        return subprocess.run([sys.executable, os.path.join("scripts", "review_prompt.py"), *args], cwd=home, env=env,
                              capture_output=True, timeout=60)

    def test_it_prints_the_prompt_as_utf_8(self):
        r = self.run_command(SCRIPTS, "codex-review")
        self.assertEqual((r.returncode, r.stderr), (0, b""))
        self.assertEqual(r.stdout.decode("utf-8"), review_prompt.build("codex-review"))

    def test_it_exits_1_and_prints_no_prompt_when_the_files_do_not_fit(self):
        scripts = os.path.join(self.root, "scripts")
        shutil.copytree(SCRIPTS, scripts, ignore=shutil.ignore_patterns("__pycache__"))
        self.write("upstream.md", "changed\n")
        r = self.run_command(scripts, "codex-review")
        self.assertEqual((r.returncode, r.stdout), (1, b""))
        self.assertIn(b"upstream.md: its sha256 is ", r.stderr)

    def test_a_review_it_does_not_have(self):
        for name in ("thermos", "", "../prompts/codex-review"):
            with self.subTest(name=name):
                r = self.run_command(SCRIPTS, name)
                self.assertEqual((r.returncode, r.stdout), (1, b""))
                self.assertEqual(r.stderr.decode(), f"no review {name!r}; there are: {', '.join(reviews.names())}\n")

    def test_it_takes_one_review(self):
        for args in ((), ("codex-review", "codex-review")):
            with self.subTest(args=args):
                r = self.run_command(SCRIPTS, *args)
                self.assertEqual((r.returncode, r.stdout, r.stderr), (2, b"", b"usage: review_prompt.py <review>\n"))


if __name__ == "__main__":
    unittest.main()
