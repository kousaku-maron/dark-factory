"""Tests of the codex-review check: it needs nothing installed, its findings get their severity from their priority, and
it goes on with what the pstack checks saved."""
import json
import unittest

from test_moody_blues import REPO, SHA1, SHA2, make_artifact, make_finding, make_past, pr_node, without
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


def codex_finding(**overrides):
    return {**without(make_finding(skill="codex-review"), "severity"), **overrides}


def codex_artifact(*findings, **overrides):
    return make_artifact(skills_run=["codex-review"], findings=list(findings), **overrides)


class Findings(ScriptCase):
    def write(self, artifact, code=0):
        r = self.run_script("state.py", "write-artifact", stdin_text=json.dumps(artifact))
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r.stderr.strip() if code else json.loads(r.stdout)

    def earlier(self):
        return json.loads(self.run_script("state.py", "earlier-findings", REPO, "12").stdout)

    def test_the_priority_decides_the_severity(self):
        given = [codex_finding(summary=f"P{priority}", priority=priority) for priority in (0, 1, 2, 3, None)]
        saved = self.write(codex_artifact(*given, codex_finding(summary="No priority")))
        self.assertEqual([(f["priority"], f["severity"]) for f in saved["findings"]],
                         [(0, "blocking"), (1, "blocking"), (2, "suggestion"), (3, "suggestion"), (None, "suggestion"),
                          (None, "suggestion")])
        self.assertEqual(saved["verdict"], "fail")

    def test_what_is_no_priority_is_refused(self):
        for bad in (4, -1, True, False, 1.0, "1", [1]):
            with self.subTest(bad=bad):
                self.assertEqual(self.write(codex_artifact(codex_finding(priority=bad)), code=1),
                                 f"findings[0].priority: must be 0, 1, 2, 3, or null, got {bad!r}")

    def test_a_severity_beside_the_priority_is_refused(self):
        self.assertEqual(self.write(codex_artifact(codex_finding(priority=1, severity="blocking")), code=1),
                         "findings[0].severity: leave it out; it follows from the priority of a codex-review finding")

    def test_the_path_on_this_computer_that_the_prompt_asks_for_is_refused(self):
        self.assertEqual(self.write(codex_artifact(codex_finding(priority=2, file="/srv/copy/src/app.py")), code=1),
                         "findings[0].file: must be the path from the root of the repository, got '/srv/copy/src/app.py'")

    def test_only_a_priority_that_blocks_needs_a_failure_path(self):
        for priority, path in ((0, ""), (1, " \n"), (1, None)):
            with self.subTest(priority=priority, path=path):
                self.assertEqual(
                    self.write(codex_artifact(codex_finding(priority=priority, failure_path=path)), code=1),
                    f"findings[0].failure_path: required for priority {priority}; write the conditions and the code path that "
                    "lead to the failure, and leave the priority as the review gave it")
        saved = self.write(codex_artifact(codex_finding(priority=2, failure_path="")))
        self.assertEqual((saved["findings"][0]["severity"], saved["verdict"]), ("suggestion", "pass"))

    def test_the_other_skills_give_a_severity_and_no_priority(self):
        for priority in (1, None):
            with self.subTest(priority=priority):
                self.assertEqual(self.write(make_artifact(findings=[make_finding(priority=priority)]), code=1),
                                 "findings[0].priority: leave it out; only a codex-review finding has one")
        [saved] = self.write(make_artifact(findings=[make_finding(failure_path="")]))["findings"]
        self.assertEqual((saved["severity"], "priority" in saved), ("suggestion", False))
        self.assertNotIn("priority", self.earlier()[0])

    def test_a_finding_raised_again_keeps_its_number_when_its_priority_changes(self):
        self.write(codex_artifact(codex_finding(priority=2)))
        [found] = self.earlier()
        self.assertEqual((found["id"], found["priority"]), ("F1", 2))
        [again] = self.write(codex_artifact(codex_finding(priority=1), target_sha=SHA2))["findings"]
        self.assertEqual((again["id"], again["severity"]), ("F1", "blocking"))
        self.assertEqual([f["priority"] for f in self.earlier()], [1])

    def test_a_codex_review_run_goes_on_with_what_interrogate_saved(self):
        first = self.write(make_artifact(findings=[make_finding()]))
        later = without(codex_artifact(codex_finding(summary="Another", priority=1), target_sha=SHA2,
                                       review_mode="incremental", previous_sha=SHA1), "spec", "production_impact")
        self.assertIn("missing:\n  F1 Unhandled empty input", self.write(later, code=1))
        saved = self.write({**later, "past_findings": [make_past("F1")]})
        self.assertEqual([saved[key] for key in ("spec", "production_impact")],
                         [first[key] for key in ("spec", "production_impact")])
        self.assertEqual(([f["id"] for f in saved["findings"]], [f["id"] for f in saved["past_findings"]]),
                         (["F2"], ["F1"]))
        self.assertEqual([(f["id"], f["skill"]) for f in self.earlier()], [("F1", "interrogate"), ("F2", "codex-review")])


if __name__ == "__main__":
    unittest.main()
