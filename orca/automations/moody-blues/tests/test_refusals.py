"""What moody-blues refuses, with what it prints and exits with, and what it leaves alone when a file or gh fails.

Runs the real scripts against tests/fake_gh.py, or against a gh the test writes itself.
"""
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

import test_moody_blues
from test_moody_blues import (REPO, SCRIPTS, SHA1, SHA2, artifact_store, make_artifact, make_finding, model,
                              moody_blues, pr_node, status_ctx, without)
import artifact_fields
import state_files
import state_writer

KEY = f"{REPO}#1"
CONFIG = f"repositories:\n  - {REPO}\n"
INTERROGATE = "checks:\n  pstack_interrogate: true\n"  # a check that needs an installed skill
CONFIG_PATH = os.path.join("config", "automations", "moody-blues.yaml")


class ScriptCase(unittest.TestCase):
    """The home and the runners of PrecheckAndStateTests, without its tests."""
    write_config = test_moody_blues.PrecheckAndStateTests.write_config
    write_fixture = test_moody_blues.PrecheckAndStateTests.write_fixture
    seed_seen = test_moody_blues.PrecheckAndStateTests.seed_seen
    install_skill = test_moody_blues.PrecheckAndStateTests.install_skill
    run_script = test_moody_blues.PrecheckAndStateTests.run_script
    read_calls = test_moody_blues.PrecheckAndStateTests.read_calls

    def setUp(self):
        test_moody_blues.PrecheckAndStateTests.setUp(self)

    def github(self, *nodes, **more):
        self.write_fixture({"viewer": "alice", "repos": [REPO], "prs": list(nodes), **more})

    def write_gh(self, *lines):
        """Another gh than the fake one: a shell script that gets the lines."""
        path = os.path.join(self.bin, "gh")
        os.remove(path)
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(["#!/bin/sh", *lines, ""]))
        os.chmod(path, 0o755)

    def write_state(self, name, text):
        path = os.path.join(self.home, "state", "moody-blues", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def write_saved(self, name, text):
        path = os.path.join(self.home, "state", "verifications", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def state_files(self):
        return sorted(os.listdir(os.path.join(self.home, "state", "moody-blues")))

    def assert_run(self, r, code, stdout=None, stderr=None):
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        if stdout is not None:
            self.assertEqual(r.stdout, stdout)
        if stderr is not None:
            self.assertEqual(r.stderr, stderr)

    def assert_stops(self, code, kind, message, *args, **kwargs):
        """The precheck stops with this, prints it to both streams, and leaves it in stop.json."""
        line = f"stopped ({code} {kind}): {message}\n"
        self.assert_run(self.run_script("precheck.py", *args, **kwargs), code, line, line)
        with open(os.path.join(self.home, "state", "moody-blues", "stop.json"), encoding="utf-8") as f:
            stop = json.load(f)
        self.assertEqual(without(stop, "since"), {"code": code, "kind": kind, "message": message, "reported": False})


class ConfigRefusals(ScriptCase):
    def refused(self, text):
        self.write_config(text)
        r = self.run_script("precheck.py", "--dry-run")
        self.assertEqual(r.returncode, 10, r.stdout + r.stderr)
        return r.stdout.removeprefix(f"stopped (10 config): {os.path.join(self.home, CONFIG_PATH)}: ").strip()

    def test_every_problem_of_worker_models_is_named_at_once(self):
        got = self.refused(CONFIG + """worker_models:
  by_event: x
  default:
    codex: m
    claude:
      effort: ""
      speed: fast
    other:
      model: ""
      fallbacks: m
      min_remaining_percent: many
""")
        where = "worker_models.default"
        self.assertEqual(got.split("; "), [
            "worker_models.by_event: unknown key", "allowed keys are default",
            f"{where}.codex: must be a mapping with model and optional effort",
            f"{where}.claude.speed: unknown key",
            f"{where}.claude.model: missing",
            f"{where}.claude.effort: must be a non-empty string",
            f"{where}.other.model: must be a non-empty string",
            f"{where}.other.fallbacks: must be a non-empty list of model IDs",
            f"{where}.other.min_remaining_percent: must be an integer from 0 to 100",
        ])

    def test_worker_models_of_another_type(self):
        self.assertEqual(self.refused(CONFIG + "worker_models: x\n"), "worker_models: must be a mapping")
        self.assertEqual(self.refused(CONFIG + "worker_models:\n  default: x\n"),
                         "worker_models.default: must be a mapping")

    def test_a_setting_an_agent_cannot_have_is_refused(self):
        self.assertIn("worker_models.default.claude", self.refused(
            CONFIG + "worker_models:\n  default:\n    claude:\n      model: m\n      min_remaining_percent: 5\n"))

    def test_a_config_that_is_no_mapping_or_no_yaml(self):
        self.assertEqual(self.refused("- a\n"), "the top level must be a mapping")
        self.assertEqual(self.refused(CONFIG + "exclude: x\n"), "exclude: must be a mapping")
        self.assertNotEqual(self.refused("a: [\n"), "")

    def test_a_missing_config_says_where_it_belongs(self):
        path = os.path.join(self.home, CONFIG_PATH)
        os.remove(path)
        self.assert_stops(10, "config", f"{path} is missing; copy config.example.yaml there")

    def test_a_worker_model_that_cannot_be_resolved_stops_the_precheck(self):
        with open(os.path.join(self.home, "bot.json"), "w", encoding="utf-8") as f:
            f.write("{")
        r = self.run_script("precheck.py")
        self.assertEqual(r.returncode, 10, r.stdout + r.stderr)
        self.assertIn("bot.json", r.stdout)

    def test_state_and_artifacts_go_where_the_config_says_and_to_the_defaults_without_one(self):
        self.write_config(CONFIG + "state_dir: elsewhere/state\nartifacts_dir: elsewhere/saved\n")
        self.github()
        self.assertEqual(self.run_script("precheck.py").returncode, 1)
        self.assertEqual(self.run_script("state.py", "write-artifact", stdin_text=json.dumps(make_artifact())).returncode, 0)
        self.assertEqual(sorted(os.listdir(os.path.join(self.home, "elsewhere", "state"))), ["seen.json", "state.lock"])
        self.assertEqual(os.listdir(os.path.join(self.home, "elsewhere", "saved")),
                         [f"example-org__example-app__12__{SHA1}.json"])
        self.assertFalse(os.path.exists(os.path.join(self.home, "state")))
        os.remove(os.path.join(self.home, CONFIG_PATH))
        self.assert_run(self.run_script("state.py", "write-artifact", stdin_text=json.dumps(make_artifact())), 0, stderr="")
        self.assertEqual(os.listdir(os.path.join(self.home, "state", "verifications")),
                         [f"example-org__example-app__12__{SHA1}.json"])


class Arguments(ScriptCase):
    def test_state_refuses_arguments_it_does_not_know(self):
        started = "usage: state.py started <pr key> --run <run> --dispatch <id> [--item <N>]\n"
        done = "usage: state.py done <pr key> --run <run>\n"
        write = ("usage: state.py write-artifact [--run R] [--input-file PATH] [--review-mode MODE] "
                 "[--previous-sha SHA]\n")
        original = ("usage: state.py write-original <OWNER/REPO> <PR_NUMBER> <SHA> <review> [--run R] "
                    "[--input-file PATH]\n")
        listed = "usage: state.py list-artifacts [--repo OWNER/REPO] [--pr NUMBER]\n"
        shown = "usage: state.py show-artifact <OWNER/REPO> <PR_NUMBER> <SHA>\n"
        earlier = "usage: state.py earlier-findings <OWNER/REPO> <PR_NUMBER>\n"
        for args, usage in (
                (["started", KEY], started), (["started", KEY, "--run", "r"], started),
                (["started", KEY, "--run", "r", "--dispatch"], started),
                (["started", KEY, "--run", "r", "--dispatch", "d", "--item", "x"], started),
                (["started", KEY, "--run", "a", "--run", "b", "--dispatch", "d"], started),
                (["done", KEY], done), (["done", KEY, "--run", ""], done), (["done", KEY, "--run", "r", "--item", "1"], done),
                (["write-artifact", "--nope"], write), (["write-artifact", "--run", ""], write),
                (["write-artifact", "--run", "a", "--run", "b"], write), (["write-artifact", "--input-file"], write),
                (["write-artifact", "--review-mode"], write), (["write-artifact", "--previous-sha"], write),
                (["write-original", REPO, "1", SHA1], original), (["write-original", REPO, "1", SHA1, "--run", "r"], original),
                (["write-original", REPO, "1", SHA1, "codex-review", "--run", ""], original),
                (["write-original", REPO, "1", SHA1, "codex-review", "--review-mode", "full"], original),
                (["list-artifacts", "--repo"], listed), (["list-artifacts", "--pr", "0"], listed),
                (["list-artifacts", "x"], listed), (["list-artifacts", "--repo", "../x"], "invalid --repo: '../x'\n"),
                (["show-artifact", REPO, "1"], shown), (["earlier-findings", REPO, "0"], earlier),
                (["earlier-findings", "x", "1"], "invalid repo: 'x'\n")):
            with self.subTest(args=args):
                self.assert_run(self.run_script("state.py", *args), 2, "", usage)

    def test_state_without_a_command_it_knows_lists_them_all(self):
        for args in ((), ("nope",), ("next", "x"), ("show", "x"), ("ack-stop",)):
            r = self.run_script("state.py", *args)
            self.assert_run(r, 2, "")
            for command in ("next", "started", "done", "ack-stop", "unreported-stop", "ack-missing-skills",
                            "ack-outlook-unreadable", "show", "write-original", "write-artifact", "list-artifacts", "earlier-findings",
                            "show-artifact"):
                self.assertIn(f"state.py [--home DIR] {command}", r.stderr)

    def test_an_option_without_its_value(self):
        self.assert_run(self.run_script("state.py", "show", "--home"), 2, "", "--home needs a directory\n")
        self.assert_run(self.run_script("precheck.py", "--agent"), 2, "", "--agent needs an ID\n")
        self.assert_run(self.run_script("precheck.py", "--skills-home"), 2, "", "--skills-home needs a directory\n")
        self.assert_run(self.run_script("precheck.py", "x"), 2, "",
                        "usage: precheck.py [--home DIR] [--agent ID] [--skills-home DIR] [--dry-run]\n")

    def test_commands_with_nothing_to_do(self):
        for args, code, stdout, stderr in (
                (["next"], 1, "", "nothing pending\n"), (["ack-stop", "x", "7"], 0, "no stop to acknowledge\n", ""),
                (["ack-missing-skills", "7"], 0, "no missing skills to acknowledge\n", ""),
                (["ack-outlook-unreadable", "7"], 0, "crazy-diamond's outlook.json can be read again\n", ""),
                (["unreported-stop"], 1, "", ""), (["list-artifacts"], 0, "[]\n", "")):
            with self.subTest(args=args):
                self.assert_run(self.run_script("state.py", *args), code, stdout, stderr)

    def test_the_scripts_run_through_the_link_the_installer_makes(self):
        os.symlink(SCRIPTS, os.path.join(self.home, "scripts"))
        self.github(pr_node(1))
        env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ["PATH"], FAKE_GH_FIXTURE=self.fixture)
        for script, args, code in (("precheck.py", [], 1), ("state.py", ["show"], 0)):
            r = subprocess.run([sys.executable, f"scripts/{script}", *args], cwd=self.home, env=env, capture_output=True,
                               text=True, timeout=60)
            self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        self.assertEqual(json.loads(r.stdout)["seen"]["prs"], {KEY: SHA1})


class ArtifactRefusals(ScriptCase):
    def refused(self, artifact, *args):
        text = artifact if isinstance(artifact, str) else json.dumps(artifact)
        r = self.run_script("state.py", "write-artifact", *args, stdin_text=text)
        self.assert_run(r, 1, "")
        self.assertFalse(os.path.exists(os.path.join(self.home, "state", "verifications")))
        return r.stderr.strip()

    def test_what_is_no_artifact(self):
        self.assertEqual(self.refused("[]"), "artifact must be a JSON object")
        self.assertTrue(self.refused("{").startswith("invalid artifact JSON: "))
        self.assertTrue(self.refused("", "--input-file", os.path.join(self.home, "gone.json"))
                        .startswith("cannot read artifact input: "))

    def test_the_field_that_is_wrong_is_named(self):
        for field, value, message in (
                ("verdict", "maybe", "verdict: must be one of pass, fail, got 'maybe'"),
                ("skills_run", "interrogate", "skills_run: must be a non-empty list of valid skills"),
                ("schema_version", 2, "schema_version: must be 1, got 2"),
                ("pr_title", "a\nb", "pr_title: must be one line")):
            with self.subTest(field=field):
                self.assertEqual(self.refused(make_artifact(**{field: value})), message)
        skills = ", ".join((*moody_blues.REVIEWS, "interrogate", "blast-radius", "thermos"))
        for field, value, message in (
                ("skill", "nope", f"must be one of {skills}, got 'nope'"),
                ("file", "a\nb", "must be one line"), ("failure_path", 3, "must be a string or null"),
                ("line", 0, "must be a positive integer or null, got 0")):
            with self.subTest(finding=field):
                self.assertEqual(self.refused(make_artifact(findings=[make_finding(**{field: value})])),
                                 f"findings[0].{field}: {message}")

    def test_an_artifact_without_a_schema_version_gets_the_current_one(self):
        r = self.run_script("state.py", "write-artifact", stdin_text=json.dumps(without(make_artifact(), "schema_version")))
        self.assert_run(r, 0)
        self.assertEqual(json.loads(r.stdout)["schema_version"], 1)

    def test_show_artifact_refuses_a_link_and_what_is_no_pr(self):
        path = self.write_saved("elsewhere.json", "{}")
        name = f"example-org__example-app__12__{SHA1}.json"
        os.symlink(path, os.path.join(os.path.dirname(path), name))
        self.assert_run(self.run_script("state.py", "show-artifact", REPO, "12", SHA1), 1, "",
                        f"artifact path must not be a symlink: {name!r}\n")
        self.assert_run(self.run_script("state.py", "show-artifact", REPO, "x", SHA1), 1, "", "invalid pr_number: 'x'\n")
        os.makedirs(os.path.join(os.path.dirname(path), f"example-org__example-app__13__{SHA1}.json"))
        r = self.run_script("state.py", "show-artifact", REPO, "13", SHA1)
        self.assert_run(r, 1, "")
        self.assertTrue(r.stderr.startswith("cannot read artifact: "), r.stderr)

    def test_list_artifacts_filters_and_skips_what_is_no_artifact(self):
        for number, sha in ((12, SHA1), (13, SHA2)):
            r = self.run_script("state.py", "write-artifact",
                                stdin_text=json.dumps(make_artifact(pr_number=number, target_sha=sha)))
            self.assert_run(r, 0)
        self.write_saved(f"example-org__example-app__14__{SHA1}.json", "[]")

        def numbers(*args):
            r = self.run_script("state.py", "list-artifacts", *args)
            self.assert_run(r, 0, stderr="")
            return sorted(a["pr_number"] for a in json.loads(r.stdout))
        self.assertEqual(numbers(), [12, 13])
        self.assertEqual(numbers("--pr", "13"), [13])
        self.assertEqual(numbers("--repo", "example-org/other"), [])


class GitHubFailures(ScriptCase):
    def setUp(self):
        super().setUp()
        self.seed_seen()

    def test_gh_that_is_missing_or_cannot_run(self):
        tools = os.path.join(self.home, "tools")
        os.makedirs(tools)
        self.assert_stops(12, "api", "gh is not on PATH; install the GitHub CLI", extra_env={"PATH": tools})
        self.write_gh("exit 0")
        with open(os.path.join(self.bin, "gh"), "w", encoding="utf-8") as f:
            f.write("#!/nowhere/sh\n")
        r = self.run_script("precheck.py")
        self.assertEqual(r.returncode, 12)
        self.assertTrue(r.stdout.startswith("stopped (12 api): cannot run gh: "), r.stdout)

    def test_answers_the_precheck_cannot_use(self):
        for answer, code, kind, message in (
                ({"errors": [{"message": "boom"}]}, 12, "api", "GitHub GraphQL error: boom"),
                ({"data": {}}, 12, "api", "GitHub GraphQL response missing search object"),
                ({"errors": [{"type": "NOT_FOUND", "path": ["r0"]}], "data": {"r0": None}}, 10, "config",
                 f"repository not found or no access: {REPO}")):
            with self.subTest(message=message):
                self.github(fail={"exit": 0, "stdout": json.dumps(answer)})
                self.assert_stops(code, kind, message)
        self.github(fail={"exit": 1, "stderr": "one\nlast line\n"})
        self.assert_stops(12, "api", "gh exited 1: last line")

    def test_a_head_that_is_no_commit(self):
        self.github(pr_node(1, sha="zz"))
        self.assert_stops(12, "api", "target_sha: must be 7-64 hex characters, got 'zz'")

    def test_the_file_list_of_a_large_pr_that_cannot_be_read(self):
        """gh answers the search, and fails or answers nonsense for the files."""
        self.write_config(CONFIG + "path_globs:\n  - \"db/**\"\n")
        self.github(pr_node(1, files=["src/a.py"], files_total=150))
        fake = os.path.join(test_moody_blues.HERE, "fake_gh.py")
        files = f"{REPO}#1 files"
        for lines, code, kind, message in (
                (["exit 4"], 11, "auth", "gh is not logged in; run `gh auth login`"),
                (["echo 'HTTP 401: Bad credentials' >&2", "exit 1"], 11, "auth", "gh is not logged in; run `gh auth login`"),
                (["echo 'HTTP 502' >&2", "exit 1"], 12, "api", "gh exited 1: HTTP 502"),
                (["exit 1"], 12, "api", "gh exited 1: no output"),
                (["echo {"], 12, "api", f"invalid JSON from gh api for repos/{REPO}/pulls/1/files"),
                (["echo '{}'"], 12, "api", f"unexpected JSON shape from gh api for {files}")):
            with self.subTest(message=message, lines=lines):
                self.write_gh(f'case "$*" in *graphql*) exec "{sys.executable}" "{fake}" "$@" ;; esac', *lines)
                self.assert_stops(code, kind, message)

    def test_a_check_state_nobody_knows_is_not_green_and_a_pr_without_commits_has_no_checks(self):
        self.github(pr_node(1, contexts=[status_ctx("ci", "WEIRD")]), pr_node(2, has_commits=False))
        self.assertEqual(self.run_script("precheck.py").returncode, 1)
        heads = json.loads(self.run_script("state.py", "show").stdout)["heads"]["prs"]
        self.assertEqual(heads[KEY]["waiting"], "its checks are not green")
        self.assertEqual(heads[f"{REPO}#2"]["waiting"], "its checks still run")


class BrokenFiles(ScriptCase):
    def test_seen_json_of_another_shape(self):
        path = os.path.join(self.home, "state", "moody-blues", "seen.json")
        for text, message in (
                ("[]", "seen.json must be an object"), ('{"prs": {}}', "seen.json missing valid baseline_at"),
                ('{"baseline_at": "x", "prs": {"a": 1}}', "seen.json prs must be a mapping of PR key to head_sha")):
            with self.subTest(text=text):
                self.write_state("seen.json", text)
                self.assert_stops(10, "config", f"{path}: {message}")
        os.remove(path)
        os.makedirs(path)
        self.assert_stops(10, "config", f"{path}: cannot read: [Errno 21] Is a directory: '{path}'")

    def test_an_outlook_that_cannot_be_opened_says_why(self):
        self.write_config(CONFIG + "crazy_diamond_outlook: state/outlook.json\n")
        self.seed_seen()
        os.makedirs(os.path.join(self.home, "state", "outlook.json"))
        self.github()
        r = self.run_script("precheck.py")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("outlook.json cannot be read: it cannot be opened: Is a directory\n", r.stderr)

    def test_a_write_that_fails_leaves_the_old_file_and_no_other(self):
        path = self.write_state("workers.json", "{}\n")
        saved = os.path.join(self.home, "saved")
        artifact = make_artifact()
        name = artifact_store.artifact_filename(REPO, 12, SHA1)
        state = state_files.State.from_dir(os.path.dirname(path))
        with mock.patch("os.replace", side_effect=OSError("disk full")), state_writer.locked(state) as writer:
            with self.assertRaisesRegex(OSError, "disk full"):
                writer.write_workers({"a": 1})
            with self.assertRaisesRegex(OSError, "disk full"):
                writer.write_artifact(os.path.join(saved, name), artifact)
        self.assertEqual(self.state_files(), ["state.lock", "workers.json"])
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), "{}\n")
        self.assertEqual(os.listdir(saved), [])
        with state_writer.locked(state) as writer:
            writer.write_artifact(os.path.join(saved, name), artifact)
            self.assertEqual(os.listdir(saved), [name])
            with self.assertRaises(artifact_fields.ArtifactExistsError):
                writer.write_artifact(os.path.join(saved, name), artifact)


class Selection(ScriptCase):
    def test_skills_are_looked_up_under_home_when_nothing_names_another_folder(self):
        self.write_config(CONFIG + INTERROGATE)
        self.seed_seen()
        self.github(pr_node(1))
        r = self.run_script("precheck.py", "--agent", "claude", extra_env={"HOME": self.skills_home.name})
        self.assertEqual(json.loads(r.stdout)["missing_skills"]["skills"], ["interrogate"])
        os.remove(os.path.join(self.home, "state", "moody-blues", "pending.json"))
        self.install_skill(".claude/skills/interrogate/SKILL.md")
        r = self.run_script("precheck.py", "--agent", "claude", extra_env={"HOME": self.skills_home.name})
        self.assertEqual([pr["key"] for pr in json.loads(r.stdout)["prs"]], [KEY])

    def test_glob_corners(self):
        for path, pattern, matches in (
                # test-reads: nothing
                ("a/x/y/b.py", "a/**b.py", True), ("a/x/b.py", "a/*.py", False), ("a/b.py", "a/*.py", True),
                ("a[b.py", "a[b.py", True), ("ab.py", "a[b.py", False), ("a].py", "a[]].py", True),
                ("a^.py", "a[^b].py", True), ("ab.py", "a[^b].py", True), ("ac.py", "a[^b].py", False),
                ("a].py", "a[!]].py", False), ("a+b.py", "a+b.py", True)):
            with self.subTest(path=path, pattern=pattern):
                self.assertIs(model.path_matches_glob(path, pattern), matches)


if __name__ == "__main__":
    unittest.main()
