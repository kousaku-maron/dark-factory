"""What two commands of harvest save when they run at the same time, and what one does when it cannot get a lock.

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

from test_harvest import HERE, OTHER, OWNER, REPO, SCRIPTS, T1, T2, BotHome, FixStatusHome, HookHome, HookSteps, issue, pr

sys.path.insert(0, SCRIPTS)
import detection  # noqa: E402
import findings  # noqa: E402
import harvest  # noqa: E402
import jobs  # noqa: E402
import ledger  # noqa: E402
import precheck  # noqa: E402
import state as state_command  # noqa: E402
import state_writer  # noqa: E402

sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "lib", "tests"))
import races  # noqa: E402

LONG_AGO = "2026-01-01T00:00:00+00:00"
PRECHECK = ("precheck.py",)
BEFORE_THE_LOCK_AND_THE_WRITE = ("state.lock", "stop.json")


def missing(number):
    return f"ticket_missing:{REPO}#{number}"


def stop(message):
    return {"code": 12, "kind": "api", "message": message, "since": LONG_AGO, "reported": False}


class Race(BotHome):
    def race(self, first, file, second):
        """Runs second while first is about to write the file. Returns the CompletedProcess of each."""
        self.write_fixtures()
        return races.race(self, *([os.path.join(SCRIPTS, c[0]), "--home", self.home, *c[1:]] if isinstance(c, tuple) else c
                                  for c in (first, file, second)), env=self.env())

    def save(self, name, data, *, minutes_old=0):
        path = os.path.join(self.state, f"{name}.json")
        os.makedirs(self.state, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        then = time.time() - minutes_old * 60
        os.utime(path, (then, then))

    def age(self, name):
        self.save(name, self.read(name), minutes_old=90)

    def main(self, script, *args):
        """(exit code, stdout, stderr) of the script in this process."""
        self.write_fixtures()
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, self.env()), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return script.main(["--home", self.home, *args]), out.getvalue(), err.getvalue()

    def main_while(self, act, script, *args):
        """main(script, *args), where act runs while the script reads GitHub and the tracker."""
        plan = findings.plan

        def slow_plan(*given):
            act()
            return plan(*given)
        with mock.patch.object(findings, "plan", slow_plan):
            return self.main(script, *args)

    def precheck_while(self, act):
        return self.main_while(act, precheck)


class Decisions(Race):
    def test_two_answers_of_the_owner_are_both_kept(self):
        self.race(("ledger.py", "link", f"{REPO}#1", T1), "decisions.json", ("ledger.py", "link", f"{REPO}#2", T2))
        self.assertEqual({k: v["ticket"] for k, v in self.read("decisions")["links"].items()},
                         {f"{REPO}#1": T1, f"{REPO}#2": T2})


class HookDecisions(HookHome, Race):
    def test_the_result_of_a_hook_and_an_answer_are_both_kept(self):
        self.events()
        run = self.answer(self.key, "create-ticket")
        self.ledger("hook-start", run)
        self.race(("ledger.py", "hook-done", run, '{"ok": true}'), "decisions.json", ("ledger.py", "none", f"{REPO}#9"))
        decisions = self.read("decisions")
        self.assertEqual(decisions["hooks"][run]["result"], {"ok": True})
        self.assertIn(f"{REPO}#9", decisions["links"])

    def test_a_hook_starts_while_a_precheck_reads_the_events_of_an_agent_that_took_long(self):
        self.events()
        run = self.answer(self.key, "create-ticket")
        self.precheck()
        self.claim()
        self.age("processing")
        self.gh["items"].append(issue(4))
        code, out, _ = self.precheck_while(lambda: self.ledger("hook-start", run))
        self.assertEqual(self.read("decisions")["hooks"][run]["view"]["key"], self.key)
        self.assertEqual((code, out.split(":")[0]), (1, "busy"))
        self.assertEqual([e["key"] for e in self.read("processing")["events"]], [f"hook_due:{run}"])
        self.assertEqual([e["key"] for e in self.read("pending")["events"]], [missing(4)])

    def test_a_scan_leaves_the_events_of_an_agent_that_goes_on_while_it_reads(self):
        self.events()
        run = self.answer(self.key, "create-ticket")
        self.precheck()
        self.claim()
        self.age("processing")
        batch = self.read("processing")
        self.gh["items"].append(issue(4))
        code, out, _ = self.main_while(lambda: self.ledger("hook-start", run), jobs, "scan")
        self.assertEqual((code, {j["id"]: j["state"] for j in json.loads(out)["jobs"]}), (0, {
            f"harvest.settle/{REPO}/issue-3": "running", f"harvest.settle/{REPO}/issue-4": "blocked"}))
        self.assertEqual(self.read("processing"), batch)
        self.assertEqual([e["key"] for e in self.read("untold")["events"]], [missing(4)])


class Stops(Race):
    def github_fails(self, why):
        self.gh["fail"] = {"exit": 1, "stderr": why}

    def test_ack_stop_does_not_overwrite_the_next_stop(self):
        self.github_fails("the new stop")
        for before in BEFORE_THE_LOCK_AND_THE_WRITE:
            with self.subTest(before=before):
                self.save("stop", stop("the old stop"))
                self.race(("state.py", "ack-stop", LONG_AGO, "7"), before, PRECHECK)
                found = self.read("stop")
                self.assertIn("the new stop", found["message"])
                self.assertIs(found["reported"], False)

    def test_ack_stop_does_not_mark_a_stop_the_agent_has_not_read(self):
        self.save("stop", stop("the old stop"))
        self.github_fails("the new stop")
        self.assertEqual(self.precheck().returncode, 12)
        ack = self.script("state.py", "ack-stop", LONG_AGO, "7")  # the agent read and told the old stop
        found = self.read("stop")
        self.assertIn("the new stop", found["message"])
        self.assertIs(found["reported"], False)
        self.assertEqual((ack.returncode, ack.stdout, ack.stderr), (
            1, "", f"stop.json is about another stop, since {found['since']}: {found['message']}; nothing was "
                   "acknowledged\n"))
        self.assertEqual(self.script("state.py", "ack-stop", found["since"], "7").returncode, 0)
        told = self.read("stop")
        self.assertEqual(told, dict(found, reported=True, told={"item": 7, "at": told["told"]["at"]}))

    def stopped_and_not_told(self):
        self.github_fails("down")
        self.precheck()
        self.save("stop", dict(self.read("stop"), reported=False))

    def test_a_precheck_that_stops_again_does_not_undo_ack_stop(self):
        self.stopped_and_not_told()
        self.race(PRECHECK, "stop.json", ("state.py", "ack-stop", self.read("stop")["since"], "7"))
        self.assertIs(self.read("stop")["reported"], True)

    def test_a_precheck_that_stops_again_reads_the_last_stop_under_the_lock(self):
        self.stopped_and_not_told()
        locked, record_stop = state_writer.locked, detection.record_stop

        def locked_after_an_ack(state):
            self.script("state.py", "ack-stop", self.read("stop")["since"], "7")
            return locked(state)

        def record(*args):
            with mock.patch.object(state_writer, "locked", locked_after_an_ack):
                record_stop(*args)
        with mock.patch.object(detection, "record_stop", record):
            self.assertEqual(self.main(precheck)[0], 12)
        self.assertIs(self.read("stop")["reported"], True)

    def test_ack_stop_does_not_bring_back_a_stop_that_is_over(self):
        self.baseline()
        for before in BEFORE_THE_LOCK_AND_THE_WRITE:
            with self.subTest(before=before):
                self.save("stop", stop("over"))
                self.race(("state.py", "ack-stop", LONG_AGO, "7"), before, PRECHECK)
                self.assertIsNone(self.read("stop"))


class Events(HookSteps, Race):
    """An agent that starts late, or works long, meets a precheck for which its file is too old to wait for."""

    def setUp(self):
        super().setUp()
        self.baseline()
        self.gh["items"] = [issue(3)]
        self.assertEqual(self.precheck().returncode, 0)
        self.gh["items"] = [issue(3), issue(4)]

    def keys(self, name):
        return [e["key"] for e in (self.read(name) or {"events": []})["events"]]

    def test_what_is_claimed_while_a_precheck_writes_is_not_pending_again(self):
        self.age("pending")
        self.race(PRECHECK, "pending.json", ("state.py", "claim"))
        self.assertEqual(sorted([*self.keys("pending"), *self.keys("processing")]), [missing(3), missing(4)])

    def test_a_precheck_wakes_no_second_agent_when_one_claims_while_it_reads(self):
        self.age("pending")
        code, out, _ = self.precheck_while(lambda: self.script("state.py", "claim"))
        self.assertEqual((code, out.split(":")[0]), (1, "busy"))
        self.assertEqual((self.keys("processing"), self.keys("pending")), ([missing(3)], [missing(4)]))
        self.release()
        self.age("pending")
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual(self.keys("pending"), [missing(4)])

    def test_a_ticket_an_agent_looks_for_while_a_precheck_reads_is_not_looked_for_again(self):
        self.gh["items"] = [issue(3)]
        self.age("pending")
        self.precheck_while(lambda: self.script("state.py", "claim"))
        self.assertIs(self.read("processing")["events"][0]["ai_try"], True)
        self.release()
        self.ticket_names(issue(3))
        self.assertEqual(self.precheck().returncode, 1)
        self.ticket_names()
        self.assertEqual(self.precheck().returncode, 0)
        [ev] = self.read("pending")["events"]
        self.assertNotIn("ai_try", ev)

    def test_a_claim_does_not_take_the_place_of_another(self):
        self.age("pending")
        self.precheck_while(lambda: self.script("state.py", "claim"))
        self.assertEqual((self.keys("processing"), self.keys("pending")), ([missing(3)], [missing(4)]))
        for _ in ("the agent works", "the agent is dead"):
            again = self.script("state.py", "claim")
            self.assertEqual((again.returncode, again.stdout, again.stderr),
                             (1, "", "processing.json holds the events of another claim; nothing was claimed\n"))
            self.assertEqual((self.keys("processing"), self.keys("pending")), ([missing(3)], [missing(4)]))
            self.age("processing")
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual(self.script("state.py", "claim").returncode, 0)
        self.assertEqual(self.keys("processing"), [missing(3), missing(4)])

    def test_what_an_agent_finishes_while_a_precheck_reads_is_not_told_again(self):
        self.script("state.py", "claim")
        self.age("processing")
        code, _, _ = self.precheck_while(self.release)
        self.assertEqual((code, self.keys("pending"), self.read("processing")), (0, [missing(4)], None))

    def test_an_agent_that_took_long_does_not_delete_the_events_of_the_next_one(self):
        first = LONG_AGO
        self.save("pending", dict(self.read("pending"), generated_at=first))
        self.assertEqual(json.loads(self.script("state.py", "claim").stdout)["generated_at"], first)
        self.age("processing")
        self.assertEqual(self.precheck().returncode, 0)
        self.script("state.py", "claim")
        late = self.script("state.py", "release", first)
        self.assertEqual((late.returncode, late.stderr),
                         (1, "processing.json holds the events of another claim; nothing was deleted\n"))
        self.assertEqual(self.keys("processing"), [missing(3), missing(4)])
        self.release()
        self.assertIsNone(self.read("processing"))
        self.assertEqual(self.script("state.py", "release", first).returncode, 0)

    def test_a_precheck_that_stops_keeps_the_events_of_an_agent_that_died(self):
        self.script("state.py", "claim")
        self.age("processing")
        self.gh["fail"] = {"exit": 1, "stderr": "down"}
        self.assertEqual(self.precheck().returncode, 12)
        del self.gh["fail"]
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual((self.keys("pending"), self.read("processing")), ([missing(3), missing(4)], None))


class HeldLock(Race):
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


class Waiting(HeldLock):
    def saved(self):
        found = {}
        for name in os.listdir(self.state):
            with open(os.path.join(self.state, name), encoding="utf-8") as f:
                found[name] = f.read()
        return found

    def test_a_command_gives_up_when_the_lock_never_gets_free_and_writes_nothing(self):
        self.baseline()
        self.save("pending", {"events": [{"key": missing(3)}]}, minutes_old=90)
        self.save("processing", {"events": [{"key": missing(4)}]}, minutes_old=90)
        self.save("stop", stop("x"))
        other = os.path.join(self.home, "other.jsonl")
        with open(other, "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "link", "item": f"{REPO}#1", "ticket": T1, "by": "owner"}) + "\n")
        item = f"{REPO}#1"
        before = self.saved()
        with self.held():
            for script, *args in (
                    (precheck,), (state_command, "claim"), (state_command, "release", "x"), (state_command, "ack-stop", LONG_AGO, "7"),
                    (ledger, "link", item, T1), (ledger, "none", item), (ledger, "unlink", item),
                    (ledger, "ai-link", item, T1, "why"), (ledger, "reject-ai", item), (ledger, "import", other),
                    (ledger, "fix", "x"), (ledger, "keep", "x"), (ledger, "answer", "x", "note"),
                    (ledger, "hook-start", "h"), (ledger, "hook-done", "h", "{}")):
                with self.subTest(command=(script.__name__, *args)):
                    code, out, err = self.main(script, *args)
                    self.assertEqual(code, 1, err)
                    self.assertIn("busy: another process holds" if script is precheck
                                  else "nothing was changed: another process holds", out if script is precheck else err)
            self.assertEqual(self.main(ledger, "show")[0], 0)
            self.assertEqual(self.main(precheck, "--dry-run")[0], 1)
        self.assertEqual(self.saved(), before)

    def test_a_precheck_that_wrote_its_events_wakes_the_agent_though_it_cannot_clear_the_stop(self):
        self.baseline()
        self.gh["items"] = [issue(3)]
        self.save("stop", stop("over"))
        with contextlib.ExitStack() as after:
            run = precheck.run

            def run_then_hold(*args):
                code = run(*args)
                after.enter_context(self.held())
                return code
            with mock.patch.object(precheck, "run", run_then_hold):
                code, _, err = self.main(precheck)
        self.assertEqual(code, 0)
        self.assertIn("stop.json stays as it is: another process holds", err)
        self.assertEqual([e["key"] for e in self.read("pending")["events"]], [missing(3)])

    def test_a_writer_is_of_no_use_after_its_lock(self):
        with state_writer.locked(harvest.State(self.state)) as writer:
            pass
        for write in (lambda: writer.write_seen({}), lambda: writer.write_stop(None), lambda: writer.write_snapshot(""),
                      writer.claim_pending, writer.touch_processing):
            with self.assertRaisesRegex(RuntimeError, "written after the lock was released"):
                write()


class WaitingAfterAWrite(FixStatusHome, HeldLock):
    def test_a_status_written_by_a_precheck_that_then_cannot_save_is_not_written_again(self):
        self.gh["items"] = [pr(2, state="MERGED", merged_at="2026-12-12T00:00:00Z")]
        with contextlib.ExitStack() as after:
            told = detection.hook_runs.after_write_events

            def hold(*args):
                after.enter_context(self.held())
                return told(*args)
            with mock.patch.object(detection.hook_runs, "after_write_events", hold):
                code, out, _ = self.main(precheck)
        self.assertEqual((code, out.split(":")[0]), (1, "busy"))
        self.landed("Done")
        self.assertEqual(self.events(), {})
        self.assertEqual(self.written(), [{"id": T1, "status": "Done"}])


class WriteStaysPending(FixStatusHome, HeldLock):
    """A run whose write of In progress stays in observed.json as pending, because the run could not save after it.
    Then the PR lands, and the ticket shows In progress."""

    KEY = f"status_mismatch:{T1}:landed:In progress"

    def owner_answers_fix(self):
        self.edit("In review", OTHER)
        key = f"status_mismatch:{T1}:draft:In review"
        self.assertEqual(self.events()[key]["cause"], "other_changed")
        self.assertEqual(self.ledger("fix", key).returncode, 0)

    def refused(self):
        """Notion refuses the write, and the run cannot get state.lock to drop it from the pending ones."""
        self.owner_answers_fix()
        self.tracker["fail"] = {"set_status": {"kind": "write", "message": "validation error"}}
        journal_to = detection.status_fixes.journal_to
        with contextlib.ExitStack() as after:
            def journal_that_waits(state):
                journal = journal_to(state)

                def saved(pending, drop=()):
                    if drop:
                        after.enter_context(self.held())
                    return journal(pending, drop)
                return saved
            with mock.patch.object(detection.status_fixes, "journal_to", journal_that_waits):
                code, out, _ = self.main(precheck)
        self.assertEqual((code, out.split(":")[0]), (1, "busy"))
        self.assertEqual([w["status"] for w in self.read("observed")["pending"].values()], ["In progress"])
        del self.tracker["fail"]

    def landed_and_died(self):
        """Notion takes the write, and the run dies before it saves anything more."""
        self.owner_answers_fix()
        self.tracker["kill_after_write"] = True
        self.precheck()
        del self.tracker["kill_after_write"]
        self.landed("In progress")

    def after_the_pr_lands(self):
        """(events, statuses written) of the next run."""
        before = len(self.writes())
        self.gh["items"] = [pr(2, state="MERGED", merged_at="2026-12-12T00:00:00Z")]
        return self.events(), [w["status"] for w in self.writes()[before:]]

    def assertAsked(self, cause):
        events, written = self.after_the_pr_lands()
        self.assertEqual(written, [])
        self.assertEqual({k: (e["action"], e["cause"]) for k, e in events.items()}, {self.KEY: ("ask", cause)})

    def test_the_same_status_set_by_someone_else_after_a_refused_write_is_asked_about(self):
        self.refused()
        self.edit("In progress", OTHER)
        self.assertAsked("other_changed")

    def test_the_same_status_set_by_the_owner_by_hand_after_a_refused_write_is_asked_about(self):
        self.refused()
        self.edit("In progress", OWNER)
        self.assertAsked("unknown")  # a landed write and the owner's edit of the title look the same

    def test_a_status_whose_editor_cannot_be_read_after_a_refused_write_is_asked_about(self):
        self.refused()
        self.edit("In progress", OTHER)
        self.tracker["history_unreadable"] = "You need edit access to read this page's history."
        self.assertAsked("unknown")

    def test_a_write_that_landed_is_harvests_and_asks_nothing(self):
        self.landed_and_died()
        self.assertEqual(self.after_the_pr_lands(), ({}, ["Done"]))

    def test_a_write_that_landed_is_harvests_also_when_a_hooks_skill_edited_the_ticket(self):
        self.landed_and_died()
        self.edit_title(OWNER, by_hand=False)
        self.assertEqual(self.after_the_pr_lands(), ({}, ["Done"]))

    def test_a_write_that_landed_before_a_persons_edit_of_the_title_names_no_one(self):
        for person in (OWNER, OTHER):
            with self.subTest(person=person):
                self.setUp()
                self.landed_and_died()
                self.edit_title(person)
                self.assertAsked("unknown")


if __name__ == "__main__":
    unittest.main()
