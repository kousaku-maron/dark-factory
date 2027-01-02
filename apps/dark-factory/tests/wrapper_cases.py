"""Tests for `dark-factory wrapper check|init|sync` with the built command and isolated homes."""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest

BUILT = os.environ["DARK_FACTORY_BUILT"]
OVERLAY_SRC = os.environ["PSTACK_OVERLAY_SRC"]


def write(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as file:
        file.write(text)
    os.chmod(path, mode)


def read(path):
    with open(path) as file:
        return file.read()


class Wrapper(unittest.TestCase):
    def setUp(self):
        self.folder = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        self.home = os.path.join(self.folder, "home")
        self.df_home = os.path.join(self.folder, "dark-factory")
        self.overlay = os.path.join(self.folder, "overlay")
        self.wrapper = os.path.join(self.folder, "wrap-my-app")
        os.makedirs(self.home, exist_ok=True)
        shutil.copytree(OVERLAY_SRC, self.overlay)
        self.env = {
            "HOME": self.home,
            "PATH": os.environ["PATH"],
            "DARK_FACTORY_HOME": self.df_home,
            "XDG_CONFIG_HOME": os.path.join(self.home, ".config"),
            "PSTACK_OUT_OF_TREE_DIR": self.overlay,
        }

    def run_cli(self, *args, cwd=None):
        return subprocess.run(
            [BUILT, *args],
            env=self.env,
            cwd=cwd or self.folder,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def snapshot(self, root):
        found = {}
        for folder, dirs, names in os.walk(root):
            dirs.sort()
            found[folder] = "dir"
            for name in sorted(names):
                path = os.path.join(folder, name)
                if os.path.islink(path):
                    found[path] = "link:" + os.readlink(path)
                else:
                    with open(path, "rb") as file:
                        found[path] = hashlib.sha256(file.read()).hexdigest()
        return found

    def init_wrapper(self, *extra):
        res = self.run_cli("wrapper", "init", self.wrapper, "my-app", "--json", *extra)
        self.assertEqual(res.returncode, 0, (res.stdout, res.stderr))
        return json.loads(res.stdout)

    def test_init_and_read_only_check_pass(self):
        data = self.init_wrapper()
        self.assertEqual(data["action"], "init")
        self.assertTrue(data["ok"])
        self.assertEqual(data["exit_code"], 0)
        self.assertEqual(data["target_repo"], "my-app")
        self.assertEqual(data["overlay_state"], "there")
        self.assertEqual(data["skipped"], [])
        self.assertEqual(data["problems"], [])

        before = self.snapshot(self.wrapper)
        chk = self.run_cli("wrapper", "check", self.wrapper)
        chk_json = self.run_cli("wrapper", "check", "--json", cwd=self.wrapper)
        self.assertEqual(self.snapshot(self.wrapper), before)
        self.assertEqual((chk.returncode, chk_json.returncode), (0, 0), (chk.stdout, chk_json.stdout))
        self.assertIn("No problem found.", chk.stdout)
        parsed = json.loads(chk_json.stdout)
        self.assertEqual(parsed["problems"], [])
        self.assertEqual(parsed["wrapper"], self.wrapper)
        kinds = {p["kind"] for p in parsed["parts"]}
        self.assertEqual(kinds, {"shim", "agents_block", "claude_bridge", "hook", "git_hooks", "playbook"})

    def test_detects_drift_and_sync_repairs(self):
        self.init_wrapper()
        # 1. Shim drift (local edit) -> sync without --force skips it; --force replaces it.
        shim = os.path.join(self.wrapper, "scripts", "guardrail-runner.sh")
        write(shim, "#!/usr/bin/env bash\necho custom\n", 0o755)
        # 2. Missing playbook symlink + wrong-target playbook symlink + stale broken symlink.
        pb_dir = os.path.join(self.wrapper, ".agents", "playbooks")
        pb_names = sorted(n for n in os.listdir(os.path.join(self.overlay, "playbooks")) if n.endswith(".md"))
        os.unlink(os.path.join(pb_dir, pb_names[0]))
        os.unlink(os.path.join(pb_dir, pb_names[1]))
        os.symlink(os.path.join(self.folder, "other.md"), os.path.join(pb_dir, pb_names[1]))
        write(os.path.join(self.folder, "other.md"), "other\n")
        os.symlink(os.path.join(self.folder, "gone.md"), os.path.join(pb_dir, "stale.md"))
        # 3. AGENTS.md managed block edited locally.
        agents = os.path.join(self.wrapper, "AGENTS.md")
        write(agents, read(agents).replace("Where work runs.", "Where work runs (edited)."))
        # 4. CLAUDE.md missing import.
        claude = os.path.join(self.wrapper, "CLAUDE.md")
        write(claude, "# broken bridge\n")
        # 5. Antigravity hook matcher missing invoke_subagent.
        agy_hook = os.path.join(self.wrapper, ".agents", "hooks.json")
        write(agy_hook, read(agy_hook).replace("|invoke_subagent", ""))
        # 6. git core.hooksPath pointing elsewhere.
        other_hooks = os.path.join(self.folder, "other-hooks")
        os.makedirs(other_hooks, exist_ok=True)
        subprocess.run(["git", "-C", self.wrapper, "config", "--local", "core.hooksPath", other_hooks], check=True)

        before = self.snapshot(self.wrapper)
        chk = self.run_cli("wrapper", "check", self.wrapper, "--json")
        self.assertEqual(chk.returncode, 1)
        self.assertEqual(self.snapshot(self.wrapper), before)
        data = json.loads(chk.stdout)
        problem_names = {p["name"] for p in data["problems"]}
        self.assertIn("shim_drifted", problem_names)
        self.assertIn("playbook_missing", problem_names)
        self.assertIn("playbook_wrong_target", problem_names)
        self.assertIn("playbook_broken", problem_names)
        self.assertIn("agents_block_edited", problem_names)
        self.assertIn("claude_bridge_invalid", problem_names)
        self.assertIn("hook_matcher_gap", problem_names)
        self.assertIn("git_hooks_wrong_target", problem_names)

        # Plain sync repairs safe items (playbooks), reports skipped items, and exits 1.
        sync = self.run_cli("wrapper", "sync", self.wrapper, "--json")
        self.assertEqual(sync.returncode, 1)
        sync_data = json.loads(sync.stdout)
        self.assertFalse(sync_data["ok"])
        self.assertGreater(len(sync_data["skipped"]), 0)
        self.assertTrue(os.path.islink(os.path.join(pb_dir, pb_names[0])))
        self.assertEqual(os.path.realpath(os.path.join(pb_dir, pb_names[1])), os.path.realpath(os.path.join(self.overlay, "playbooks", pb_names[1])))

        # Fix the manual-only items (CLAUDE.md, .agents/hooks.json, stale broken symlink), then sync --force repairs the rest.
        write(claude, "@AGENTS.md\n")
        write(agy_hook, read(os.path.join(self.overlay, "wrapper-template", ".agents", "hooks.json")))
        os.unlink(os.path.join(pb_dir, "stale.md"))

        forced = self.run_cli("wrapper", "sync", self.wrapper, "--force", "--json")
        self.assertEqual(forced.returncode, 0, forced.stdout)
        forced_data = json.loads(forced.stdout)
        self.assertTrue(forced_data["ok"])
        self.assertEqual(forced_data["skipped"], [])
        self.assertEqual(forced_data["problems"], [])

    def test_upstream_agents_update_syncs_without_force(self):
        self.init_wrapper()
        tmpl = os.path.join(self.overlay, "wrapper-template", "AGENTS.md")
        write(tmpl, read(tmpl).replace("Where work runs.", "Where work runs (v2)."))

        chk = self.run_cli("wrapper", "check", self.wrapper, "--json")
        self.assertEqual(chk.returncode, 1)
        names = [p["name"] for p in json.loads(chk.stdout)["problems"]]
        self.assertEqual(names, ["agents_block_outdated"])

        sync = self.run_cli("wrapper", "sync", self.wrapper, "--json")
        self.assertEqual(sync.returncode, 0, sync.stdout)
        data = json.loads(sync.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["problems"], [])
        self.assertIn("Where work runs (v2).", read(os.path.join(self.wrapper, "AGENTS.md")))

    def test_no_git_init_and_missing_overlay_and_marker(self):
        data = self.init_wrapper("--no-git-init")
        self.assertEqual(data["problems"], [])
        git_parts = [p for p in data["parts"] if p["kind"] == "git_hooks"]
        self.assertEqual(git_parts[0]["state"], "not_git")

        empty = os.path.join(self.folder, "not-a-wrapper")
        os.makedirs(empty, exist_ok=True)
        bad_marker = self.run_cli("wrapper", "check", empty, "--json")
        self.assertEqual(bad_marker.returncode, 1)
        self.assertEqual(json.loads(bad_marker.stdout)["problems"][0]["name"], "wrapper_marker_missing")

        missing_overlay_env = dict(self.env, PSTACK_OUT_OF_TREE_DIR=os.path.join(self.folder, "missing-overlay"))
        res = subprocess.run([BUILT, "wrapper", "check", self.wrapper, "--json"], env=missing_overlay_env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        self.assertEqual(res.returncode, 1)
        parsed = json.loads(res.stdout)
        self.assertEqual(parsed["overlay_state"], "missing")
        self.assertEqual(parsed["problems"][0]["name"], "overlay_missing")

        # Broken overlay symlink.
        broken = os.path.join(self.folder, "broken-overlay")
        os.symlink(os.path.join(self.folder, "no-such-dir"), broken)
        broken_env = dict(self.env, PSTACK_OUT_OF_TREE_DIR=broken)
        res_broken = subprocess.run([BUILT, "wrapper", "init", os.path.join(self.folder, "w2"), "my-app", "--json"], env=broken_env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        self.assertEqual(res_broken.returncode, 1)
        parsed_broken = json.loads(res_broken.stdout)
        self.assertEqual(parsed_broken["overlay_state"], "broken")
        self.assertEqual(parsed_broken["problems"][0]["name"], "overlay_link_broken")

    def test_bad_usage(self):
        for bad in (("wrapper",), ("wrapper", "wat"), ("wrapper", "check", "a", "b"), ("wrapper", "init", "only-one"), ("wrapper", "init", "w", "a/b")):
            self.assertEqual(self.run_cli(*bad).returncode, 2, bad)
