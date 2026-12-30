import datetime
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import worker_runs  # noqa: E402

NOW = datetime.datetime(2026, 1, 5, 12, tzinfo=datetime.timezone.utc)

# Stands in for the orca CLI: answers with the file, and notes each call.
ORCA = """#!{python}
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "calls"), "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
answer = json.load(open(os.path.join(here, "answers.json"))).get(sys.argv[sys.argv.index("--dispatch") + 1])
if isinstance(answer, str):
    print(answer)
elif answer is None:
    print(json.dumps({{"ok": False, "error": {{"code": "dispatch_not_found"}}}}))
    sys.exit(1)
else:
    print(json.dumps(answer))
"""


def ago(**delta):
    return (NOW - datetime.timedelta(**delta)).isoformat()


def record(**fields):
    return dict({"state": "running", "run": "r1", "dispatch": "ctx_1", "started_at": ago(minutes=30)}, **fields)


def shown(**result):
    return {"ok": True, "result": result}


class WorkerRuns(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bin = tmp.name
        path = mock.patch.dict(os.environ, {"PATH": self.bin})
        path.start()
        self.addCleanup(path.stop)

    def orca(self, **answers):
        with open(os.path.join(self.bin, "answers.json"), "w", encoding="utf-8") as f:
            json.dump(answers, f)
        script = os.path.join(self.bin, "orca")
        with open(script, "w", encoding="utf-8") as f:
            f.write(ORCA.format(python=sys.executable))
        os.chmod(script, 0o755)

    def calls(self):
        path = os.path.join(self.bin, "calls")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    def follow(self, rec, now=NOW):
        """The record and the reason after one precheck at now."""
        return worker_runs.check(rec, worker_runs.ask_orca([rec], now), now)

    def test_a_worker_at_work_keeps_its_record(self):
        self.orca(ctx_1=shown(state="ready", stage="running", liveness="live"))
        rec, lost = self.follow(record(started_at=ago(days=2)))
        self.assertEqual((lost, rec.get("ended_at"), rec["asked_at"]), (None, None, NOW.isoformat()))

    def test_six_hours_without_an_answer_count_from_the_first_missed_one(self):
        rec, lost = self.follow(record(started_at=ago(days=2), asked_at=ago(hours=7)))  # the computer slept
        self.assertEqual((lost, rec["silent_since"]), (None, NOW.isoformat()))
        self.assertIsNone(self.follow(rec, NOW + datetime.timedelta(hours=5, minutes=59))[1])
        self.assertIn("6 hours", self.follow(rec, NOW + datetime.timedelta(hours=6))[1])
        self.orca(ctx_1=shown(state="ready", liveness="live"))
        self.assertIsNone(self.follow(rec, NOW + datetime.timedelta(hours=6))[0]["silent_since"])

    def test_a_worker_an_agent_saw_end_without_a_report_is_lost_at_the_next_check(self):
        for dispatch in ("ctx_1", None):
            rec = worker_runs.without_report(record(dispatch=dispatch), NOW)
            self.assertIn("the worker ended", self.follow(rec, NOW + datetime.timedelta(seconds=1))[1])

    def test_an_end_an_agent_saw_after_the_check_began_waits_for_the_next_check(self):
        for seconds in (0, 1):  # 0: the times are whole seconds, so the same one does not tell which came first
            with self.subTest(seconds=seconds):
                rec = worker_runs.without_report(record(), NOW + datetime.timedelta(seconds=seconds))
                self.assertEqual(self.follow(rec), (rec, None))
                self.assertIn("the worker ended", self.follow(rec, NOW + datetime.timedelta(minutes=1))[1])

    def test_a_worker_that_reported_has_ended_although_its_terminal_lives(self):
        self.orca(ctx_1=shown(state="succeeded", stage="settled", liveness="live"))
        self.assertEqual(self.follow(record())[0]["ended_at"], NOW.isoformat())

    def test_a_worker_that_ended_is_lost_after_the_grace_for_its_report(self):
        ended = {"succeeded": shown(state="succeeded"), "failed": shown(state="failed"),
                 "abandoned": shown(state="abandoned"),
                 "settled": shown(state="ready", stage="settled"), "exited": shown(state="ready", liveness="exited"),
                 "unknown to Orca": None}
        for name, answer in ended.items():
            with self.subTest(name):
                self.orca(ctx_1=answer)
                rec, lost = self.follow(record())
                self.assertIsNone(lost)
                self.assertIsNone(self.follow(rec, NOW + datetime.timedelta(minutes=9))[1])
                self.assertIn("the worker ended", self.follow(rec, NOW + datetime.timedelta(minutes=10))[1])

    def test_a_worker_that_lives_after_orca_said_it_ended_keeps_its_record(self):
        ended = {"exited": shown(state="ready", liveness="exited"), "unknown to Orca": None}
        for name, answer in ended.items():
            for minutes in (5, 10, 60):  # 60: the computer was off
                with self.subTest(name, minutes=minutes):
                    self.orca(ctx_1=answer)
                    rec, _ = self.follow(record())
                    self.orca(ctx_1=shown(state="ready", liveness="live"))
                    rec, lost = self.follow(rec, NOW + datetime.timedelta(minutes=minutes))
                    self.assertEqual((rec["ended_at"], lost), (None, None))
                    self.assertIsNone(self.follow(rec, NOW + datetime.timedelta(minutes=minutes + 10))[1])

    def test_the_grace_counts_from_the_first_time_orca_said_the_worker_ended(self):
        self.orca(ctx_1=shown(state="ready", liveness="exited"))
        rec, lost = self.follow(record())
        for minute in range(1, 10):
            rec, lost = self.follow(rec, NOW + datetime.timedelta(minutes=minute))
            self.assertEqual((rec["ended_at"], lost), (NOW.isoformat(), None))
        self.assertIn("the worker ended", self.follow(rec, NOW + datetime.timedelta(minutes=10))[1])

    def test_the_grace_starts_again_for_a_worker_that_lived_in_between(self):
        rec = record()
        for minute, liveness in ((0, "exited"), (5, "live"), (10, "exited"), (19, "exited")):
            self.orca(ctx_1=shown(state="ready", liveness=liveness))
            rec, lost = self.follow(rec, NOW + datetime.timedelta(minutes=minute))
            self.assertIsNone(lost)
        self.assertIn("the worker ended", self.follow(rec, NOW + datetime.timedelta(minutes=20))[1])

    def test_an_end_that_orca_cannot_confirm_after_the_grace_waits_for_an_answer(self):
        self.orca(ctx_1=shown(state="ready", liveness="exited"))
        ended, _ = self.follow(record())
        at = NOW + datetime.timedelta(minutes=10)
        self.orca(ctx_1=shown(state="ready", liveness="unverifiable"))
        silent, lost = self.follow(ended, at)
        self.assertIsNone(lost)
        self.assertIsNone(self.follow(silent, at + datetime.timedelta(hours=5, minutes=59))[1])
        self.assertIn("6 hours", self.follow(silent, at + datetime.timedelta(hours=6))[1])
        self.orca(ctx_1=shown(state="ready", liveness="exited"))
        self.assertIn("the worker ended", self.follow(silent, at + datetime.timedelta(minutes=5))[1])

    def test_what_an_agent_saw_stands_although_orca_says_the_worker_lives(self):
        self.orca(ctx_1=shown(state="ready", liveness="live"))
        asked = record(asked_at=ago(minutes=6))
        answers = worker_runs.ask_orca([asked], NOW)  # the agent runs `done` between this question and the check
        self.assertEqual(answers, {"r1": "alive"})
        rec = worker_runs.without_report(asked, NOW)
        self.assertIn("the worker ended", worker_runs.check(rec, answers, NOW + datetime.timedelta(seconds=1))[1])
        self.assertIn("the worker ended", self.follow(rec, NOW + datetime.timedelta(minutes=5))[1])
        self.assertEqual(len(self.calls()), 1)

    def test_orca_is_asked_about_a_running_worker_every_five_minutes(self):
        self.orca(ctx_1=shown(state="ready"))
        self.follow(record(started_at=ago(minutes=4)))
        self.follow(record(dispatch=None, started_at=ago(minutes=4)))
        self.assertEqual(self.calls(), [])
        rec, _ = self.follow(record(started_at=ago(minutes=5)))
        self.follow(rec, NOW + datetime.timedelta(minutes=4))
        self.assertEqual(self.calls(), [["orchestration", "worker-show", "--dispatch", "ctx_1", "--json"]])
        self.follow(rec, NOW + datetime.timedelta(minutes=5))
        self.assertEqual(len(self.calls()), 2)

    def test_a_worker_orca_says_nothing_about_is_lost_after_six_hours(self):
        answers = {"no orca on PATH": None, "no JSON": "Orca is starting", "another error": {
            "ok": False, "error": {"code": "runtime_unavailable"}}, "no state": shown(), "a list": "[]",
            "cannot tell": shown(state="ready", liveness="unverifiable"),
            "failed, and cannot tell": shown(state="failed", stage="settled", liveness="unverifiable"),
            "failed but at work": shown(state="failed", stage="settled", liveness="live")}
        for name, answer in answers.items():
            with self.subTest(name):
                if answer:
                    self.orca(ctx_1=answer)
                rec, lost = self.follow(record(silent_since=ago(hours=5, minutes=59)))
                self.assertEqual((rec.get("ended_at"), lost), (None, None))
                self.assertIn("6 hours", self.follow(record(silent_since=ago(hours=6)))[1])

    def test_without_a_limit_a_worker_orca_says_nothing_about_counts_as_alive(self):
        rec, lost = worker_runs.check(record(silent_since=ago(days=3)), {"r1": None}, NOW, no_answer_limit=None)
        self.assertEqual((lost, rec["silent_since"]), (None, ago(days=3)))

    def test_a_worker_with_no_dispatch_is_lost_after_a_quarter_of_an_hour(self):
        self.assertIsNone(self.follow(record(dispatch=None, started_at=ago(minutes=14)))[1])
        self.assertIn("before it recorded a dispatch", self.follow(record(dispatch=None, started_at=ago(minutes=15)))[1])

    def test_the_time_for_orca_is_shared_and_the_record_asked_longest_ago_goes_first(self):
        self.orca(ctx_1=shown(state="ready"), ctx_2=shown(state="ready"))
        records = [record(asked_at=ago(minutes=6)), record(run="r2", dispatch="ctx_2", asked_at=ago(minutes=9))]
        with mock.patch.object(worker_runs, "ASK_SECONDS", 0):
            self.assertEqual(worker_runs.ask_orca(records, NOW), {})
        self.assertEqual(worker_runs.ask_orca(records, NOW), {"r1": "alive", "r2": "alive"})
        self.assertEqual([c[3] for c in self.calls()], ["ctx_2", "ctx_1"])


if __name__ == "__main__":
    unittest.main()
