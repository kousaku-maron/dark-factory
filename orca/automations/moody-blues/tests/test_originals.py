"""Tests of the originals: the JSON each review ended with, saved byte for byte, which write-artifact needs to be there and
nothing reads."""
import json
import os
import unittest

from test_moody_blues import REPO, SHA1, SHA2, make_artifact, make_finding, moody_blues, without
from test_refusals import CONFIG, ScriptCase

NAME = f"example-org__example-app__12__{SHA1}__codex-review.json"


class Originals(ScriptCase):
    def path(self, name=NAME):
        return os.path.join(self.home, "state", "verification-originals", name)

    def write(self, data, *args, sha=SHA1, review="codex-review"):
        """write-original of these bytes, from a file."""
        given = os.path.join(self.home, "given.json")
        with open(given, "wb") as f:
            f.write(data)
        return self.run_script("state.py", "write-original", REPO, "12", sha, review, "--input-file", given, *args)

    def write_artifact(self, *args, **overrides):
        return self.run_script("state.py", "write-artifact", *args, stdin_text=json.dumps(make_artifact(**overrides)))

    def saved(self):
        with open(self.path(), "rb") as f:
            return f.read()

    def assert_nothing_saved(self):
        self.assertFalse(os.path.exists(os.path.dirname(self.path())))

    def test_it_is_saved_byte_for_byte(self):
        data = b'\r\n { "findings": [],\r\n\t"b": 1.50, "a": "\\u3042 \xe3\x81\x84", "a": 1e999 }  \n\n'
        self.assert_run(self.write(data), 0, json.dumps({"original": self.path()}, indent=2) + "\n", "")
        self.assertEqual(self.saved(), data)

    def test_it_is_read_from_stdin_and_named_like_the_artifact(self):
        text = '{"findings": []}\r\n'
        r = self.run_script("state.py", "write-original", REPO, "12", SHA1.upper(), "codex-review", stdin_text=text)
        self.assert_run(r, 0)
        self.assertEqual(self.saved(), text.encode())

    def test_only_json_is_saved(self):
        for data in (b"", b"No findings.", b'```json\n{"findings": []}\n```\n', b'{"findings": []} Done.', b"{'a': 1}",
                     b'{"a": NaN}', b"[Infinity]", b"-Infinity", b'"\xff"', b'\xef\xbb\xbf{}', '{"a": 1}'.encode("utf-16")):
            with self.subTest(data=data):
                r = self.write(data)
                self.assert_run(r, 1, "")
                self.assertTrue(r.stderr.startswith("invalid original JSON: "), r.stderr)
        self.assert_nothing_saved()

    def test_a_file_that_cannot_be_read(self):
        r = self.run_script("state.py", "write-original", REPO, "12", SHA1, "codex-review", "--input-file", self.path())
        self.assert_run(r, 1, "")
        self.assertIn("No such file", r.stderr)
        self.assert_nothing_saved()

    def test_what_it_belongs_to_must_be_a_review_of_a_pr_head(self):
        one_of = f"review: must be one of {', '.join(moody_blues.REVIEWS)}"
        for args, message in (
                ((REPO, "12", SHA1, "thermos"), f"{one_of}, got 'thermos'"),
                ((REPO, "12", SHA1, "nope"), f"{one_of}, got 'nope'"),
                ((REPO, "12", "../" + SHA1, "codex-review"),
                 f"target_sha: must be 7-64 hex characters, got '../{SHA1}'"),
                (("../x", "12", SHA1, "codex-review"),
                 "repo: must be OWNER/REPO without '.' or '..' segments, got '../x'"),
                ((REPO, "x", SHA1, "codex-review"), "invalid pr_number: 'x'")):
            with self.subTest(args=args):
                self.assert_run(self.run_script("state.py", "write-original", *args, stdin_text="{}"), 1, "", message + "\n")
        self.assert_nothing_saved()

    def test_a_link_in_its_place_is_refused(self):
        os.makedirs(os.path.dirname(self.path()))
        target = self.path("elsewhere.json")
        os.symlink(target, self.path())
        self.assert_run(self.write(b"{}"), 1, "", f"original path must not be a symlink: {NAME!r}\n")
        self.assertFalse(os.path.exists(target))

    def test_it_never_changes_once_it_is_saved(self):
        self.assert_run(self.write(b"[1]"), 0)
        self.assert_run(self.write(b"[2]"), 3, "", f"original already exists: {self.path()}\n")
        self.assertEqual(self.saved(), b"[1]")

    def test_a_run_that_is_not_the_worker_of_the_head_saves_nothing(self):
        self.write_state("workers.json", json.dumps({f"{REPO}#12": {
            "state": "running", "run": "now", "head_sha": SHA1, "base_sha": "b", "dispatch": None, "item": None}}))
        for run, sha in (("before", SHA1), ("now", SHA2)):
            with self.subTest(run=run, sha=sha):
                self.assert_run(self.write(b"{}", "--run", run, sha=sha), 1, "",
                                f"run {run} is not the worker of this head; nothing was saved\n")
        self.assert_nothing_saved()
        self.assert_run(self.write(b"{}", "--run", "now"), 0)

    def test_an_artifact_needs_the_original_of_each_review_it_ran(self):
        for skills in (["codex-review"], ["interrogate", "codex-review"]):
            with self.subTest(skills=skills):
                self.assert_run(self.write_artifact(skills_run=skills), 1, "", (
                    "skills_run: the original of codex-review is not saved for this head; save the JSON the review ended "
                    f"with first: state.py write-original {REPO} 12 {SHA1} codex-review\n"))
        self.assert_run(self.write(b"{}", sha=SHA2), 0)  # of another head
        self.assertEqual(self.write_artifact(skills_run=["codex-review"]).returncode, 1)
        self.assertFalse(os.path.exists(os.path.join(self.home, "state", "verifications")))
        self.assert_run(self.write(b'{"findings": []}'), 0)
        self.assert_run(self.write_artifact(skills_run=["codex-review"], findings=[]), 0)
        self.assertEqual(self.saved(), b'{"findings": []}')

    def test_a_run_without_a_review_needs_none(self):
        self.assert_run(self.write_artifact(skills_run=["interrogate", "blast-radius", "thermos"]), 0)
        self.assert_run(self.write_artifact(skills_run=[], checked=[], target_sha=SHA2, review_mode="incremental",
                                            previous_sha=SHA1), 0)
        self.assert_nothing_saved()

    def test_nothing_reads_what_is_in_it(self):
        self.write_config(CONFIG + "publish_pr_artifact: true\n")
        self.github()

        def outputs():
            finding = {**without(make_finding(skill="codex-review"), "severity"), "original_severity": "P1"}
            saved = self.write_artifact(skills_run=["codex-review"], findings=[finding],
                                        created_at="2026-12-01T00:00:00Z")
            self.assert_run(saved, 0)
            return [saved.stdout, *(self.run_script("state.py", *args).stdout for args in (
                ("show",), ("list-artifacts",), ("earlier-findings", REPO, "12"), ("show-artifact", REPO, "12", SHA1)))]

        self.assert_run(self.write(b"{}"), 0)
        expected = outputs()
        os.remove(os.path.join(self.home, "state", "verifications", f"example-org__example-app__12__{SHA1}.json"))
        with open(self.path(), "wb") as f:
            f.write(b"\xff garbage")
        self.assertEqual(outputs(), expected)
        self.assertNotIn("verification-originals", "".join(expected))


if __name__ == "__main__":
    unittest.main()
