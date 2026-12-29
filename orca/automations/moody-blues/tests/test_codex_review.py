"""Tests of the codex-review check: it needs nothing installed."""
import json
import unittest

from test_moody_blues import REPO, pr_node
from test_refusals import KEY, ScriptCase


class DefaultCheck(ScriptCase):
    def test_verification_starts_with_nothing_installed(self):
        self.seed_seen()
        self.github(pr_node(1))
        r = self.run_script("precheck.py", "--agent", "claude", "--skills-home", self.skills_home.name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        found = json.loads(r.stdout)
        self.assertEqual(([pr["key"] for pr in found["prs"]], found["skills"]), ([KEY], ["codex-review"]))
        self.assertNotIn("missing_skills", found)

    def test_only_the_pstack_skill_is_missing_when_both_are_on(self):
        self.write_config(f"repositories:\n  - {REPO}\nchecks:\n  codex_review: true\n  pstack_thermos: true\n")
        self.github(pr_node(1))
        r = self.run_script("precheck.py", "--agent", "claude", "--skills-home", self.skills_home.name)
        found = json.loads(r.stdout)
        self.assertEqual((found["missing_skills"]["skills"], found["skills"]), (["thermos"], ["codex-review", "thermos"]))


if __name__ == "__main__":
    unittest.main()
