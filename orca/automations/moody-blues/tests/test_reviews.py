"""Tests that a review is one folder under prompts/ and no code: what a folder must have, and a made-up review that a copy
of the automation gets only as a folder."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from test_moody_blues import AUTOMATION, REPO, SHA1, SHA2, make_artifact, make_finding, moody_blues, pr_node, without
from test_refusals import CONFIG, KEY, ScriptCase
from test_review_prompt import RULES, CopiedFolder
from yaml_subset import parse_yaml
import review_prompt
import reviews

FINDING_KEYS = ["id", "skill", "severity", "file", "line", "summary", "title", "situation", "impact", "cause",
                "proposed_fix", "failure_path", "decision_ids"]


class ShippedReviews(unittest.TestCase):
    def test_every_folder_loads_and_its_prompt_builds(self):
        self.assertIn("codex-review", reviews.names())
        for name in reviews.names():
            with self.subTest(name=name):
                self.assertEqual(reviews.load(name).name, name)
                self.assertIn(RULES, review_prompt.build(name))

    def test_the_example_config_has_every_check(self):
        with open(os.path.join(AUTOMATION, "config.example.yaml"), encoding="utf-8") as f:
            self.assertEqual(tuple(parse_yaml(f.read())["checks"]), moody_blues.CHECKS)

    def test_no_review_has_the_name_of_a_pstack_skill(self):
        self.assertEqual(set(reviews.names()) & set(moody_blues.PSTACK_CHECKS.values()), set())

    def test_a_check_is_on_without_a_config(self):
        self.assertTrue(any(moody_blues.DEFAULT_CHECKS.values()))


class BrokenFolders(CopiedFolder):
    def test_a_file_that_is_missing(self):
        for name in ("upstream.md", "upstream.json", "substitutions.json", "review.json", "LICENSE"):
            with self.subTest(name=name):
                path = os.path.join(self.folder, name)
                os.rename(path, path + ".gone")
                self.assertEqual(self.refused(name, reviews.load), "missing")
                os.rename(path + ".gone", path)
        self.assertEqual(reviews.load("codex-review", self.prompts), reviews.load("codex-review"))

    def test_a_review_json_of_another_shape(self):
        keys = "must be an object with exactly the keys settings_hint, worker_rules, severities, without_severity"
        whole = {"settings_hint": "h", "worker_rules": [], "severities": {}, "without_severity": "blocking"}
        for data in ([], {**whole, "note": "n"}, *(without(whole, key) for key in whole)):
            with self.subTest(data=data):
                self.write("review.json", json.dumps(data))
                self.assertEqual(self.refused("review.json", reviews.load), keys)
        self.write("review.json", "{")
        self.assertIn("invalid JSON: ", self.refused("review.json", reviews.load))
        self.write("review.json", json.dumps(whole))
        self.assertEqual(reviews.load("codex-review", self.prompts).severities, {})

    def test_a_value_of_review_json_that_is_wrong(self):
        severities = "severities must be an object with non-blank keys, and each value must be one of blocking, suggestion"
        for key, bad, problem in (
                *(("settings_hint", bad, "settings_hint must be a non-blank string") for bad in ("", " \n", None, 1)),
                *(("worker_rules", bad, "worker_rules must be a list of non-blank strings")
                  for bad in ("rule", None, [""], ["rule", 1])),
                *(("severities", bad, severities)
                  for bad in ([], None, {"": "blocking"}, {" ": "blocking"}, {"P0": "high"}, {"P0": None}, {"P0": []})),
                *(("without_severity", bad, "without_severity must be one of blocking, suggestion")
                  for bad in ("P0", "", None, []))):
            with self.subTest(key=key, bad=bad):
                self.write_review(**{key: bad})
                self.assertEqual(self.refused("review.json", reviews.load), problem)

    def test_a_folder_name_that_is_no_check(self):
        words = "the name of a review must be lowercase words joined by '-'"
        for name, problem in (("Codex", words), ("a_b", words), ("a--b", words), ("-a", words), ("a.b", words),
                              ("pstack-thermos",
                               "the name of a review must not start with pstack-, like the checks of pstack")):
            with self.subTest(name=name):
                folder = os.path.join(self.prompts, name)
                shutil.copytree(self.folder, folder)
                self.assertIn(name, reviews.names(self.prompts))
                with self.assertRaises(reviews.ReviewError) as ctx:
                    reviews.load(name, self.prompts)
                self.assertEqual(str(ctx.exception), f"{folder}: {problem}")


class AReviewAddedOnlyAsAFolder(ScriptCase):
    """The scripts are copied as they are. Only prompts/sample-review/ is new, and it differs from codex-review in all that
    a review can choose: its words for a severity, what no severity means, and no rule against subagents."""
    PROMPT = "Look for mistakes. End with JSON.\n"
    REVIEW = {"settings_hint": "見本のレビューです。", "worker_rules": [],
              "severities": {"HIGH": "blocking", "MEDIUM": "suggestion", "LOW": "suggestion"}, "without_severity": "blocking"}

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory(prefix="mb-copy.")
        self.addCleanup(tmp.cleanup)
        copy = os.path.join(tmp.name, "orca", "automations", "moody-blues")
        ignore = shutil.ignore_patterns("__pycache__", "tests")
        shutil.copytree(AUTOMATION, copy, ignore=ignore)
        os.symlink(os.path.join(AUTOMATION, "..", "..", "lib"), os.path.join(tmp.name, "orca", "lib"))
        self.scripts = os.path.join(copy, "scripts")
        folder = os.path.join(copy, "prompts", "sample-review")
        os.makedirs(folder)
        origin = {"sha256": hashlib.sha256(self.PROMPT.encode()).hexdigest()}
        for name, text in (("upstream.md", self.PROMPT), ("upstream.json", json.dumps(origin)), ("substitutions.json", "[]"),
                           ("review.json", json.dumps(self.REVIEW)), ("LICENSE", "Free\n")):
            with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
                f.write(text)

    def run_script(self, *args, **kwargs):
        return super().run_script(*args, scripts=self.scripts, **kwargs)

    def ok(self, *args, stdin_text=None):
        r = self.run_script("state.py", *args, stdin_text=stdin_text)
        self.assert_run(r, 0)
        return json.loads(r.stdout)

    def finding(self, given, **more):
        return {**without(make_finding(skill="sample-review", original_severity=given), "severity"), **more}

    def test_a_worker_gets_it_and_saves_its_findings(self):
        self.write_config(CONFIG + "checks:\n  sample_review: true\n")
        self.seed_seen()
        self.github(pr_node(1))
        found = self.run_script("precheck.py", "--agent", "claude", "--skills-home", self.skills_home.name)
        self.assert_run(found, 0)
        self.assertEqual(json.loads(found.stdout)["skills"], ["sample-review"])
        job = self.ok("next")
        self.assertEqual((job["key"], job["skills"]), (KEY, ["sample-review"]))

        artifact = make_artifact(pr_number=1, target_sha=job["head_sha"], skills_run=["sample-review"], findings=[
            self.finding(given, summary=str(given)) for given in ("HIGH", "MEDIUM", "LOW", None)])
        write = ("write-artifact", "--run", job["run"])
        self.assertIn("the original of sample-review is not saved for this head", self.run_script(
            "state.py", *write, stdin_text=json.dumps(artifact)).stderr)
        self.ok("write-original", REPO, "1", job["head_sha"], "sample-review", "--run", job["run"], stdin_text="[]")
        saved = self.ok(*write, stdin_text=json.dumps(artifact))
        self.assertEqual([f["severity"] for f in saved["findings"]], ["blocking", "suggestion", "suggestion", "blocking"])
        self.assertEqual([(f["id"], f["skill"], f["severity"]) for f in self.ok("earlier-findings", REPO, "1")],
                         [(f"F{n}", "sample-review", f["severity"]) for n, f in enumerate(saved["findings"], 1)])
        r = self.run_script("state.py", *write, stdin_text=json.dumps({**artifact, "findings": [self.finding("P1")]}))
        self.assert_run(r, 1, "", "findings[0].original_severity: must be HIGH or MEDIUM or LOW or null, exactly as the "
                                  "review gave it, got 'P1'\n")

    def test_it_is_off_until_a_config_turns_it_on(self):
        self.seed_seen()
        self.github(pr_node(1))
        r = self.run_script("precheck.py")
        self.assertEqual((r.returncode, json.loads(r.stdout)["checks"]["sample_review"], json.loads(r.stdout)["skills"]),
                         (0, False, ["codex-review"]))

    def test_a_check_without_a_folder_is_refused(self):
        self.write_config(CONFIG + "checks:\n  sample_review: true\n  no_such_review: true\n")
        r = self.run_script("precheck.py")
        self.assertEqual(r.returncode, 10)
        self.assertTrue(r.stdout.endswith("moody-blues.yaml: checks.no_such_review: unknown key\n"), r.stdout)

    def test_its_prompt_has_no_rule_that_only_codex_review_has(self):
        r = subprocess.run([sys.executable, os.path.join(self.scripts, "review_prompt.py"), "sample-review"],
                           capture_output=True, timeout=60)
        self.assertEqual((r.returncode, r.stderr), (0, b""))
        self.assertEqual(r.stdout.decode("utf-8"), self.PROMPT + RULES + (
            "- Write the `original_severity` of each finding exactly as the review gave it. `HIGH`: saved as `blocking`. "
            "`MEDIUM`, `LOW`: saved as `suggestion`. `null`, when the review gave none: saved as `blocking`.\n"))

    def test_a_saved_finding_has_the_same_keys_for_every_review_and_pstack_skill(self):
        skills = {"codex-review": {"original_severity": "P1"}, "sample-review": {"original_severity": None},
                  "interrogate": {"severity": "blocking"}}
        for review in ("codex-review", "sample-review"):
            self.ok("write-original", REPO, "12", SHA1, review, stdin_text="{}")
        saved = self.ok("write-artifact", stdin_text=json.dumps(make_artifact(skills_run=list(skills), findings=[
            {**without(make_finding(skill=skill), "severity"), **given} for skill, given in skills.items()])))
        with open(os.path.join(self.home, "state", "verifications", f"example-org__example-app__12__{SHA1}.json"),
                  encoding="utf-8") as f:
            self.assertEqual(json.load(f), saved)
        self.assertEqual([list(f) for f in saved["findings"]], [FINDING_KEYS] * 3)
        self.assertEqual([f["severity"] for f in saved["findings"]], ["blocking"] * 3)

    def test_only_the_original_that_is_missing_is_named(self):
        self.ok("write-original", REPO, "12", SHA1, "codex-review", stdin_text="{}")
        r = self.run_script("state.py", "write-artifact", stdin_text=json.dumps(make_artifact(
            skills_run=["codex-review", "sample-review", "thermos"])))
        self.assert_run(r, 1, "", "skills_run: the original of sample-review is not saved for this head; save the JSON the "
                                  f"review ended with first: state.py write-original {REPO} 12 {SHA1} sample-review\n")

    def test_the_path_on_this_computer_is_refused_for_it_too(self):
        r = self.run_script("state.py", "write-artifact", stdin_text=json.dumps(make_artifact(
            target_sha=SHA2, skills_run=["sample-review"], findings=[self.finding("LOW", file="/srv/copy/src/app.py")])))
        self.assert_run(r, 1, "", "findings[0].file: must be the path from the root of the repository, got "
                                  "'/srv/copy/src/app.py'\n")


if __name__ == "__main__":
    unittest.main()
