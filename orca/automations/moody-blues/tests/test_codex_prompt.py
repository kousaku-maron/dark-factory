"""Tests that scripts/codex_prompt.py prints the prompt in prompts/codex-review/, and refuses files that do not fit."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from test_moody_blues import AUTOMATION, SCRIPTS
import codex_prompt

PROMPTS = os.path.join(AUTOMATION, "prompts", "codex-review")
CODEX_ONLY = "(`AGENTS.override.md`, `AGENTS.md`, then configured fallback filenames)"
EVERY_AGENT = "(such as `AGENTS.md` or `CLAUDE.md`)"


def read(path):
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


class ShippedPrompt(unittest.TestCase):
    def test_it_is_the_original_with_only_the_texts_for_codex_replaced(self):
        before, after = read(os.path.join(PROMPTS, "upstream.md")).split(CODEX_ONLY)
        self.assertEqual(codex_prompt.build(), before + EVERY_AGENT + after)

    def test_the_license_and_the_notice_are_there(self):
        self.assertIn("Apache License", read(os.path.join(PROMPTS, "LICENSE")))
        self.assertTrue(read(os.path.join(PROMPTS, "NOTICE")).startswith("OpenAI Codex\nCopyright"))


class CopiedFolder(unittest.TestCase):
    """A copy of the automation's scripts/ and prompts/, which a test may break."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="mb-prompt.")
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.folder = os.path.join(self.root, "prompts", "codex-review")
        shutil.copytree(PROMPTS, self.folder)

    def write(self, name, text):
        with open(os.path.join(self.folder, name), "w", encoding="utf-8", newline="") as f:
            f.write(text)

    def write_original(self, text):
        """Another original, with the sha256 that belongs to it."""
        self.write("upstream.md", text)
        self.write("upstream.json", json.dumps({"sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}))

    def write_entries(self, *entries):
        self.write("substitutions.json", json.dumps([
            {"pattern": pattern, "replacement": replacement, "why": why} for pattern, replacement, why in entries]))

    def assert_refused(self, name, problem):
        with self.assertRaises(codex_prompt.PromptError) as ctx:
            codex_prompt.build(self.folder)
        message = str(ctx.exception)
        self.assertTrue(message.startswith(os.path.join(self.folder, name) + ": "), message)
        self.assertIn(problem, message)

    def test_an_original_that_changed_by_one_byte(self):
        text = read(os.path.join(self.folder, "upstream.md"))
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
        self.assertEqual(codex_prompt.build(self.folder), "1 two 3\n")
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

    def test_a_file_that_is_gone_or_no_json(self):
        self.write("substitutions.json", "[")
        self.assert_refused("substitutions.json", "invalid JSON")
        os.remove(os.path.join(self.folder, "upstream.md"))
        self.assert_refused("upstream.md", "cannot read")


class Command(CopiedFolder):
    def run_command(self, scripts):
        """The command as a bot runs it: through a symlink of scripts/ in its home, here in a locale without UTF-8."""
        home = tempfile.mkdtemp(dir=self.root)
        os.symlink(scripts, os.path.join(home, "scripts"))
        env = dict(os.environ, LC_ALL="C", PYTHONUTF8="0", PYTHONCOERCECLOCALE="0")
        return subprocess.run([sys.executable, os.path.join("scripts", "codex_prompt.py")], cwd=home, env=env,
                              capture_output=True, timeout=60)

    def test_it_prints_the_prompt_as_utf_8(self):
        r = self.run_command(SCRIPTS)
        self.assertEqual((r.returncode, r.stderr), (0, b""))
        self.assertEqual(r.stdout.decode("utf-8"), codex_prompt.build())

    def test_it_exits_1_and_prints_no_prompt_when_the_files_do_not_fit(self):
        # SCRIPTS_DIR of moody_blues.py leads to orca/lib too, so the copy needs the same place in the tree.
        scripts = os.path.join(self.root, "automations", "moody-blues", "scripts")
        shutil.copytree(SCRIPTS, scripts, ignore=shutil.ignore_patterns("__pycache__"))
        os.symlink(os.path.join(AUTOMATION, "..", "..", "lib"), os.path.join(self.root, "lib"))
        os.symlink(os.path.join(self.root, "prompts"), os.path.join(os.path.dirname(scripts), "prompts"))
        self.write("upstream.md", "changed\n")
        r = self.run_command(scripts)
        self.assertEqual((r.returncode, r.stdout), (1, b""))
        self.assertIn(b"upstream.md: its sha256 is ", r.stderr)


if __name__ == "__main__":
    unittest.main()
