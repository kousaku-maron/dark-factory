"""Tests of two saves of Bot Config that overlap. Each save is its own process, as when the panel starts it, and
races.py runs the two in an order that is the same in every run.
"""
from __future__ import annotations

import contextlib
import fcntl
import io
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import bot_config_api  # noqa: E402
import bot_config_files  # noqa: E402
import races  # noqa: E402
from test_bot_config_api import (  # noqa: E402
    CRAZY_DIAMOND_SAMPLE, SCRIPT, BotConfigApiFixtureTest, _read, _sha256_file, _write)
from yaml_subset import parse_yaml  # noqa: E402

SERVER = {"kind": "global_worker_models"}
BOT = {"kind": "bot_worker_models", "botDir": "alpha"}
MODELS = {"kind": "automation_worker_models", "botDir": "alpha", "automation": "crazy-diamond"}
SETTINGS = {"kind": "automation_settings", "botDir": "alpha", "automation": "crazy-diamond"}


def _agents(**models: str) -> dict:
    return {"agents": {agent: {"model": model} for agent, model in models.items()}}


class OverlappingSavesTest(BotConfigApiFixtureTest):
    def setUp(self) -> None:
        super().setUp()
        self.bots_root = os.path.realpath(self.bots_root)
        self.make_bot("alpha")
        config = os.path.join(self.bots_root, "alpha", "config")
        self.server_path = os.path.join(self.bots_root, "_orca", "worker-models.yaml")
        self.bot_path = os.path.join(config, "worker-models.yaml")
        self.automation_path = os.path.join(config, "automations", "crazy-diamond.yaml")
        self.env = {**os.environ, "HOME": self.fake_home}

    def command(self, path: str, payload: dict) -> list:
        """A save that starts from the file as it is now."""
        seen = {"expectedSha256": _sha256_file(path) if os.path.exists(path) else None}
        return [SCRIPT, "save", "--bots-root", self.bots_root, "--skip-catalog",
                {"stdin": json.dumps({**payload, **seen})}]

    def overlap(self, path: str, first: dict, second: dict) -> list[dict]:
        ended = races.race(self, self.command(path, first), os.path.basename(path), self.command(path, second),
                           env=self.env)
        return [json.loads(process.stdout) for process in ended]

    def save(self, path: str, payload: dict) -> dict:
        *args, more = self.command(path, payload)
        return json.loads(self.run_cli(*args[1:], stdin_text=more["stdin"]).stdout)

    def assert_second_must_read_again(self, path: str, answers: list[dict]) -> None:
        first, second = answers
        self.assertTrue(first["ok"], first)
        self.assertEqual((second["ok"], second.get("code")), (False, "conflict"))
        self.assertEqual(second["currentSha256"], _sha256_file(path) if os.path.exists(path) else None)

    def test_worker_models_of_the_server_and_of_a_bot(self) -> None:
        for target, path in ((SERVER, self.server_path), (BOT, self.bot_path)):
            for name, second in (("another agent", _agents(claude="old", codex="new-2")),
                                 ("the same agent", _agents(claude="new-2"))):
                with self.subTest(target=target["kind"], second=name):
                    _write(path, "claude:\n  model: old\n")
                    answers = self.overlap(path, {"target": target, **_agents(claude="new-1")},
                                           {"target": target, **second})
                    self.assertEqual(parse_yaml(_read(path)), {"claude": {"model": "new-1"}})
                    self.assert_second_must_read_again(path, answers)

    def test_settings_of_an_automation(self) -> None:
        first = {"target": SETTINGS, "patch": {"max_parallel_workers": 3}}
        for name, second in (
            ("another setting", {"target": SETTINGS, "patch": {"actions.comment": "ignore"}}),
            ("the same setting", {"target": SETTINGS, "patch": {"max_parallel_workers": 4}}),
            ("its worker models", {"target": MODELS, "workerModels": {"default": {"claude": {"model": "m"}}}}),
        ):
            with self.subTest(second=name):
                _write(self.automation_path, CRAZY_DIAMOND_SAMPLE)
                answers = self.overlap(self.automation_path, first, second)
                self.assertEqual(
                    _read(self.automation_path),
                    CRAZY_DIAMOND_SAMPLE.replace("max_parallel_workers: 2", "max_parallel_workers: 3"),
                )
                self.assert_second_must_read_again(self.automation_path, answers)

    def test_a_file_that_one_save_creates_or_deletes(self) -> None:
        delete = {"target": BOT, "agents": {}, "deleteWhenEmpty": True}
        write = {"target": BOT, **_agents(claude="new")}
        for name, before, first, second, after in (
            ("both create it", None, write, {"target": BOT, **_agents(codex="new")}, "claude:\n  model: new\n"),
            ("deleted, then written", "claude:\n  model: old\n", delete, write, None),
            ("written, then deleted", "claude:\n  model: old\n", write, delete, "claude:\n  model: new\n"),
            ("both delete it", "claude:\n  model: old\n", delete, delete, None),
        ):
            with self.subTest(name):
                if before is None:
                    self.assertFalse(os.path.exists(self.bot_path))
                else:
                    _write(self.bot_path, before)
                answers = self.overlap(self.bot_path, first, second)
                self.assertEqual(_read(self.bot_path) if os.path.exists(self.bot_path) else None, after)
                self.assert_second_must_read_again(self.bot_path, answers)

    def test_saving_again_after_the_conflict_keeps_both_changes(self) -> None:
        _write(self.automation_path, CRAZY_DIAMOND_SAMPLE)
        second = {"target": SETTINGS, "patch": {"actions.comment": "ignore"}}
        first = {"target": SETTINGS, "patch": {"max_parallel_workers": 3}}
        self.assert_second_must_read_again(
            self.automation_path, self.overlap(self.automation_path, first, second))
        self.assertTrue(self.save(self.automation_path, second)["ok"])
        saved = parse_yaml(_read(self.automation_path))
        self.assertEqual((saved["max_parallel_workers"], saved["actions"]["comment"]), ("3", "ignore"))

    def test_a_save_that_was_killed_blocks_no_later_save(self) -> None:
        _write(self.server_path, "claude:\n  model: old\n")
        payload = {"target": SERVER, **_agents(claude="new")}
        env = {**self.env, "PAUSE_DIR": self.root, "PAUSE_AT": os.path.basename(self.server_path)}
        killed = races.start(self, self.command(self.server_path, payload), env)
        self.assertTrue(races.until(self, killed, os.path.join(self.root, "paused")))
        killed.kill()
        killed.wait()
        self.assertEqual(_read(self.server_path), "claude:\n  model: old\n")
        self.assertTrue(self.save(self.server_path, payload)["ok"])
        self.assertEqual(_read(self.server_path), "claude:\n  model: new\n")

    def test_a_save_gives_up_when_another_one_hangs(self) -> None:
        folder = os.open(self.bots_root, os.O_RDONLY)
        self.addCleanup(os.close, folder)
        fcntl.flock(folder, fcntl.LOCK_EX)
        payload = os.path.join(self.root, "payload.json")
        _write(payload, json.dumps({"target": SERVER, "expectedSha256": None, **_agents(claude="new")}))
        out = io.StringIO()
        with mock.patch.object(bot_config_files, "LOCK_WAIT_SECONDS", 0), contextlib.redirect_stdout(out):
            code = bot_config_api.main(
                ["save", "--bots-root", self.bots_root, "--skip-catalog", "--payload-file", payload])
        self.assertEqual((code, json.loads(out.getvalue())["code"]), (1, "busy"))
        self.assertFalse(os.path.exists(self.server_path))


if __name__ == "__main__":
    unittest.main()
