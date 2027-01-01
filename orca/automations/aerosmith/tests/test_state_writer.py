"""What two commands of aerosmith save when they run at the same time, and what one does when it cannot get the lock.

orca/lib/tests/races.py runs the real scripts in an order that is the same in every run.
"""
import contextlib
import datetime
import fcntl
import io
import json
import os
import sys
import time
import unittest
from unittest import mock

from test_aerosmith import HERE, SCRIPTS, A, D, E, BotHome, base_config, body, issue, key, pr, row

sys.path.insert(0, SCRIPTS)
import notion_codex_adapter  # noqa: E402
import notion_source  # noqa: E402
import precheck  # noqa: E402
import state as state_command  # noqa: E402
import state_files  # noqa: E402
import state_writer  # noqa: E402

sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "lib", "tests"))
import races  # noqa: E402

LONG_AGO = "2026-01-01T00:00:00+00:00"
PR = pr(11)
PRECHECK = ("precheck.py",)
BEFORE_THE_LOCK_AND_THE_WRITE = ("state.lock", "stop.json")


def stop(message):
    return {"code": 13, "kind": "adapter", "message": message, "since": LONG_AGO, "reported": False}


class Race(BotHome):
    def race(self, first, file, second):
        """Runs second while first is about to write the file. Returns the CompletedProcess of each."""
        return races.race(self, *([os.path.join(SCRIPTS, c[0]), "--home", self.home, *c[1:]] if isinstance(c, tuple) else c
                                  for c in (first, file, second)), env=self.env())

    def save(self, name, data, *, minutes_old=0):
        path = os.path.join(self.state, f"{name}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        then = time.time() - minutes_old * 60
        os.utime(path, (then, then))

    def read(self, name):
        return self.state_file(f"{name}.json")

    def age(self, name):
        self.save(name, self.read(name), minutes_old=90)

    def main(self, script, *args, stdin=""):
        """(exit code, stdout, stderr) of the script in this process."""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, self.env()), mock.patch.object(sys, "stdin", io.StringIO(stdin)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return script.main(["--home", self.home, *args]), out.getvalue(), err.getvalue()

    def precheck_while(self, act, *args):
        """main(precheck), where act runs after the precheck read state.json, while it reads Notion and GitHub."""
        read_changed = notion_source.read_changed

        def slowly(*a):
            act()
            return read_changed(*a)
        with mock.patch.object(notion_source, "read_changed", slowly):
            return self.main(precheck, *args)

    def assert_busy(self, ended):
        code, out, _ = ended
        self.assertEqual((code, out.split(":")[0]), (1, "busy"), ended)


class Tickets(Race):
    """What an agent records in state.json while another command reads Notion or GitHub."""

    def setUp(self):
        super().setUp()
        self.write_fixture(dict(self.fx, rows=[row(A), row(D)]))
        self.assertEqual(self.precheck().returncode, 0)
        self.agent_run()

    def test_a_precheck_does_not_undo_the_report_of_a_worker(self):
        bundle = self.start()["bundle"]
        self.assert_busy(self.precheck_while(lambda: self.report(bundle, pr=PR, handled=[body(A)])))
        found = self.ledger()
        self.assertEqual((found["bundles"][bundle]["state"], found["bundles"][bundle]["pr"]["url"]), ("pr_open", PR))
        self.assertEqual(found["tasks"][body(A)]["state"], "in_pr")

    def test_a_precheck_does_not_queue_a_bundle_again_whose_worker_started_meanwhile(self):
        self.assert_busy(self.precheck_while(self.start))
        self.assertEqual({b["state"]: b["dispatch"] for b in self.ledger()["bundles"].values()},
                         {"running": f"dispatch-{A}-b1", "queued": None})

    def test_what_a_precheck_did_not_save_is_told_by_the_next_one(self):
        bundle = self.start()["bundle"]
        self.edit_rows(**{A: {"status": "In review"}})
        self.write_fixture(dict(self.fx, rows=[*self.fx["rows"], row(E)]))
        self.precheck_while(lambda: self.report(bundle, pr=PR, handled=[body(A)]))
        self.assertIsNone(self.read("pending"))
        self.assertEqual(self.precheck().returncode, 0)
        pending = self.read("pending")
        self.assertEqual([c["id"] for c in pending["changed"]], [A])
        self.assertEqual([t["ticket"]["id"] for t in pending["triage"]], [E])

    def test_a_baseline_does_not_undo_the_report_of_a_worker(self):
        bundle = self.start()["bundle"]
        self.assert_busy(self.precheck_while(lambda: self.report(bundle, pr=PR, handled=[body(A)]), "--baseline"))
        self.assertEqual(self.ledger()["bundles"][bundle]["state"], "pr_open")

    def test_two_commands_of_an_agent_are_both_kept(self):
        first, second = sorted(self.ledger()["bundles"])
        self.race(("state.py", "stop", first, "one"), "state.json", ("state.py", "stop", second, "two"))
        self.assertEqual([b["reason"] for _, b in sorted(self.ledger()["bundles"].items())], ["one", "two"])

    def test_two_agents_do_not_start_the_same_bundle(self):
        started = [json.loads(r.stdout)["bundle"] for r in self.race(("state.py", "next"), "state.json", ("state.py", "next"))]
        self.assertEqual(sorted(started), sorted(self.ledger()["bundles"]))

    def test_the_record_of_an_append_and_a_command_are_both_kept(self):
        self.start()
        payload = json.dumps({"id": A, "heading": "Bot: fixed", "text": PR})
        other = f"{D}-b1"
        self.race([os.path.join(SCRIPTS, "notion_codex_adapter.py"), "--home", self.home, "append", {"stdin": payload}],
                  "state.json", ("state.py", "stop", other, "why"))
        found = self.ledger()
        self.assertEqual(found["bundles"][other]["state"], "stopped")
        self.assertEqual([w["heading"] for w in found["tickets"][A]["own_writes"]], ["Bot: fixed"])


class Starts(Race):
    """`next` starts a run of a bundle, and `started` records its worker."""

    def setUp(self):
        super().setUp()
        self.write_fixture(dict(self.fx, rows=[row(A)]))
        self.assertEqual(self.precheck().returncode, 0)
        self.agent_run()
        self.bundle = self.ok("next")["bundle"]

    def started(self, run, dispatch, *item):
        """(exit code, stderr) of `started`."""
        r = self.run_script("state.py", "started", self.bundle, "--run", str(run), "--dispatch", dispatch, *item)
        return r.returncode, r.stderr

    def saved(self):
        b = self.ledger()["bundles"][self.bundle]
        return b["state"], b["run"], b["dispatch"]

    def minutes_pass(self, minutes):
        ledger = self.ledger()
        b = ledger["bundles"][self.bundle]
        b["started_at"] = (datetime.datetime.fromisoformat(b["started_at"])
                           - datetime.timedelta(minutes=minutes)).isoformat()
        self.save("state", ledger)

    def test_a_precheck_does_not_give_a_bundle_to_a_second_agent_while_its_worker_starts(self):
        self.minutes_pass(10)
        self.assertEqual(self.precheck().returncode, 1)
        self.assertIsNone(self.read("pending"))
        self.assertEqual(self.run_script("state.py", "next").returncode, 1)
        self.assertEqual(self.started(1, "first", "--item", "3"), (0, ""))
        self.assertEqual((self.saved(), self.ledger()["tickets"][A]["item"]), (("running", 1, "first"), 3))

    def test_a_run_that_got_no_worker_is_given_up_and_its_late_worker_refused(self):
        self.minutes_pass(15)
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual(self.saved(), ("queued", 2, None))
        self.assertEqual(self.started(1, "late"), (1, f"{self.bundle} is queued, not running\n"))
        self.assertEqual(self.ok("next")["run"], 2)
        refused = (1, f"run 1 of {self.bundle} was given up, and run 2 took its place; change nothing\n")
        self.assertEqual(self.started(1, "late"), refused)
        self.assertEqual(self.started(2, "second"), (0, ""))
        self.assertEqual(self.started(1, "late"), refused)
        self.assertEqual(self.saved(), ("running", 2, "second"))

    def test_a_run_has_one_worker(self):
        self.assertEqual(self.started(1, "first"), (0, ""))
        self.assertEqual(self.started(1, "second", "--item", "4"),
                         (1, f"run 1 of {self.bundle} has the worker first; change nothing\n"))
        self.assertEqual((self.saved(), self.ledger()["tickets"][A]["item"]), (("running", 1, "first"), None))

    def test_a_worker_that_recorded_itself_keeps_its_bundle_when_its_agent_dies(self):
        self.assertEqual(self.started(1, "first"), (0, ""))
        self.minutes_pass(90)
        self.assertEqual(self.precheck().returncode, 1)
        self.assertEqual(self.saved(), ("running", 1, "first"))
        self.assertEqual(self.started(1, "first", "--item", "3"), (0, ""), "its agent was only late")
        self.assertEqual(self.ledger()["tickets"][A]["item"], 3)
        self.assertEqual(self.started(1, "first"), (0, ""))
        self.assertEqual(self.ledger()["tickets"][A]["item"], 3)

    def test_a_bundle_whose_worker_did_no_work_frees_its_slot_and_its_tasks_go_to_a_later_worker(self):
        self.assertEqual(self.started(1, "first"), (0, ""))
        self.assertEqual(self.started(1, "the id the worker takes for its own")[0], 1)
        self.report(self.bundle, pr=None, left=[body(A)])
        self.assertEqual(self.precheck().returncode, 0)
        self.agent_run()
        self.assertEqual([t["id"] for t in self.start()["tasks"]], [body(A)])

    def test_two_workers_of_one_run_that_record_themselves_at_the_same_time(self):
        command = ("state.py", "started", self.bundle, "--run", "1", "--dispatch")
        ended = self.race((*command, "first"), "state.json", (*command, "second"))
        self.assertEqual([r.returncode for r in ended], [0, 1])
        self.assertEqual(self.saved(), ("running", 1, "first"))

    def test_new_tasks_wait_while_the_worker_of_their_bundle_starts(self):
        self.edit_rows(**{A: {"body": issue(1), "edited": "2026-12-02T00:00:00.000Z"}})
        self.assertEqual(self.precheck().returncode, 0)
        _, routes = self.agent_run()
        self.assertEqual([(r["to"], r["bundle"], r["tasks"]) for r in routes], [("wait", self.bundle, [key(1)])])
        self.assertEqual(self.ledger()["tasks"][key(1)]["state"], "open")
        self.assertEqual(self.precheck().returncode, 1, "nothing to wake for")
        self.assertEqual(self.started(1, "first"), (0, ""))
        self.assertEqual(self.precheck().returncode, 0)
        _, [route] = self.agent_run()
        self.assertEqual((route["to"], route["dispatch"], route["tasks"]), ("worker", "first", [key(1)]))

    def test_started_takes_a_run_and_a_dispatch(self):
        for args in ((), (self.bundle,), (self.bundle, "--run", "1"), (self.bundle, "--dispatch", "d"),
                     (self.bundle, "--run", "x", "--dispatch", "d"), (self.bundle, "--run", "1", "--dispatch", ""),
                     (self.bundle, "--run", "1", "--dispatch", "d", "--item", "x"),
                     (self.bundle, "--run", "1", "--dispatch", "d", "--item"),
                     (self.bundle, "--run", "1", "--dispatch", "d", "--dispatch", "e")):
            with self.subTest(args=args):
                self.assertEqual(self.run_script("state.py", "started", *args).returncode, 2)
        self.assertEqual(self.saved(), ("running", 1, None))


class DeadAgents(Race):
    """An agent claims the news that A's PR closed and that D is no longer assigned to the owner, and dies."""

    TOLD = ([(D, "assignee removed")], [f"pr_closed:{A}-b1"])

    def setUp(self):
        super().setUp()
        self.write_fixture(dict(self.fx, rows=[row(A), row(D)]))
        self.assertEqual(self.precheck().returncode, 0)
        self.agent_run()
        first, _ = self.start(), self.start()
        self.report(first["bundle"], pr=PR, handled=[body(A)])
        self.set_pr(PR, state="CLOSED", draft=False)
        self.edit_rows(**{D: {"assignees": []}})
        self.assertEqual(self.precheck().returncode, 0)
        self.ok("claim")
        self.assertEqual(self.news("processing"), self.TOLD)
        self.age("processing")

    def news(self, name):
        batch = self.read(name) or {"changed": [], "events": []}
        return [(c["id"], c["reason"]) for c in batch["changed"]], [e["id"] for e in batch["events"]]

    def test_the_next_agent_is_told_what_a_dead_one_was(self):
        dead = self.read("processing")
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual(self.news("pending"), self.TOLD)
        self.assertEqual([self.read("pending")[k] for k in ("changed", "events")], [dead[k] for k in ("changed", "events")])
        self.assertIsNone(self.read("processing"))
        self.ok("claim")
        self.ok("release", self.read("processing")["generated_at"])
        self.assertEqual(self.precheck().returncode, 1, "told once")

    def test_a_precheck_that_stops_or_records_the_baseline_loses_nothing(self):
        self.write_config(dict(base_config(), adapter="no-such-adapter"))
        self.assertEqual(self.precheck().returncode, 13)
        self.write_config(base_config())
        self.assertEqual(self.run_script("precheck.py", "--baseline").returncode, 0)
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual(self.news("pending"), self.TOLD)

    def test_a_ticket_that_changed_again_keeps_the_reason_the_dead_agent_had(self):
        self.edit_rows(**{D: {"status": "In review"}})
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual(self.news("pending"), ([(D, "assignee removed"), (D, "status changed")],
                                                self.TOLD[1]))

    def test_a_ticket_that_changed_again_before_the_next_agent_came_keeps_that_reason_too(self):
        self.assertEqual(self.precheck().returncode, 0)
        self.age("pending")
        self.edit_rows(**{D: {"status": "In review"}})
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual(self.news("pending"), ([(D, "assignee removed"), (D, "status changed")],
                                                self.TOLD[1]))

    def test_a_precheck_that_dies_before_it_drops_the_dead_batch_tells_it_once(self):
        with mock.patch.object(state_writer._Writer, "write_processing", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            self.main(precheck)
        self.assertEqual((self.news("pending"), self.news("processing")), (self.TOLD, self.TOLD))
        self.assertEqual(self.run_script("state.py", "claim").returncode, 1)
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual((self.news("pending"), self.read("processing")), (self.TOLD, None))

    def test_an_agent_that_only_took_long_ends_its_batch_after_a_precheck_that_stopped(self):
        self.write_config(dict(base_config(), adapter="no-such-adapter"))
        self.assertEqual(self.precheck().returncode, 13)
        self.write_config(base_config())
        self.ok("release", self.read("processing")["generated_at"])
        self.assertEqual(self.precheck().returncode, 1)
        self.assertIsNone(self.read("pending"))


class Goals(Race):
    def setUp(self):
        super().setUp()
        self.write_fixture(dict(self.fx, rows=[row(A, text=issue(1)), row(D)]))
        self.edit_pr(pr(100), state="OPEN")
        self.assertEqual(self.precheck().returncode, 0)

    def test_a_goal_does_not_undo_what_is_recorded_while_github_is_read(self):
        read_target = state_command.github.read_target

        def slowly(*args):
            self.ok("label", body(D), "bug")
            return read_target(*args)
        with mock.patch.object(state_command.github, "read_target", slowly):
            code, _, err = self.main(state_command, "target", key(1), "100", "--source", "inferred", "--evidence", "why")
        self.assertEqual(code, 0, err)
        found = self.ledger()
        self.assertEqual((found["tasks"][body(D)]["label"], found["tasks"][key(1)]["goal"]["key"]), ("bug", "pr#100"))
        self.assertEqual(found["targets"]["100"]["state"], "review")

    def test_a_goal_is_refused_when_the_task_moved_on_while_github_is_read(self):
        read_target = state_command.github.read_target

        def slowly(*args):
            self.ok("stop-task", key(1), "why")
            return read_target(*args)
        with mock.patch.object(state_command.github, "read_target", slowly), self.assertRaises(SystemExit) as ended:
            self.main(state_command, "target", key(1), "100", "--source", "inferred", "--evidence", "why")
        self.assertEqual(ended.exception.code, 1)
        self.assertEqual((self.ledger()["tasks"][key(1)]["state"], self.ledger()["tasks"][key(1)]["goal"]), ("stopped", None))


class Stops(Race):
    def adapter_fails(self, name="no-such-adapter"):
        self.write_config(dict(base_config(), adapter=name))

    def test_ack_stop_does_not_overwrite_the_next_stop(self):
        self.adapter_fails()
        for before in BEFORE_THE_LOCK_AND_THE_WRITE:
            with self.subTest(before=before):
                self.save("stop", stop("the old stop"))
                self.race(("state.py", "ack-stop", LONG_AGO, "7"), before, PRECHECK)
                found = self.read("stop")
                self.assertIn("no-such-adapter", found["message"])
                self.assertIs(found["reported"], False)

    def test_ack_stop_does_not_mark_a_stop_the_agent_has_not_read(self):
        self.save("stop", stop("the old stop"))
        self.adapter_fails()
        self.assertEqual(self.precheck().returncode, 13)
        ack = self.run_script("state.py", "ack-stop", LONG_AGO, "7")  # the agent read and told the old stop
        found = self.read("stop")
        self.assertIn("no-such-adapter", found["message"])
        self.assertIs(found["reported"], False)
        self.assertEqual((ack.returncode, ack.stdout, ack.stderr), (
            1, "", f"stop.json is about another stop, since {found['since']}: {found['message']}; nothing was "
                   "acknowledged\n"))
        self.assertEqual(self.run_script("state.py", "ack-stop", found["since"], "7").returncode, 0)
        told = self.read("stop")
        self.assertEqual(told, dict(found, reported=True, told={"item": 7, "at": told["told"]["at"]}))

    def test_ack_stop_does_not_mark_another_stop_of_the_same_second(self):
        time.sleep(1 - time.time() % 1)  # both stops then fall in the second that starts now
        self.adapter_fails("no-such-one")
        self.main(precheck)
        told = self.read("stop")["since"]
        self.adapter_fails("no-such-two")
        self.main(precheck)
        code, _, err = self.main(state_command, "ack-stop", told, "7")
        self.assertEqual((code, err.split(",")[0]), (1, "stop.json is about another stop"))
        self.assertIn("no-such-two", self.read("stop")["message"])
        self.assertIs(self.read("stop")["reported"], False)

    def test_a_precheck_that_stops_again_does_not_undo_ack_stop(self):
        self.adapter_fails()
        self.precheck()
        self.race(PRECHECK, "stop.json", ("state.py", "ack-stop", self.read("stop")["since"], "7"))
        self.assertIs(self.read("stop")["reported"], True)

    def test_a_precheck_does_not_delete_a_stop_of_after_its_start(self):
        for there in (None, stop("the old stop")):
            with self.subTest(there=there):
                self.write_config(base_config())
                self.save("stop", there)
                self.save("pending", None, minutes_old=90)

                def another_precheck_stops():
                    self.adapter_fails()
                    self.assertEqual(self.precheck().returncode, 13)
                self.precheck_while(another_precheck_stops)
                self.assertIn("no-such-adapter", (self.read("stop") or {"message": "no stop"})["message"])

    def test_a_stop_that_comes_back_while_a_good_precheck_clears_it_is_told_again(self):
        self.adapter_fails()
        self.precheck()
        self.ok("ack-stop", self.read("stop")["since"], "7")
        self.write_config(base_config())

        def the_same_stop_again():
            self.adapter_fails()
            self.assertEqual(self.precheck().returncode, 13)
        self.precheck_while(the_same_stop_again)
        self.assertIsNone(self.read("stop"))
        self.save("pending", None)
        self.assertEqual(self.precheck().returncode, 13)
        self.assertEqual(self.run_script("state.py", "unreported-stop").returncode, 0)

    def test_a_good_precheck_clears_a_stop_that_cannot_be_read(self):
        with open(os.path.join(self.state, "stop.json"), "w", encoding="utf-8") as f:
            f.write("{")
        self.assertEqual(self.precheck().returncode, 0)
        self.assertIsNone(self.read("stop"))

    def test_ack_stop_does_not_bring_back_a_stop_that_is_over(self):
        for before in BEFORE_THE_LOCK_AND_THE_WRITE:
            with self.subTest(before=before):
                self.save("stop", stop("over"))
                self.race(("state.py", "ack-stop", LONG_AGO, "7"), before, PRECHECK)
                self.assertIsNone(self.read("stop"))


class Batches(Race):
    """An agent that starts late, or works long, meets a precheck for which its file is too old to wait for."""

    def setUp(self):
        super().setUp()
        self.write_fixture(dict(self.fx, rows=[row(A)]))
        self.assertEqual(self.precheck().returncode, 0)
        self.write_fixture(dict(self.fx, rows=[row(A), row(D)]))

    def claim(self):
        r = self.run_script("state.py", "claim")
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def tickets(self, name):
        return [t["ticket"]["id"] for t in (self.read(name) or {"triage": []})["triage"]]

    def test_a_precheck_wakes_no_second_agent_when_one_claims_while_it_reads(self):
        self.age("pending")
        self.assert_busy(self.precheck_while(self.claim))
        self.assertEqual((self.tickets("processing"), self.read("pending")), ([A], None))
        self.ok("release", self.read("processing")["generated_at"])
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual(self.tickets("pending"), [A, D])

    def test_a_precheck_wakes_no_second_agent_when_another_precheck_did_while_it_reads(self):
        self.age("pending")
        self.assert_busy(self.precheck_while(self.precheck))
        self.assertEqual(self.tickets("pending"), [A, D])

    def test_a_claim_while_a_precheck_writes_wakes_no_second_agent(self):
        self.age("pending")
        self.race(PRECHECK, "pending.json", ("state.py", "claim"))
        self.assertEqual((self.tickets("processing"), self.read("pending")), ([A, D], None))

    def test_a_claim_does_not_take_the_place_of_another(self):
        self.save("processing", dict(self.read("pending"), generated_at=LONG_AGO))
        for _ in ("the agent works", "the agent is dead"):
            r = self.run_script("state.py", "claim")
            self.assertEqual((r.returncode, r.stdout, r.stderr),
                             (1, "", "processing.json holds the events of another claim; nothing was claimed\n"))
            self.assertEqual(self.read("processing")["generated_at"], LONG_AGO)
            self.assertIsNotNone(self.read("pending"))
            self.age("processing")
            self.age("pending")
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual([t["ticket"]["id"] for t in self.claim()["triage"]], [A, D])

    def test_an_agent_that_took_long_does_not_delete_the_batch_of_the_next_one(self):
        self.save("pending", dict(self.read("pending"), generated_at=LONG_AGO))
        self.assertEqual(self.claim()["generated_at"], LONG_AGO)
        self.age("processing")
        self.assertEqual(self.precheck().returncode, 0)
        second = self.claim()["generated_at"]
        late = self.run_script("state.py", "release", LONG_AGO)
        self.assertEqual((late.returncode, late.stderr),
                         (1, "processing.json holds the events of another claim; nothing was deleted\n"))
        self.assertEqual(self.read("processing")["generated_at"], second)
        self.ok("release", second)
        self.assertIsNone(self.read("processing"))
        self.ok("release", LONG_AGO)


class HeldLock(Race):
    """Another process keeps state.lock."""

    def setUp(self):
        super().setUp()
        wait = mock.patch.object(state_writer, "LOCK_SECONDS", 0.1)
        wait.start()
        self.addCleanup(wait.stop)

    @contextlib.contextmanager
    def held(self):
        with open(os.path.join(self.state, "state.lock"), "a", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def saved(self):
        found = {}
        for name in os.listdir(self.state):
            with open(os.path.join(self.state, name), encoding="utf-8") as f:
                found[name] = f.read()
        return found

    def test_a_command_gives_up_when_the_lock_never_gets_free_and_writes_nothing(self):
        self.write_fixture(dict(self.fx, rows=[row(A, text=issue(1))]))
        self.assertEqual(self.precheck().returncode, 0)
        self.agent_run()
        bundle = self.start()["bundle"]
        report = self.write_report({"pr": PR, "handled": [body(A)]})
        self.save("pending", {"generated_at": LONG_AGO}, minutes_old=90)
        self.save("processing", {"generated_at": LONG_AGO}, minutes_old=90)
        self.save("stop", stop("x"))
        before = self.saved()
        with self.held():
            for script, *args in (
                    (precheck,), (precheck, "--baseline"), (state_command, "claim"), (state_command, "release", LONG_AGO),
                    (state_command, "ack-stop", LONG_AGO, "7"), (state_command, "label", body(A), "bug"),
                    (state_command, "stop-task", body(A), "why"), (state_command, "reopen-task", body(A)),
                    (state_command, "ask-target", key(1)), (state_command, "route"), (state_command, "answer", A, "new"),
                    (state_command, "ack-ask", A, key(1)), (state_command, "ack-handoff", bundle, "d", key(1)),
                    (state_command, "ack-event", LONG_AGO, A),
                    (state_command, "next"), (state_command, "started", bundle, "--run", "1", "--dispatch", "d"),
                    (state_command, "take-handed", bundle, "--run", "1", "--report", report),
                    (state_command, "done", bundle, "--run", "1", "--report", report),
                    (state_command, "stop", bundle, "why")):
                with self.subTest(command=(script.__name__, *args)):
                    code, out, err = self.main(script, *args)
                    self.assertEqual(code, 1, err)
                    self.assertIn("busy: another process holds" if script is precheck
                                  else "nothing was changed: another process holds", out if script is precheck else err)
            self.assertEqual(self.main(state_command, "show")[0], 0)
            self.assertEqual(self.main(state_command, "unreported-stop")[0], 0)
        self.assertEqual(self.saved(), before)

    def write_report(self, report):
        path = os.path.join(self.home, "report.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(report, f)
        return path

    def test_an_append_that_cannot_be_recorded_says_that_it_is_on_the_ticket(self):
        self.write_fixture(dict(self.fx, rows=[row(A)]))
        self.precheck()
        self.agent_run()
        self.start()
        payload = {"id": A, "heading": "Bot: fixed", "text": PR}
        with self.held():
            code, out, _ = self.main(notion_codex_adapter, "append", stdin=json.dumps(payload))
        self.assertEqual((code, len(self.appends())), (1, 1))
        self.assertIn("The section is on the ticket", json.loads(out)["error"]["message"])

    def test_a_precheck_that_wrote_its_batch_wakes_the_agent_though_it_cannot_clear_the_stop(self):
        self.save("stop", stop("over"))
        with contextlib.ExitStack() as after:
            run = precheck.run

            def run_then_hold(*args, **more):
                code = run(*args, **more)
                after.enter_context(self.held())
                return code
            with mock.patch.object(precheck, "run", run_then_hold):
                code, _, err = self.main(precheck)
        self.assertEqual(code, 0)
        self.assertIn("stop.json stays as it is: another process holds", err)
        self.assertIsNotNone(self.read("pending"))

    def test_a_writer_is_of_no_use_after_its_lock(self):
        with state_writer.locked(state_files.State(self.state)) as writer:
            pass
        for write in (lambda: writer.write_ledger({}), lambda: writer.write_stop(None), lambda: writer.write_pending(None),
                      writer.claim_pending):
            with self.assertRaisesRegex(RuntimeError, "written after the lock was released"):
                write()


if __name__ == "__main__":
    unittest.main()
