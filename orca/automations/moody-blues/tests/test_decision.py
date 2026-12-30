"""turns.decide on its own: facts in, answer out, and nothing else touched. What it decides in each situation is in
test_stack_order.py, through the real scripts.
"""
import os
import sys
import unittest

import decision_pairs
from decision_pairs import LIB, PURE_MODULES, SCRIPTS, impurities, shape_problems
from test_moody_blues import REPO
import turns

NOW = "2026-01-01T12:00:00+00:00"
SETTINGS = {"require_ci_green": True, "max_parallel_workers": 4}


def key(number):
    return f"{REPO}#{number}"


def pr(number, base="main", **more):
    return {"key": key(number), "repo": REPO, "number": number, "head_sha": f"{number}" * 7, "head_ref": f"feature/{number}",
            "base_ref": base, "ci": "green", "scope": "wanted", **more}


def facts(*prs, **more):
    return {"now": NOW, "settings": SETTINGS, "comparing": "open", "prs": list(prs), "complete": True, "seen": {},
            "heads": {}, "workers": {}, "outlook": None, "looked": None, "compared": [], "memory": None, **more}


def looked(**artifacts):
    return {"artifacts": {key(name[2:]): saved for name, saved in artifacts.items()}, "files": {}, "findings_saved_at": {}}


class Conversation(unittest.TestCase):
    def ask(self, known):
        answer = turns.decide(known)
        self.assertEqual(shape_problems(turns.Facts, known) + shape_problems(turns.Answer, answer), [])
        return answer

    def test_a_stack_of_two_from_the_first_question_to_the_start(self):
        known = facts(pr(1), pr(2, base="feature/1"))
        self.assertEqual(self.ask(known), {"do": "look", "findings_saved_at": [], "artifacts": [
            {"key": key(1), "files": False}, {"key": key(2), "files": False}]})
        known["looked"] = looked(pr1=False, pr2=False)
        self.assertEqual(self.ask(known), {"do": "compare", "key": key(1)})
        known["compared"] = [{"key": key(1), "needs_worker": "no earlier artifact", "maybe_decided": None}]
        standings = {key(1): "ready", key(2): "ready"}
        self.assertEqual(self.ask(known), {"do": "ask_memory", "idle": True, "standings": standings})
        known["memory"] = {"waits": None}
        moves = {"why": "it is verified first", "since": NOW}
        head = {"seen_at": NOW, "moves": moves, "maybe_decided": None}
        self.assertEqual(self.ask(known), {
            "do": "finish", "standings": standings, "forget_seen": [], "ready": 1, "free_slots": 4, "start": [key(1)],
            "tell_unreadable": False, "wake": True, "heads": {
                key(1): {**head, "head_sha": "1111111", "needs_worker": "no earlier artifact", "waiting": "ready: starts next"},
                key(2): {**head, "head_sha": "2222222", "needs_worker": None,
                         "waiting": f"stacked: waits for {key(1)} below it: it is verified first"}}})

    def test_a_pr_that_was_carried_over_lets_the_one_above_it_be_compared(self):
        carried = {"key": key(1), "needs_worker": None, "maybe_decided": None}
        known = facts(pr(1), pr(2, base="feature/1"), looked=looked(pr1=False, pr2=False), compared=[carried])
        self.assertEqual(self.ask(known), {"do": "compare", "key": key(2)})

    def test_it_asks_for_no_artifact_and_no_files_that_change_nothing(self):
        known = facts(pr(1, scope="excluded"), pr(2), pr(3, scope=None), pr(4, scope="unknown"),
                      pr(5, scope="unknown", ci="pending"), pr(6, scope="unwanted"),
                      seen={key(2): "2222222"}, workers={key(3): {"state": "running"}})
        self.assertEqual(self.ask(known)["artifacts"], [{"key": key(4), "files": True}, {"key": key(5), "files": False},
                                                        {"key": key(6), "files": False}])

    def test_the_memory_does_not_matter_without_a_pr_or_a_slot(self):
        done = self.ask(facts(pr(1, ci="failed"), looked=looked(pr1=False)))
        self.assertEqual((done["do"], done["wake"], done["standings"]), ("finish", False, {key(1): "ci_stops"}))
        needs_worker = {"key": key(1), "needs_worker": "x", "maybe_decided": None}
        full = self.ask(facts(pr(1), looked=looked(pr1=False), compared=[needs_worker], workers={key(9): {"state": "running"}},
                              settings={**SETTINGS, "max_parallel_workers": 1}))
        self.assertEqual((full["do"], full["wake"], full["ready"], full["free_slots"]), ("finish", False, 1, 0))

    def test_seen_forgets_a_head_that_moved_and_a_closed_pr_only_when_all_open_ones_are_known(self):
        seen = {key(8): "8888888", key(2): "2222222", key(1): "0000000"}
        for complete, forgotten in ((True, [key(1), key(8)]), (False, [key(1)])):
            with self.subTest(complete=complete):
                known = facts(pr(1), pr(2), seen=seen, complete=complete, comparing="off", looked=looked(pr1=False),
                              memory={"waits": "no memory"})
                self.assertEqual(self.ask(known)["forget_seen"], forgotten)


def source(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class Pure(unittest.TestCase):
    def test_the_module_and_what_it_imports_touch_nothing_outside(self):
        ours = [path for path in (sys.modules[name].__file__ for name in ("turns", *PURE_MODULES))
                if os.path.dirname(os.path.realpath(path)) in (SCRIPTS, LIB)]
        self.assertEqual([os.path.basename(path) for path in ours], ["turns.py", "pr_stack.py"])
        for path in ours:
            with self.subTest(path):
                self.assertEqual(impurities(source(path)), [])

    def test_each_way_out_is_found(self):
        whole = source(os.path.join(SCRIPTS, "turns.py"))
        for line in ("import os", "import time as datetime2", "import github", "from random import random",
                     "from datetime import date", "open('x')", "print('x')", "exec('1')", "eval('1')",
                     "datetime.datetime.now()", "clock = datetime.datetime.now", "datetime.date.today()", "module = datetime",
                     "def f(at): return at.astimezone()", "def f(at): return at.now()", "def f(): global READY",
                     "().__class__", "getattr(1, 'x')"):
            with self.subTest(line):
                self.assertNotEqual(impurities(f"{whole}\n{line}\n"), [])

    def test_a_call_that_touches_the_outside_is_stopped(self):
        with self.assertRaisesRegex(RuntimeError, "it touches the outside: open"):
            decision_pairs.sealed(open)(os.devnull)
        self.assertEqual(decision_pairs.sealed(len)([1]), 1)


class Shape(unittest.TestCase):
    def test_another_shape_is_found(self):
        self.assertEqual(shape_problems(turns.Facts, facts(pr(1))), [])
        without = facts()
        del without["memory"]
        for wrong in (without, facts(more=1), facts(prs=(pr(1),)), facts(pr("1")), facts(pr(True)), facts(pr(1, ci="red")),
                      facts(seen={1: "x"}), facts(memory={"waits": 0}), facts(outlook={"state": "read"}),
                      facts(workers={key(1): {"state": "running", "failures": 1}})):
            with self.subTest(wrong):
                self.assertEqual(len(shape_problems(turns.Facts, wrong)), 1)


if __name__ == "__main__":
    unittest.main()
