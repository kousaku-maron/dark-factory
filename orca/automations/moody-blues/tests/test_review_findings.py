"""Tests of the findings of codex-review: it needs nothing installed, a finding gets its severity from the word the review
gave it, and a run goes on with what earlier ones saved, also under another check or by an older version."""
import json
import unittest

from test_moody_blues import REPO, SHA1, SHA2, SHA3, make_artifact, make_finding, make_past, pr_node, without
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


def codex_finding(given, **overrides):
    """A finding to which codex-review gave this severity."""
    return {**without(make_finding(skill="codex-review", original_severity=given), "severity"), **overrides}


def codex_artifact(*findings, **overrides):
    return make_artifact(skills_run=["codex-review"], findings=list(findings), **overrides)


class Findings(ScriptCase):
    def write(self, artifact, code=0):
        if code == 0 and "codex-review" in artifact["skills_run"]:
            self.assert_run(self.run_script("state.py", "write-original", REPO, "12", artifact["target_sha"], "codex-review",
                                            stdin_text="{}"), 0)
        r = self.run_script("state.py", "write-artifact", stdin_text=json.dumps(artifact))
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r.stderr.strip() if code else json.loads(r.stdout)

    def earlier(self):
        return json.loads(self.run_script("state.py", "earlier-findings", REPO, "12").stdout)

    def test_the_word_of_the_review_decides_the_severity(self):
        saved = self.write(codex_artifact(*(codex_finding(given, summary=str(given))
                                            for given in ("P0", "P1", "P2", "P3", None))))
        self.assertEqual([f["severity"] for f in saved["findings"]],
                         ["blocking", "blocking", "suggestion", "suggestion", "suggestion"])
        self.assertEqual(saved["verdict"], "fail")

    def test_what_the_review_cannot_have_given_is_refused(self):
        for bad in ("p1", "P1 ", "[P1]", "P4", "", "blocking", "null", 1, True, ["P1"], {}):
            with self.subTest(bad=bad):
                self.assertEqual(self.write(codex_artifact(codex_finding(bad)), code=1),
                                 "findings[0].original_severity: must be P0 or P1 or P2 or P3 or null, exactly as the review "
                                 f"gave it, got {bad!r}")

    def test_no_word_must_be_said_and_not_left_out(self):
        self.assertEqual(self.write(codex_artifact(without(codex_finding(None), "original_severity")), code=1),
                         "findings[0].original_severity: required; null when the review gave none")

    def test_a_severity_beside_it_is_refused(self):
        both = codex_finding("P1", severity="blocking")
        for finding in (both, without(both, "original_severity")):
            with self.subTest(finding=finding):
                self.assertEqual(self.write(codex_artifact(finding), code=1),
                                 "findings[0].severity: leave it out; it follows from the original_severity of a "
                                 "codex-review finding")

    def test_priority_is_an_unknown_key(self):
        for finding in (codex_finding("P1", priority=1), make_finding(priority=1)):
            with self.subTest(skill=finding["skill"]):
                self.assertEqual(self.write(codex_artifact(finding), code=1), "findings[0]: unknown keys: priority")

    def test_the_path_on_this_computer_that_the_prompt_asks_for_is_refused(self):
        self.assertEqual(self.write(codex_artifact(codex_finding("P2", file="/srv/copy/src/app.py")), code=1),
                         "findings[0].file: must be the path from the root of the repository, got '/srv/copy/src/app.py'")

    NO_FAILURE_PATH = (
        "findings[0].failure_path: required, because this finding is saved as blocking; write the conditions and the code "
        "path that lead to the failure, and leave original_severity as the review gave it")

    def test_only_a_finding_that_blocks_needs_a_failure_path(self):
        for given, path in (("P0", ""), ("P1", " \n"), ("P1", None)):
            with self.subTest(given=given, path=path):
                self.assertEqual(self.write(codex_artifact(codex_finding(given, failure_path=path)), code=1),
                                 self.NO_FAILURE_PATH)
        saved = self.write(codex_artifact(codex_finding("P2", failure_path="")))
        self.assertEqual((saved["findings"][0]["severity"], saved["verdict"]), ("suggestion", "pass"))

    def test_a_pstack_skill_gives_the_severity_itself(self):
        for given in ("P1", None):
            with self.subTest(given=given):
                self.assertEqual(self.write(make_artifact(findings=[make_finding(original_severity=given)]), code=1),
                                 "findings[0].original_severity: leave it out; a finding of interrogate has a severity")
        [saved] = self.write(make_artifact(findings=[make_finding(failure_path="")]))["findings"]
        self.assertEqual(saved["severity"], "suggestion")

    def test_a_finding_raised_again_keeps_its_number_when_its_severity_changes(self):
        self.write(codex_artifact(codex_finding("P2")))
        [again] = self.write(codex_artifact(codex_finding("P1"), target_sha=SHA2))["findings"]
        self.assertEqual((again["id"], again["severity"]), ("F1", "blocking"))
        self.assertEqual([(f["id"], f["severity"]) for f in self.earlier()], [("F1", "blocking")])

    def test_a_finding_raised_again_without_a_word_keeps_the_severity_it_had_last(self):
        self.write(codex_artifact(codex_finding("P1", summary="One"), codex_finding("P2", summary="Two")))
        self.write(codex_artifact(codex_finding("P3", summary="One"), codex_finding("P0", summary="Two"),
                                  target_sha=SHA2))
        unproven = codex_artifact(codex_finding(None, summary="Two", failure_path=""), target_sha=SHA3)
        self.assertEqual(self.write(unproven, code=1).splitlines()[0], self.NO_FAILURE_PATH)
        saved = self.write(codex_artifact(*(codex_finding(None, summary=summary) for summary in ("One", "Two", "Three")),
                                          target_sha=SHA3))
        self.assertEqual([(f["id"], f["severity"]) for f in saved["findings"]],
                         [("F1", "suggestion"), ("F2", "blocking"), ("F3", "suggestion")])

    def test_the_severity_it_had_last_is_found_past_a_run_that_did_not_raise_it(self):
        self.write(codex_artifact(codex_finding("P1")))
        self.write(codex_artifact(target_sha=SHA2, past_findings=[make_past("F1")]))
        [again] = self.write(codex_artifact(codex_finding(None), target_sha=SHA3))["findings"]
        self.assertEqual((again["id"], again["severity"]), ("F1", "blocking"))

    def write_saved_artifact(self, *findings):
        """An artifact as an older version saved it, which wrote the number of the review as priority."""
        saved = {**codex_artifact(*findings), "base_sha": None, "created_at": "2026-12-01T00:00:00Z", "past_findings": []}
        self.write_saved(f"example-org__example-app__12__{SHA1}.json", json.dumps(saved))

    def test_an_artifact_with_priorities_is_still_read(self):
        old = [{"id": f"F{n}", **make_finding(skill="codex-review", summary=f"P{priority}", title=f"P{priority}",
                                              priority=priority, severity=severity)}
               for n, (priority, severity) in enumerate(((1, "blocking"), (2, "suggestion")), 1)]
        self.write_saved_artifact(*old)
        self.assertEqual([(f["id"], f["severity"], "priority" in f) for f in self.earlier()],
                         [("F1", "blocking", False), ("F2", "suggestion", False)])
        saved = self.write(codex_artifact(codex_finding("P2", summary="New"), codex_finding(None, summary="P1"),
                                          target_sha=SHA2, past_findings=[make_past("F2")]))
        self.assertEqual([(f["id"], f["severity"], "priority" in f) for f in saved["findings"]],
                         [("F3", "suggestion", False), ("F1", "blocking", False)])

    def test_a_saved_severity_that_is_none_is_not_taken_over(self):
        self.write_saved_artifact({"id": "F1", **make_finding(skill="codex-review", severity="high")})
        [again] = self.write(codex_artifact(codex_finding(None), target_sha=SHA2))["findings"]
        self.assertEqual((again["id"], again["severity"]), ("F1", "suggestion"))

    def test_a_codex_review_run_goes_on_with_what_interrogate_saved(self):
        first = self.write(make_artifact(findings=[make_finding()]))
        later = without(codex_artifact(codex_finding("P1", summary="Another"), target_sha=SHA2,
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
