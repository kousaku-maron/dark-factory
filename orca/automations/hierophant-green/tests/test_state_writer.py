"""What two commands of hierophant-green save when they run at the same time, and what one does when it cannot get the
lock.

orca/lib/tests/races.py runs the real scripts in an order that is the same in every run.
"""
import contextlib
import datetime
import fcntl
import io
import json
import os
import shlex
import shutil
import sys
import threading
import time
import unittest
from unittest import mock

from test_hierophant_green import ALICE, HERE, ID, LINK, PARENT, SCRIPTS, Home, link, msg

sys.path.insert(0, SCRIPTS)
import hierophant  # noqa: E402
import precheck  # noqa: E402
import register  # noqa: E402
import slack  # noqa: E402
import state as state_command  # noqa: E402
import state_writer  # noqa: E402

sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "lib", "tests"))
import races  # noqa: E402

FIRST, SECOND = msg(1, ALICE, "question?"), msg(2, ALICE, "another question?")
LONG_AGO = "2026-01-01T00:00:00Z"
STATE = os.path.join("state", "hierophant-green")


class Race(Home):
    def setUp(self):
        super().setUp()
        self.ok("register.py", "add", LINK)

    def start_over(self, *links):
        """The registrations of a new bot, for the next case of a test."""
        shutil.rmtree(os.path.join(self.home, STATE))
        for url in (LINK, *links):
            self.ok("register.py", "add", url)

    def slack_env(self):
        return dict(os.environ, FAKE_SLACK_FIXTURE=self.fixture, FAKE_SLACK_LOG=self.log)

    def race(self, first, file, second):
        """Runs second while first is about to write the file. Returns the CompletedProcess of each."""
        first, second = ([os.path.join(SCRIPTS, c[0]), "--home", self.home, *c[1:]] for c in (first, second))
        return races.race(self, first, file, second, env=self.slack_env())

    def main(self, script, *args):
        """(exit code, stdout, stderr) of the script in this process."""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, self.slack_env()), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            return script.main(["--home", self.home, *args]), out.getvalue(), err.getvalue()

    def precheck_while(self, act):
        """main(precheck), where act runs after Slack answered the precheck and before it saves that. Fails when act
        waits for the precheck to end."""
        run_adapter, acting = hierophant.run_adapter, threading.Thread(target=act)

        def slowly(home, cfg, reg, op, payload):
            try:
                return run_adapter(home, cfg, reg, op, payload)
            finally:
                if op == "read_thread" and acting.ident is None:
                    acting.start()
                    acting.join(8)
                    self.waited = acting.is_alive()
        with mock.patch.object(hierophant, "run_adapter", slowly):
            ended = self.main(precheck)
        acting.join()
        return ended

    def save(self, name, data, *, minutes_old=0):
        path = os.path.join(self.home, STATE, name)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        then = time.time() - minutes_old * 60
        os.utime(path, (then, then))

    def wake(self, *messages):
        self.threads({ID: [PARENT, *messages]})
        self.assertEqual(self.precheck().returncode, 0)

    def sit_still(self, created_at=LONG_AGO):
        """The run that pending.json woke does nothing for so long that the precheck takes it for dead."""
        self.save("pending.json", dict(self.state("pending.json"), created_at=created_at), minutes_old=30)
        self.age(changed_at=30, read_at=30)

    def new_texts(self):
        return [m["text"] for t in (self.state("pending.json") or {"threads": []})["threads"] for m in t["new"]]


class Runs(Race):
    """A run that sat still for over 20 minutes goes on after all."""

    def test_its_end_does_not_delete_what_the_next_run_works_on(self):
        self.wake(FIRST)
        self.sit_still()
        self.wake(FIRST, SECOND)
        second = self.state("pending.json")
        saved = os.path.join(self.home, STATE, "files", ID, "F1", "notes.txt")
        os.makedirs(os.path.dirname(saved))
        with open(saved, "w", encoding="utf-8") as f:
            f.write("an attachment for the second run")
        late = self.run_script("state.py", "done", LONG_AGO)
        self.assertEqual((self.state("pending.json"), os.path.exists(saved)), (second, True))
        self.assertEqual((late.returncode, late.stderr), (
            1, f"refused: pending.json is of another run, created at {second['created_at']}; nothing was deleted\n"))
        self.end_run()
        self.assertEqual((self.state("pending.json"), os.path.exists(saved)), (None, False))
        self.ok("state.py", "done", LONG_AGO)

    def test_a_precheck_wakes_no_second_run_when_it_goes_on_meanwhile(self):
        self.wake(FIRST)
        self.sit_still()
        self.threads({ID: [PARENT, FIRST, SECOND]})
        code, out, _ = self.precheck_while(lambda: self.ok("slack.py", "files", ID))
        self.assertEqual((code, out.split(":")[0]), (1, "busy"))
        self.assertEqual((self.state("pending.json")["created_at"], self.new_texts()), (LONG_AGO, ["question?"]))
        self.end_run()
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual(self.new_texts(), ["question?", "another question?"])

    def test_a_precheck_wakes_no_second_run_when_it_answers_and_ends_meanwhile(self):
        self.wake(FIRST)
        self.sit_still()

        def answer():
            self.assertEqual(self.post().returncode, 0)
            self.ok("state.py", "done", LONG_AGO)
        code, out, _ = self.precheck_while(answer)
        self.assertEqual((code, out, self.state("pending.json")), (1, "nothing new\n", None))

    def test_an_answer_after_a_precheck_read_leaves_the_newer_message_to_the_next_run(self):
        self.wake(FIRST)
        self.sit_still()
        self.threads({ID: [PARENT, FIRST, SECOND]})

        def answer():
            self.assertEqual(self.post().returncode, 0)
            self.ok("state.py", "done", LONG_AGO)
        self.precheck_while(answer)
        self.assertEqual(self.new_texts(), ["another question?"])

    def test_its_handled_leaves_the_newer_message_of_the_next_run(self):
        self.settles_only_its_own(lambda ts: self.ok("state.py", "handled", ID, ts))

    def test_its_reply_leaves_the_newer_message_of_the_next_run(self):
        self.settles_only_its_own(lambda ts: self.ok("slack.py", "post", ID, "--text-file", self.fixture,
                                                  "--from", ts, "--up-to", ts))

    def settles_only_its_own(self, settle):
        self.wake(FIRST)
        self.sit_still()
        self.wake(FIRST, SECOND)
        settle(FIRST["ts"])
        self.end_run()  # the second run ends with no answer
        self.assertEqual(self.precheck().returncode, 0)
        self.assertIn("another question?", self.new_texts())
        self.assertEqual(self.state("progress.json")[ID]["handled_ts"], FIRST["ts"])

    def test_it_does_not_end_the_consult_wait_of_the_next_run(self):
        self.wake(FIRST)
        self.sit_still()
        self.wake(FIRST, SECOND)
        self.ok("state.py", "consult", ID, SECOND["ts"])
        self.end_run()
        self.ok("state.py", "handled", ID, FIRST["ts"])
        self.assertEqual(self.precheck().returncode, 1, "nobody else answers what the second run waits to answer")
        self.ok("state.py", "handled", ID, SECOND["ts"])
        self.assertNotIn("consult_until", self.state("progress.json")[ID])

    def test_its_consult_wait_does_not_hide_a_newer_message(self):
        for second_run_answers in (True, False):
            with self.subTest(second_run_answers=second_run_answers):
                self.start_over()
                self.wake(FIRST)
                self.sit_still()
                self.wake(FIRST, SECOND)
                if second_run_answers:
                    self.ok("state.py", "handled", ID, SECOND["ts"])
                self.end_run()
                late = self.run_script("state.py", "consult", ID, FIRST["ts"])
                self.assertEqual((late.returncode, late.stderr), (
                    1, f"refused: {ID}: a newer message, {SECOND['ts']}, woke another run meanwhile; no wait was "
                       "recorded\n"))
                posted = self.run_script("slack.py", "post", ID, "--text-file", self.fixture, "--from", FIRST["ts"],
                                         "--up-to", FIRST["ts"])
                self.assertEqual(posted.returncode, 1 if second_run_answers else 0)
                self.wake(FIRST, SECOND, msg(9, ALICE, "a third question?"))
                self.assertIn("a third question?", self.new_texts())
                self.end_run()

    def test_it_does_not_delete_the_attachments_of_the_next_run(self):
        def attached(message, file_id):
            return dict(message, files=[{"id": file_id, "name": "a.txt", "mime_type": "text/plain", "size": 5}])
        first, second = attached(FIRST, "F1"), attached(SECOND, "F2")
        self.wake(first)
        self.sit_still()
        self.threads({ID: [PARENT, first, second]}, files={"F1": "one", "F2": "two"})
        self.assertEqual(self.precheck().returncode, 0)
        saved = [f["path"] for f in json.loads(self.ok("slack.py", "files", ID).stdout)["files"]]
        self.fail_op("list_files", kind="rate_limited", message="ratelimited")
        self.assertEqual(self.run_script("slack.py", "files", ID).returncode, 1)
        self.assertEqual([os.path.exists(path) for path in saved], [True, True])

    def test_its_consult_wait_is_refused_once_another_run_answered(self):
        self.wake(FIRST)
        self.sit_still()
        self.wake(FIRST)
        self.ok("state.py", "handled", ID, FIRST["ts"])
        self.end_run()
        self.starts_no_wait(FIRST["ts"])
        self.age(read_at=30)
        self.wake(FIRST, SECOND)
        self.assertEqual(self.new_texts(), ["another question?"])

    def test_its_consult_wait_is_refused_once_the_thread_is_registered_again(self):
        for precheck_between in (True, False):  # a precheck forgets the progress of a thread that is not registered
            with self.subTest(precheck_between=precheck_between):
                self.start_over()
                self.registered_ago(minutes=10)
                old = dict(FIRST, ts=f"{time.time() - 300:.6f}")
                self.wake(old)
                self.end_run()
                self.ok("register.py", "stop", LINK)
                if precheck_between:
                    self.assertEqual(self.precheck().returncode, 1)
                self.ok("register.py", "add", LINK)
                self.starts_no_wait(old["ts"])
                self.wake(old, SECOND)
                self.assertEqual(self.new_texts(), ["another question?"])

    def registered_ago(self, minutes):
        [reg] = self.registered()
        at = hierophant.now() - datetime.timedelta(minutes=minutes)
        self.save("threads.json", {"threads": [dict(reg, created_at=hierophant.iso(at))]})

    def starts_no_wait(self, ts):
        late = self.run_script("state.py", "consult", ID, ts)
        self.assertEqual((late.returncode, late.stderr), (
            1, f"refused: {ID}: {ts} was answered meanwhile, or is from before the thread was registered again; no "
               "wait was recorded\n"))

    def test_a_precheck_wakes_no_second_run_when_it_records_something_meanwhile(self):
        other = f"{link(1).split('/')[-2]}-1700000000.000101"
        for command in ("handled", "consult", "ack-expired", "ack-stopped"):
            with self.subTest(command=command):
                self.start_over(link(1))
                self.threads({ID: [PARENT, FIRST], other: [PARENT, FIRST]})
                if command == "ack-expired":
                    self.expire(other)
                if command == "ack-stopped":
                    self.save("progress.json", {other: {"stopped": {"at": LONG_AGO, "reason": "gone"}}})
                self.assertEqual(self.precheck().returncode, 0)
                pending = self.state("pending.json")
                self.assertEqual(sum(len(pending[k]) for k in ("threads", "expired", "stopped")), 2)
                self.sit_still()
                named = {"ack-expired": lambda: pending["expired"][0]["expires_at"],
                         "ack-stopped": lambda: LONG_AGO}.get(command, lambda: FIRST["ts"])()
                code, out, _ = self.precheck_while(lambda: self.ok("state.py", command, other, named))
                self.assertEqual((code, out.split(":")[0], self.state("pending.json")["created_at"]),
                                 (1, "busy", LONG_AGO))
                self.end_run()

    def test_its_record_does_not_make_the_next_run_look_alive(self):
        for command in (("handled", ID, FIRST["ts"]), ("consult", ID, FIRST["ts"]),
                        ("ack-expired", ID, LONG_AGO), ("ack-stopped", ID, LONG_AGO)):
            with self.subTest(command=command[0]):
                self.start_over()
                self.wake(FIRST)
                self.sit_still()
                self.wake(FIRST, SECOND)
                self.sit_still()
                self.run_script("state.py", *command)
                self.assertEqual(self.precheck().returncode, 0, "the next run died too")
                self.assertIn("another question?", self.new_texts())
                self.end_run()

    def test_a_message_that_woke_no_run_is_never_marked_handled(self):
        self.wake(FIRST)
        self.ok("state.py", "handled", ID, SECOND["ts"])
        self.assertEqual(self.state("progress.json")[ID]["handled_ts"], FIRST["ts"])
        for ts in ("now", "nan"):
            self.assertEqual(self.run_script("state.py", "handled", ID, ts).returncode, 1)


class Reports(Race):
    """The owner registers a thread again after the agent told them that it ended."""

    def test_the_ack_of_an_expiry_does_not_hide_the_next_one(self):
        self.expire()
        self.assertEqual(self.precheck().returncode, 0)
        [told] = self.state("pending.json")["expired"]
        self.ok("register.py", "add", LINK)
        ack = self.run_script("state.py", "ack-expired", ID, told["expires_at"])
        self.end_run()
        [again] = self.registered()
        later = hierophant.now() + hierophant.DEFAULT_FOR * 2
        with mock.patch.object(hierophant, "now", lambda: later):
            self.assertEqual(self.main(precheck)[0], 0, "the second expiry is told too")
        self.assertEqual([r["expires_at"] for r in self.state("pending.json")["expired"]], [again["expires_at"]])
        self.assertEqual((ack.returncode, ack.stderr), (
            1, f"refused: {ID}: registered again, until {again['expires_at']}; nothing was acknowledged\n"))

    def test_the_ack_of_a_stop_does_not_hide_the_next_one(self):
        self.fail_op("read_thread", message="channel_not_found")
        self.assertEqual(self.precheck().returncode, 0)
        progress = self.state("progress.json")
        progress[ID]["stopped"]["at"] = LONG_AGO
        self.save("progress.json", progress)
        self.end_run()
        self.ok("register.py", "add", LINK)
        self.fail_op("read_thread", message="is_archived")
        self.assertEqual(self.precheck().returncode, 0)
        stopped = self.state("progress.json")[ID]["stopped"]
        ack = self.run_script("state.py", "ack-stopped", ID, LONG_AGO)
        self.end_run()
        self.assertEqual(self.precheck().returncode, 0, "the second stop is told too")
        self.assertEqual((ack.returncode, ack.stderr), (
            1, f"refused: {ID}: stopped again at {stopped['at']}: {stopped['reason']}; nothing was acknowledged\n"))


class Registrations(Race):
    def urls(self):
        return sorted(r["url"] for r in self.registered())

    def test_two_registrations_are_both_kept(self):
        self.race(("register.py", "add", link(1)), "threads.json", ("register.py", "add", link(2)))
        self.assertEqual(self.urls(), sorted([LINK, link(1), link(2)]))

    def test_a_stop_and_a_registration_are_both_kept(self):
        self.race(("register.py", "stop", LINK), "threads.json", ("register.py", "add", link(1)))
        self.assertEqual(self.urls(), [link(1)])
        self.race(("register.py", "add", link(2)), "threads.json", ("register.py", "stop", link(1)))
        self.assertEqual(self.urls(), [link(2)])

    def test_two_registrations_at_the_same_time_do_not_pass_max_active(self):
        self.config(max_active=2)
        ended = self.race(("register.py", "add", link(1)), "threads.json", ("register.py", "add", link(2)))
        self.assertEqual(([r.returncode for r in ended], self.urls()), ([0, 1], sorted([LINK, link(1)])))

    def test_a_thread_stopped_while_the_precheck_reads_it_wakes_nobody(self):
        self.threads({ID: [PARENT, FIRST]})
        self.precheck_while(lambda: self.ok("register.py", "stop", LINK))
        self.assertEqual((self.state("pending.json"), self.state("progress.json")), (None, {}))

    def test_the_messages_of_a_stopped_thread_are_deleted_also_after_a_crash(self):
        self.threads({ID: [PARENT]})
        self.precheck()
        folder = os.path.join(self.home, STATE, "mirror")
        self.save(os.path.join("mirror", ".tmp-crash"), {"messages": [PARENT]})
        self.ok("register.py", "add", link(1))
        self.ok("register.py", "stop", LINK)
        self.precheck()
        self.assertEqual(os.listdir(folder), [f"{self.registered()[0]['id']}.json"])

    def test_a_thread_registered_again_while_its_read_fails_is_not_stopped(self):
        self.fail_op("read_thread", message="channel_not_found")
        code, _, _ = self.precheck_while(lambda: self.ok("register.py", "add", LINK, "--for", "9h"))
        self.assertEqual((code, self.state("progress.json")[ID], self.state("pending.json")), (1, {}, None))


class WhileThePrecheckReads(Race):
    """The precheck reads Slack for up to minutes. No command but another read waits for that."""

    def test_what_the_agent_and_the_owner_record_is_kept(self):
        self.ok("register.py", "add", link(1))
        other = self.registered()[1]["id"]
        self.expire(other)
        self.wake(FIRST)
        self.end_run()
        ended = [r for r in self.registered() if r["id"] == other][0]["expires_at"]

        def record():
            self.ok("state.py", "consult", ID, FIRST["ts"])
            self.ok("state.py", "ack-expired", other, ended)
            self.ok("register.py", "add", link(2))
        code, _, _ = self.precheck_while(record)
        self.assertFalse(self.waited)
        p = self.state("progress.json")
        self.assertEqual((code, "consult_until" in p[ID], p[other]["expiry_reported"]), (1, True, ended))
        self.assertIn(link(2), [r["url"] for r in self.registered()])

    def test_a_read_of_the_agent_waits(self):
        self.threads({ID: [PARENT, FIRST]})
        with mock.patch.object(slack, "READING_SECONDS", 0.1), state_writer.reading(self.home, 0):
            code, _, err = self.main(slack, "read", ID)
        self.assertEqual((code, self.calls("read_thread")), (1, []))
        self.assertIn("refused: another process holds", err)


class HeldLock(Race):
    """Another process keeps state.lock."""

    def setUp(self):
        super().setUp()
        wait = mock.patch.object(state_writer, "LOCK_SECONDS", 0.1)
        wait.start()
        self.addCleanup(wait.stop)

    @contextlib.contextmanager
    def held(self):
        with open(os.path.join(self.home, STATE, "state.lock"), "a", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def saved(self):
        found = {}
        for folder, _, names in os.walk(os.path.join(self.home, STATE)):
            for name in names:
                path = os.path.join(folder, name)
                with open(path, encoding="utf-8") as f:
                    found[path] = f.read(), os.path.getmtime(path) if name == "pending.json" else None
        return found

    def test_a_command_gives_up_and_writes_nothing(self):
        self.wake(FIRST)
        self.sit_still()
        before = self.saved()
        with self.held():
            for script, *args in (
                    (precheck,), (state_command, "handled", ID, FIRST["ts"]), (state_command, "consult", ID, FIRST["ts"]),
                    (state_command, "ack-expired", ID, LONG_AGO), (state_command, "ack-stopped", ID, LONG_AGO),
                    (state_command, "done", LONG_AGO), (slack, "read", ID), (slack, "files", ID),
                    (slack, "post", ID, "--text-file", self.fixture, "--from", FIRST["ts"],
                        "--up-to", FIRST["ts"]),
                    (register, "add", LINK), (register, "stop", LINK)):
                with self.subTest(command=(script.__name__, *args)):
                    code, out, err = self.main(script, *args)
                    self.assertEqual(code, 1, err)
                    self.assertIn("busy: another process holds" if script is precheck
                                  else "refused: another process holds", out if script is precheck else err)
            self.assertEqual(self.main(state_command, "show")[0], 0)
            self.assertEqual(self.main(register, "list")[0], 0)
        saved = self.saved()
        self.assertEqual({k: saved[k] for k in before}, before)
        self.assertEqual(self.calls("post_reply"), [])

    @contextlib.contextmanager
    def full_disk(self):
        with mock.patch.object(state_writer._Writer, "write_progress", side_effect=OSError(28, "No space left")):
            yield

    def test_a_reply_that_cannot_be_recorded_says_that_it_is_in_the_thread(self):
        path = os.path.join(self.home, "the reply.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write("answer")
        for failing in (self.held, self.full_disk):
            for no_ts in (False, True):
                with self.subTest(failing=failing.__name__, no_ts=no_ts):
                    self.start_over()
                    self.threads({ID: [PARENT, FIRST]}, no_ts=no_ts)
                    self.assertEqual(self.precheck().returncode, 0)
                    self.records_it_later(path, failing)

    def records_it_later(self, path, failing):
        posts = len(self.calls("post_reply"))
        with contextlib.ExitStack() as after:
            run_adapter = hierophant.run_adapter

            def post_then_fail(*args):
                out = run_adapter(*args)
                after.enter_context(failing())
                return out
            with mock.patch.object(hierophant, "run_adapter", post_then_fail):
                code, _, err = self.main(slack, "post", ID, "--text-file", path, "--from", FIRST["ts"],
                                         "--up-to", FIRST["ts"])
        self.assertEqual((code, len(self.calls("post_reply")) - posts), (1, 1))
        self.assertIn("the reply is in the thread, but progress.json has no record of it", err)
        command = shlex.split(err.strip().split("run state.py ")[1])
        self.assertEqual(command[:3], ["handled", ID, FIRST["ts"]])
        self.ok("state.py", *command)
        self.end_run()
        self.age(changed_at=30, read_at=30)
        self.assertEqual(self.precheck().returncode, 1, "neither the message nor the reply wakes the agent")
        [last] = [m for m in self.mirror() if m["text"] == "answer"]
        self.assertIn(last["ts"], self.state("progress.json")[ID]["posted"])

    def mirror(self):
        return self.state(os.path.join("mirror", f"{ID}.json"))["messages"]

    def test_a_writer_is_of_no_use_after_its_lock(self):
        with state_writer.locked(self.home) as writer:
            pass
        for write in (lambda: writer.write_threads([]), lambda: writer.write_pending(None), writer.touch_pending,
                      writer.delete_files):
            with self.assertRaisesRegex(RuntimeError, "written after the lock was released"):
                write()


if __name__ == "__main__":
    unittest.main()
