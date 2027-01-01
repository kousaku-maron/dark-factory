"""What two commands of crazy-diamond save when they run at the same time, and what one does when it cannot get a lock.

orca/lib/tests/races.py runs the real scripts in an order that is the same in every run.
"""
import contextlib
import fcntl
import io
import json
import os
import sys
import time
import unittest
from unittest import mock

import test_crazy_diamond as base
from test_crazy_diamond import REPO, SCRIPTS, BotHome, comment, pr_node
from test_replies import ReplyHome, fixed
from test_verifier_questions import CRASH, SHA1, SPLIT, QuestionHome, question, record

import precheck
import replies
import standing_triage
import state as state_command
import state_files
import state_writer

sys.path.insert(0, os.path.join(base.HERE, "..", "..", "..", "lib", "tests"))
import races

KEY = f"{REPO}#1"
LONG_AGO = "2026-01-01T00:00:00+00:00"
PRECHECK = ("precheck.py",)
BEFORE_THE_LOCK_AND_THE_WRITE = ("state.lock", "stop.json")
CONFLICT = pr_node(1, mergeable="CONFLICTING")


def stop(message):
    return {"code": 12, "kind": "api", "message": message, "since": LONG_AGO, "reported": False}


class Race(BotHome):
    def race(self, first, file, second):
        """Runs second while first is about to write the file. Returns the CompletedProcess of each."""
        return races.race(self, *([os.path.join(SCRIPTS, c[0]), "--home", self.home, *c[1:]] if isinstance(c, tuple) else c
                                  for c in (first, file, second)), env=self.script_env())

    def save(self, name, data, *, minutes_old=0):
        path = self.write_json(os.path.join("state", "crazy-diamond", name), data)
        then = time.time() - minutes_old * 60
        os.utime(path, (then, then))

    def precheck_while(self, act, *, then="read_open", after=False):
        """(exit code, stdout) of a precheck in which act runs once, right before it reads GitHub or later the quota, or
        with after right after GitHub answered."""
        module, name = {"read_open": (precheck.pr_search, "read_open"),
                        "quota": (precheck.crazy_diamond, "resolve_worker_launch")}[then]
        real, todo, out = getattr(module, name), [act], io.StringIO()

        def slow(*args, **more):
            now = todo.pop() if todo and more.get("check_quota", True) else lambda: None
            if not after:
                now()
            found = real(*args, **more)
            if after:
                now()
            return found
        with mock.patch.object(module, name, slow), mock.patch.dict(os.environ, self.script_env()), \
                contextlib.redirect_stdout(out):
            return precheck.main(["--home", self.home]), out.getvalue()


class Stops(Race):
    def github_fails(self, why):
        self.write_fixture(dict(self.fx, fail={"exit": 1, "stderr": why}))

    def test_ack_stop_does_not_overwrite_the_next_stop(self):
        self.github_fails("the new stop")
        for before in BEFORE_THE_LOCK_AND_THE_WRITE:
            with self.subTest(before=before):
                self.save("stop.json", stop("the old stop"))
                self.race(("state.py", "ack-stop", LONG_AGO, "7"), before, PRECHECK)
                found = self.state_file("stop.json")
                self.assertIn("the new stop", found["message"])
                self.assertIs(found["reported"], False)

    def test_ack_stop_does_not_mark_a_stop_the_agent_has_not_read(self):
        self.save("stop.json", stop("the old stop"))
        self.github_fails("the new stop")
        self.assertEqual(self.precheck().returncode, 12)
        ack = self.run_script("state.py", "ack-stop", LONG_AGO, "7")  # the agent read and told the old stop
        found = self.state_file("stop.json")
        self.assertIn("the new stop", found["message"])
        self.assertIs(found["reported"], False)
        self.assertEqual((ack.returncode, ack.stdout, ack.stderr), (
            1, "", f"stop.json is about another stop, since {found['since']}: {found['message']}; nothing was "
                   "acknowledged\n"))
        self.assertEqual(self.run_script("state.py", "ack-stop", found["since"], "7").returncode, 0)
        told = self.state_file("stop.json")
        self.assertEqual(told, dict(found, reported=True, told={"item": 7, "at": told["told"]["at"]}))

    def test_a_precheck_that_stops_again_does_not_undo_ack_stop(self):
        self.github_fails("down")
        for before in BEFORE_THE_LOCK_AND_THE_WRITE:
            with self.subTest(before=before):
                self.edit_stop(reported=False)
                self.race(PRECHECK, before, ("state.py", "ack-stop", self.state_file("stop.json")["since"], "7"))
                self.assertIs(self.state_file("stop.json")["reported"], True)

    def edit_stop(self, **changes):
        self.precheck()
        self.edit_state("stop.json", lambda saved: saved.update(changes))

    def test_ack_stop_does_not_bring_back_a_stop_that_is_over(self):
        for before in BEFORE_THE_LOCK_AND_THE_WRITE:
            with self.subTest(before=before):
                self.save("stop.json", stop("over"))
                self.race(("state.py", "ack-stop", LONG_AGO, "7"), before, PRECHECK)
                self.assertIsNone(self.state_file("stop.json"))


class Events(Race):
    """An agent that starts late handles pending.json or processing.json while a precheck, for which the file is too old
    to wait for, replaces them."""

    def setUp(self):
        super().setUp()
        self.set_prs(CONFLICT, pr_node(2))
        self.assertEqual(self.precheck().returncode, 0)
        [self.event] = self.state_file("pending.json")["events"]
        self.set_prs(CONFLICT, pr_node(2, comments=[comment("C1")]))

    def age(self, name):
        self.save(name, self.state_file(name), minutes_old=90)

    def pending(self):
        return [e["kind"] for e in (self.state_file("pending.json") or {"events": []})["events"]]

    def test_a_precheck_does_not_take_away_what_is_claimed_while_it_writes(self):
        self.age("pending.json")
        _, claim = self.race(PRECHECK, "pending.json", ("state.py", "claim"))
        self.assertEqual([e["kind"] for e in json.loads(claim.stdout)["events"]], ["conflict", "comment"])
        self.assertIsNotNone(self.state_file("processing.json"))
        self.assertEqual(self.pending(), [])

    def test_an_event_that_is_routed_while_a_precheck_writes_is_not_pending_again(self):
        self.run_script("state.py", "claim")
        self.age("processing.json")
        _, route = self.race(PRECHECK, "processing.json", ("state.py", "route", self.event["key"]))
        queued = [e["kind"] for r in self.state_file("workers.json").values() for e in r["events"]]
        self.assertEqual(sorted([*self.pending(), *queued]), ["comment", "conflict"], route.stdout + route.stderr)

    def test_an_event_that_is_routed_while_a_precheck_reads_the_quota_is_not_pending_again(self):
        self.run_script("state.py", "claim")
        self.age("processing.json")
        route = ("state.py", "route", self.event["key"])
        self.assertEqual(self.precheck_while(lambda: self.run_script(*route), then="quota")[0], 1)
        self.assertIsNotNone(self.state_file("processing.json"))
        self.assertEqual(list(self.state_file("workers.json")), [KEY])
        self.assertEqual(self.pending(), ["comment"])

    def claim(self):
        self.assertEqual(self.run_script("state.py", "claim").returncode, 0)

    def test_a_precheck_leaves_the_events_of_an_agent_that_claims_while_it_reads(self):
        for then in ("read_open", "quota"):
            with self.subTest(then=then):
                self.setUp()
                self.age("pending.json")
                code, out = self.precheck_while(self.claim, then=then)
                self.assertEqual((code, out.split(":")[0]), (1, "busy"))
                self.assertEqual([e["kind"] for e in self.state_file("processing.json")["events"]], ["conflict"])
                self.assertEqual(self.pending(), ["comment"])
                self.assertEqual(self.run_script("state.py", "route", self.event["key"]).returncode, 0)
                self.finish()
                self.age("pending.json")
                self.assertEqual((self.precheck().returncode, self.pending()), (0, ["comment"]))

    def test_a_precheck_with_nothing_new_leaves_nothing_pending_when_an_agent_claims_while_it_reads(self):
        self.set_prs(CONFLICT, pr_node(2))
        self.age("pending.json")
        self.assertEqual(self.precheck_while(self.claim)[0], 1)
        self.assertIsNotNone(self.state_file("processing.json"))
        self.assertIsNone(self.state_file("pending.json"))

    def test_a_precheck_with_nothing_new_leaves_the_file_of_an_agent_that_starts_the_queued_worker(self):
        self.set_prs(CONFLICT, pr_node(2))
        self.route_all()
        self.assertEqual((self.precheck().returncode, self.pending()), (0, []))
        self.age("pending.json")

        def start():
            self.claim()
            self.assertEqual(self.run_script("state.py", "next").returncode, 0)
        self.assertEqual(self.precheck_while(start)[0], 1)
        self.assertIsNotNone(self.state_file("processing.json"))
        self.assertIsNone(self.state_file("pending.json"))

    def test_an_agent_that_took_long_does_not_delete_the_events_of_the_next_one(self):
        first = LONG_AGO
        self.edit_state("pending.json", lambda saved: saved.update(generated_at=first))
        self.claim()
        self.age("processing.json")
        self.assertEqual(self.precheck().returncode, 0)
        self.claim()
        late = self.run_script("state.py", "finish", first)
        self.assertEqual((late.returncode, late.stderr),
                         (1, "processing.json holds the events of another claim; nothing was deleted\n"))
        for ev in self.state_file("processing.json")["events"]:
            self.assertEqual(self.run_script("state.py", "route", ev["key"]).returncode, 0)
        self.finish()
        self.assertIsNone(self.state_file("processing.json"))
        self.assertEqual(self.run_script("state.py", "finish", first).returncode, 0)

    def test_a_claim_does_not_take_the_place_of_another(self):
        self.age("pending.json")
        self.precheck_while(self.claim)
        for _ in ("the agent works", "the agent is dead"):
            again = self.run_script("state.py", "claim")
            self.assertEqual((again.returncode, again.stdout, again.stderr),
                             (1, "", "processing.json holds the events of another claim; nothing was claimed\n"))
            self.assertEqual([e["kind"] for e in self.state_file("processing.json")["events"]], ["conflict"])
            self.assertEqual(self.pending(), ["comment"])
            self.age("processing.json")
        self.age("pending.json")
        self.assertEqual(self.precheck().returncode, 0)
        self.claim()
        self.assertEqual(sorted(e["kind"] for e in self.state_file("processing.json")["events"]), ["comment", "conflict"])

    def test_a_precheck_keeps_what_an_agent_routes(self):
        self.run_script("state.py", "claim")
        self.age("processing.json")
        self.race(("state.py", "route", self.event["key"]), "processing.json", PRECHECK)
        self.assertEqual(list(self.state_file("workers.json")), [KEY])
        self.assertEqual(self.pending(), ["comment"])
        self.assertIsNotNone(self.state_file("processing.json"))


class Workers(Race):
    def setUp(self):
        super().setUp()
        self.set_prs(CONFLICT, pr_node(2))
        self.precheck()
        self.route_all()

    def test_a_precheck_keeps_what_an_agent_starts(self):
        run = json.loads(self.run_script("state.py", "next").stdout)["run"]
        self.race(PRECHECK, "workers.json", ("state.py", "started", KEY, "--run", run, "--dispatch", "d", "--item", "3"))
        self.assertEqual([self.state_file("workers.json")[KEY][k] for k in ("state", "dispatch", "item")],
                         ["running", "d", 3])

    def test_a_hold_does_not_drop_the_hold_of_another_command(self):
        self.race(("state.py", "hold", REPO, "1", "--for", "1h"), "holds.json", ("state.py", "hold", REPO, "2", "--for", "1h"))
        self.assertEqual(list(self.state_file("holds.json")["holds"]), [f"{REPO} 1", f"{REPO} 2"])


class Records(QuestionHome, Race):
    def test_two_rounds_number_their_questions_apart(self):
        self.verify(SHA1, (CRASH, "blocking"), (SPLIT, "blocking"))

        def round(name, asked, fixed):
            path = self.write_json(name, {"questions": [question(asked)], "records": [record(fixed)]})
            return ("state.py", "record-round", "--repo", REPO, "--pr", "1", "--target-sha", SHA1, "--input-file", path)
        self.race(round("a.json", CRASH, SPLIT), "verifier-questions.jsonl", round("b.json", SPLIT, CRASH))
        self.assertEqual((sorted(self.states()), len(self.triage())), (["Q1", "Q2"], 4), "a question waits for the owner in both logs")


class Replies(ReplyHome, Race):
    def test_two_workers_keep_the_replies_of_each_other(self):
        def write(cid):
            path = self.write_json(f"{cid}.json", {"replies": [
                {"comment": cid, "thread": f"T{cid[1:]}", "findings": [fixed()]}]})
            return "replies.py", "write", "--repo", REPO, "--pr", "1", "--input-file", path
        self.race(write("C1"), "replies.json", write("C2"))
        self.assertEqual({r["comment"]: r["result"] for r in self.pr("list")}, {"C1": "post", "C2": "post"})
        self.assertEqual(len(self.posted()), 2)


class Waiting(QuestionHome):
    @contextlib.contextmanager
    def held(self, name):
        with open(os.path.join(self.state, name), "a", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def run_main(self, script, *args):
        """(exit code, stdout, stderr) of the script in this process, where it waits only a moment for a lock."""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(state_writer, "LOCK_SECONDS", 0.1), \
                mock.patch.object(state_writer, "REPLIES_LOCK_SECONDS", 0.1), \
                mock.patch.dict(os.environ, self.script_env()), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return script.main(["--home", self.home, *args]), out.getvalue(), err.getvalue()

    def saved(self):
        found = {}
        for name in os.listdir(self.state):
            with open(os.path.join(self.state, name), encoding="utf-8") as f:
                found[name] = f.read()
        return found

    def test_a_command_gives_up_when_the_lock_never_gets_free_and_writes_nothing(self):
        self.verify(SHA1, (CRASH, "blocking"))
        self.assertEqual(self.precheck().returncode, 0)
        self.save_old("pending.json")
        with open(os.path.join(self.state, "stop.json"), "w", encoding="utf-8") as f:
            json.dump(stop("x"), f)
        round_file = self.write_json("round.json", {"questions": [], "records": [record(CRASH)]})
        pr = ("--repo", REPO, "--pr", "1")
        with self.held("state.lock"):
            before = self.saved()
            for script, *args in (
                    (precheck,), (state_command, "claim"), (state_command, "route", "x"),
                    (state_command, "ack-event", "x"), (state_command, "next"),
                    (state_command, "started", KEY, "--run", "r", "--dispatch", "d"),
                    (state_command, "done", KEY, "--run", "r"), (state_command, "reset-rounds", KEY),
                    (state_command, "hold", REPO, "1", "--for", "1h"), (state_command, "release", REPO, "1"),
                    (state_command, "finish", "x"), (state_command, "ack-stop", LONG_AGO, "7"),
                    (state_command, "ack-columns", LONG_AGO, "7"), (state_command, "recheck-columns"),
                    (state_command, "record-round", *pr, "--target-sha", SHA1, "--input-file", round_file),
                    (state_command, "answer-question", *pr, "--question", "Q1", "--answer", "a")):
                with self.subTest(command=(script.__name__, *args)):
                    code, out, err = self.run_main(script, *args)
                    self.assertEqual(code, 1, err)
                    self.assertIn("another process holds", out if script is precheck else err)
            self.assertEqual(self.saved(), before)

    def save_old(self, name):
        then = time.time() - 90 * 60
        os.utime(os.path.join(self.state, name), (then, then))

    def test_replies_wait_for_their_own_lock_only(self):
        settle = ("settle", "--repo", REPO, "--pr", "1")
        with self.held("replies.lock"):
            code, _, err = self.run_main(replies, *settle)
            self.assertEqual(code, 1)
            self.assertIn("nothing was changed: another process holds", err)
            self.assertEqual(self.run_main(state_command, "hold", REPO, "1", "--for", "1h")[0], 0)
        with self.held("state.lock"):
            code, _, err = self.run_main(replies, *settle)
            self.assertEqual((code, err.split("\n")[0]), (2, f"{KEY} has no replies"))

    def test_a_command_that_saved_its_records_does_not_say_that_nothing_was_changed(self):
        self.verify(SHA1, (CRASH, "blocking"))
        path = self.write_json("round.json", {"questions": [], "records": [record(CRASH)]})
        with contextlib.ExitStack() as after, mock.patch.object(
                state_command.verifier_commands.triage_report, "publish_verification_triage",
                lambda *_: after.enter_context(self.held("state.lock"))):
            code, out, err = self.run_main(state_command, "record-round", "--repo", REPO, "--pr", "1", "--target-sha", SHA1,
                                           "--input-file", path)
        self.assertEqual((code, json.loads(out)["pr_artifact_published"]), (0, True))
        self.assertIn("warning: triage-reports.json stays as it is: another process holds", err)
        self.assertEqual(len(self.triage()), 1)

    def test_a_precheck_that_wrote_its_events_wakes_the_agent_though_no_report_can_be_published(self):
        self.verify(SHA1, (CRASH, "blocking"))
        with contextlib.ExitStack() as after:
            forget = standing_triage.forget

            def forget_later(*args):
                after.enter_context(self.held("state.lock"))
                forget(*args)
            with mock.patch.object(standing_triage, "forget", forget_later), mock.patch.object(
                    standing_triage, "publish", lambda *a, **k: (after.close(), standing_triage.FAILED)):
                code, _, err = self.run_main(precheck)
        self.assertEqual(code, 0, err)
        self.assertIsNotNone(self.state_file("pending.json"))

    def test_a_writer_is_of_no_use_after_its_lock(self):
        state = state_files.State(self.state)
        with state_writer.locked(state) as writer, state_writer.locked_replies(state) as replies_writer:
            pass
        for write in (lambda: writer.write_seen({}), writer.claim_pending, lambda: writer.append_triage([{}]),
                      lambda: replies_writer.write_replies({})):
            with self.assertRaisesRegex(RuntimeError, "written after the lock was released"):
                write()


if __name__ == "__main__":
    unittest.main()
