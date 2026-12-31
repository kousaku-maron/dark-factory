"""Tests that moody-blues waits for the real crazy-diamond, that the two never wait for each other, and that only one of
the two starts a worker when both ask at the same moment.

Each bot runs its own scripts, its own fake gh, and its own fake orca, in a home of its own. Only the files that connect
them go across: crazy-diamond's outlook.json and moody-blues' artifacts."""
import concurrent.futures
import datetime
import importlib.util
import json
import os
import shutil
import sys
import time
import unittest

AUTOMATIONS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(AUTOMATIONS, "..", "lib", "tests"))
import fake_machine  # noqa: E402


def stack_order_tests(bot):
    """The bot's tests/test_stack_order.py. Both bots have one, so each gets a module name of its own."""
    tests = os.path.join(AUTOMATIONS, bot, "tests")
    sys.path.insert(0, tests)
    # test-reads: orca/automations/crazy-diamond/tests/ orca/automations/moody-blues/tests/
    spec = importlib.util.spec_from_file_location(bot.replace("-", "_") + "_stack_order",
                                                  os.path.join(tests, "test_stack_order.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


crazy, moody = stack_order_tests("crazy-diamond"), stack_order_tests("moody-blues")
key, sha = moody.key, moody.sha
NUMBERS = (1, 2, 3)


class BothBots(unittest.TestCase):
    """A stack of three. crazy-diamond has seen all of it clean, and moody-blues has verified nothing."""

    def setUp(self):
        self.crazy, self.moody = crazy.StackCase(), moody.TurnCase()
        for bot in (self.crazy, self.moody):
            self.addCleanup(bot.doCleanups)
            bot.setUp()
        self.shas = {n: sha(n) for n in NUMBERS}
        self.crazy.baseline(*self.crazy_prs())
        self.moody.write_outlook(None)
        os.symlink(os.path.join(self.crazy.state, "outlook.json"), os.path.join(self.moody.home, moody.OUTLOOK))

    def crazy_prs(self, **nodes):
        return crazy.stack(*NUMBERS, **{f"pr{n}": {"sha": self.shas[n], **nodes.get(f"pr{n}", {})} for n in NUMBERS})

    def crazy_tick(self, **nodes):
        shutil.copytree(os.path.join(self.moody.home, "state", "verifications"),
                        os.path.join(self.crazy.home, "state", "verifications"), dirs_exist_ok=True)
        return [int(k.split("#")[1]) for k in self.crazy.tick(*self.crazy_prs(**nodes))[0]]

    def moody_tick(self, **nodes):
        started = self.moody.tick(*moody.stack(*NUMBERS, **{f"pr{n}": {"sha": self.shas[n], **nodes.get(f"pr{n}", {})}
                                                            for n in NUMBERS}))
        self.assertNotIn("cannot be read", self.moody.stderr)
        return started

    def verify(self, number):
        self.moody.verify(number, int(self.shas[number][3:7]))

    def test_a_fix_of_the_bottom_pr_goes_up_before_the_next_pr_is_verified(self):
        self.assertEqual(self.moody_tick(), [1])
        self.verify(1)
        self.assertEqual(self.crazy_tick(pr1=crazy.CONFLICT), [1])
        self.assertEqual(self.moody_tick(), [])
        self.assertIn("crazy-diamond is on it: a worker runs on it", self.moody.waiting(2))

        self.shas = {n: sha(n, 2) for n in NUMBERS}
        self.assertEqual(self.moody_tick(), [1])
        self.verify(1)
        self.crazy.done(1, self.shas[1])
        self.assertEqual(self.moody_tick(), [])
        self.assertIn("crazy-diamond has not looked at its new head yet", self.moody.waiting(2))
        self.assertEqual(self.crazy_tick(), [])
        for number in (2, 3):
            self.assertEqual(self.moody_tick(), [number])
            self.verify(number)

    def test_findings_hold_the_pr_above_also_before_crazy_diamond_has_run_again(self):
        self.crazy.config(verifier_artifacts_dir="state/verifications")
        self.assertEqual(self.moody_tick(), [1])
        self.moody.verify(1, findings=[moody.make_finding()])
        self.assertEqual(self.moody_tick(), [])
        self.assertIn("crazy-diamond has not looked at its verification yet", self.moody.waiting(2))
        time.sleep(2)  # written_at has whole seconds, and moody-blues leaves one more
        self.assertEqual(self.crazy_tick(), [1])
        self.assertEqual(self.moody_tick(), [])
        self.assertIn("crazy-diamond is on it: a worker runs on it", self.moody.waiting(2))
        self.crazy.done(1, self.shas[1])  # it left the finding to the owner
        self.assertEqual(self.moody_tick(), [2])

    def test_a_held_pr_below_stops_neither_bot(self):
        os.makedirs(os.path.join(self.moody.home, "state", "verifications"), exist_ok=True)
        self.crazy_tick()
        r = self.crazy.run_script("state.py", "hold", moody.REPO, "1", "--for", "1h")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.crazy_tick(pr1=crazy.CONFLICT, pr2=crazy.CONFLICT), [2])
        self.assertEqual(self.moody_tick(), [1])
        self.verify(1)
        self.assertEqual(self.moody_tick(), [2])

    def test_a_hold_that_ends_without_another_crazy_diamond_precheck_stops_the_pr_above(self):
        for change_came in ("before the hold", "during the hold"):
            with self.subTest(change_came):
                self.setUp()
                self.assertEqual(self.moody_tick(), [1])
                self.verify(1)
                if change_came == "before the hold":
                    self.crazy.set_prs(*self.crazy_prs(pr1=crazy.CONFLICT))
                    self.assertEqual(self.crazy.precheck().returncode, 0)
                    self.crazy.route_all()
                r = self.crazy.run_script("state.py", "hold", moody.REPO, "1", "--for", "1h")
                self.assertEqual(r.returncode, 0, r.stderr)
                if change_came == "during the hold":
                    self.assertEqual(self.crazy_tick(pr1=crazy.CONFLICT), [])
                until = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=3)).replace(microsecond=0)
                self.crazy.edit_state(
                    "holds.json", lambda h: h["holds"][f"{moody.REPO} 1"].update(until=until.isoformat()))
                self.crazy.command()
                before = self.crazy.outlook()
                self.assertIsNone(before["prs"][key(1)]["work"])
                time.sleep(3)
                self.assertEqual(self.moody_tick(), [])
                self.assertIn("crazy-diamond takes it up from", self.moody.waiting(2))
                self.assertEqual(self.crazy.outlook(), before)
                self.assertEqual(self.crazy_tick(pr1=crazy.CONFLICT), [1])

    def test_a_fix_that_failed_is_verified_again_after_a_merge_of_the_base_branch(self):
        self.crazy.config(verifier_artifacts_dir="state/verifications", round_limits={"verifier": 1})
        finding = moody.make_finding()
        self.assertEqual(self.moody_tick(), [1])
        self.moody.verify(1, findings=[finding])
        self.assertEqual(self.crazy_tick(), [1])
        entry = {"schema_version": 1, "recorded_at": "2026-12-21T11:00:00+00:00", "repo": moody.REPO, "pr_number": 1,
                 "target_sha": sha(1), "artifact": "a.json", "severity": "blocking", "disposition": "fixed",
                 "fingerprint": moody.finding_fingerprint(finding), "actor": "worker", "reason": "fixed",
                 "commit_sha": sha(1, 2)}
        with open(os.path.join(self.crazy.state, "verifier-triage.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        self.shas[1] = sha(1, 2)
        self.crazy.done(1, self.shas[1])
        self.assertEqual(self.moody_tick(), [1])
        self.moody.verify(1, 2, findings=[finding])
        self.crazy_tick()

        self.shas[1] = sha(1, 3)
        base, same = "base1111111", moody.diff("src/file1.py")
        self.moody.gh.update(ancestors={sha(1, 3): [sha(1, 2)]},
                             diffs={f"{base}...{sha(1, 2)}": same, f"{base}...{sha(1, 3)}": same})
        self.crazy_tick()
        self.assertIn(1, self.moody_tick())
        self.assertIsNone(self.moody.artifact(1, 3))


class OneMachine(unittest.TestCase):
    """Both bots have a PR for a worker, and the machine has room."""

    def setUp(self):
        self.machine = fake_machine.FakeMachine(self, free=8)
        self.bots = crazy.StackCase(), moody.TurnCase()
        for bot in self.bots:
            self.addCleanup(bot.doCleanups)
            bot.setUp()
        crazy_diamond, moody_blues = self.bots
        crazy_diamond.baseline(*crazy.stack(1))
        crazy_diamond.set_prs(*crazy.stack(1, pr1=crazy.CONFLICT))
        self.assertEqual(crazy_diamond.precheck().returncode, 0)
        crazy_diamond.route_all()
        moody_blues.gh["prs"] = moody.stack(1)

    def ask_at_once(self):
        """The bots whose precheck wakes an agent, and the others."""
        with concurrent.futures.ThreadPoolExecutor() as pool:
            codes = list(pool.map(lambda bot: bot.precheck().returncode, self.bots))
        return ([bot for bot, code in zip(self.bots, codes) if code == 0],
                [bot for bot, code in zip(self.bots, codes) if code == 1])

    def test_when_both_ask_at_once_one_starts_a_worker_and_the_other_a_minute_later(self):
        [first], [second] = self.ask_at_once()
        self.assertEqual(len(first.start_all()), 1)
        self.assertEqual(second.precheck().returncode, 1)
        self.machine.later(60)
        self.assertEqual(second.precheck().returncode, 0)
        self.assertEqual(len(second.start_all()), 1)

    def test_an_agent_of_crazy_diamond_that_asks_in_the_turn_of_moody_blues_starts_its_worker_after_it(self):
        crazy_diamond, moody_blues = self.bots
        self.assertEqual(moody_blues.precheck().returncode, 0)
        with concurrent.futures.ThreadPoolExecutor() as pool:
            asked = pool.submit(crazy_diamond.start_all)
            time.sleep(3)  # so that it asks before moody-blues starts its worker
            self.assertEqual(crazy_diamond.workers()[key(1)]["state"], "queued")
            self.assertEqual(len(moody_blues.start_all()), 1)
            self.assertEqual(crazy_diamond.workers()[key(1)]["state"], "queued")
            self.machine.later(60)
            self.assertEqual(len(asked.result()), 1)

    def test_a_bot_that_asks_and_starts_none_stops_the_other_for_two_minutes_at_most(self):
        for first, second in ((0, 1), (1, 0)):
            with self.subTest(first=("crazy-diamond", "moody-blues")[first]):
                self.setUp()
                self.asks_and_starts_none(self.bots[first], self.bots[second])

    def asks_and_starts_none(self, first, second):
        self.assertEqual(first.precheck().returncode, 0)
        self.assertEqual(second.precheck().returncode, 1)
        self.machine.later(80)  # not 119: the clock of this machine goes on as well
        self.assertEqual(second.precheck().returncode, 1)
        self.machine.later(40)
        self.assertEqual(second.precheck().returncode, 0)
        self.assertEqual(len(second.start_all()), 1)


if __name__ == "__main__":
    unittest.main()
