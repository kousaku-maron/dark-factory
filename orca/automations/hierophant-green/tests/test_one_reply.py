"""A message gets one reply, also when two runs answer it at the same time, or when a run dies while it posts."""
import datetime
import json
import os
import shlex
import signal
import sys
import time
import unittest
from unittest import mock

from test_hierophant_green import ALICE, HERE, ID, LINK, OWNER, PARENT, msg
from test_state_writer import FIRST, SECOND, Race

import hierophant  # test_state_writer puts scripts/ on sys.path
import slack

TOO_LATE = hierophant.LAST_ANSWER + datetime.timedelta(minutes=1)  # this long after the deadline nothing is answered


class OneReply(Race):
    def reply(self, text="answer"):
        path = os.path.join(self.home, f"{text[:20]}.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def command(self, first=FIRST, last=None, text="answer"):
        return ("slack.py", "post", ID, "--text-file", self.reply(text), "--from", first["ts"],
                "--up-to", (last or first)["ts"])

    def answer(self, *args, **more):
        return self.run_script(*self.command(*args, **more))

    def replies(self):
        with open(self.fixture, encoding="utf-8") as f:
            return [m["text"] for m in json.load(f)["threads"][ID] if m["user"] == OWNER and m != PARENT]

    def later(self, minutes):
        """Moves what the thread's progress and pending.json tell of the time back."""
        progress = self.state("progress.json")
        if "posting" in progress[ID]:
            progress[ID]["posting"]["at"] = f"{float(progress[ID]['posting']['at']) - minutes * 60:.6f}"
        for lost in progress[ID].get("lost_follow_ups", ()):
            lost["at"] = f"{float(lost['at']) - minutes * 60:.6f}"
        if "unmatched_reply" in progress[ID]:
            at = hierophant.parse_iso(progress[ID]["unmatched_reply"]["at"]) - datetime.timedelta(minutes=minutes)
            progress[ID]["unmatched_reply"]["at"] = hierophant.iso(at)
        self.save("progress.json", progress)
        self.age(read_at=minutes, changed_at=minutes)
        if self.state("pending.json"):
            self.save("pending.json", self.state("pending.json"), minutes_old=minutes)

    def while_posting(self, act, *args, **more):
        """main(slack post), where act runs while the adapter posts, before the reply is in the thread."""
        run_adapter = hierophant.run_adapter

        def slowly(home, cfg, reg, op, payload):
            with mock.patch.object(hierophant, "run_adapter", run_adapter):
                act()
            return run_adapter(home, cfg, reg, op, payload)
        with mock.patch.object(hierophant, "run_adapter", slowly):
            return self.main(slack, *self.command(*args, **more)[1:])

    def killed(self, command=None, *, after_post):
        """Kills a run's slack.py post while its adapter runs, before or after the reply is in the thread."""
        adapter = os.path.join(self.home, "killing_adapter.py")
        with open(adapter, "w", encoding="utf-8") as f:
            f.write(f"""#!{sys.executable}
import os, signal, subprocess, sys
if sys.argv[-1] != "post_reply" or {after_post}:
    code = subprocess.run([sys.executable, {os.path.join(HERE, "fake_slack.py")!r}, *sys.argv[1:]]).returncode
if sys.argv[-1] == "post_reply":
    os.kill(os.getppid(), signal.SIGKILL)
    sys.exit(1)
sys.exit(code)
""")
        os.chmod(adapter, 0o755)
        config = os.path.join(self.home, "config", "automations", "hierophant-green.yaml")
        with open(config, encoding="utf-8") as f:
            before = f.read()
        with open(config, "w", encoding="utf-8") as f:
            f.write(before.replace(os.path.join(HERE, "fake_slack.py"), adapter))
        self.assertEqual(self.run_script(*(command or self.command())).returncode, -signal.SIGKILL)
        with open(config, "w", encoding="utf-8") as f:
            f.write(before)

    def asked(self, minutes_ago, text, user=ALICE):
        return dict(msg(0, user, text), ts=f"{time.time() - minutes_ago * 60:.6f}")

    def registered_hours_ago(self, *messages, hours=5):
        """A run that these messages woke, in a thread registered hours ago, so that the deadline can come after them."""
        threads = self.state("threads.json")
        threads["threads"][0]["created_at"] = hierophant.iso(hierophant.now() - datetime.timedelta(hours=hours))
        self.save("threads.json", threads)
        self.wake(*messages)

    def unanswered(self):
        return {k: [m["text"] for m in v]
                for k, v in json.loads(self.ok("state.py", "show").stdout)["unanswered"].items()}

    def lost(self, message=FIRST, *, posted):
        """A run whose adapter fails with no word on whether the reply to the message is in the thread."""
        run_adapter = hierophant.run_adapter

        def lose(*args):
            if posted:
                run_adapter(*args)
            raise hierophant.AdapterError("adapter", "cannot run it: timed out after 120 seconds")
        if self.state("pending.json") is None:
            self.wake(message)
        with mock.patch.object(hierophant, "run_adapter", lose):
            code, _, err = self.main(slack, *self.command(message)[1:])
        self.assertEqual(code, 1)
        self.assertIn("nobody knows whether the reply is in the thread", err)
        self.end_run()


class TwoRuns(OneReply):
    def test_only_one_of_two_that_post_at_the_same_time_does(self):
        self.wake(FIRST)
        ended = self.race(self.command(), "progress.json", self.command(text="another answer"))
        self.assertEqual((self.replies(), [r.returncode for r in ended]), (["answer"], [0, 1]))

    def test_the_second_posts_nothing_while_the_first_waits_for_slack(self):
        self.wake(FIRST)
        late = []
        code, _, _ = self.while_posting(lambda: late.append(self.answer(text="another answer")))
        self.assertEqual((code, late[0].returncode, self.replies()), (0, 1, ["answer"]))
        self.assertEqual(late[0].stderr, f"refused: {ID}: another post to this thread is not settled yet; nothing was "
                                         "posted\n")

    def test_the_second_posts_nothing_after_the_first_did(self):
        self.wake(FIRST)
        self.assertEqual(self.answer().returncode, 0)
        late = self.answer(text="another answer")
        self.assertEqual((late.returncode, self.replies()), (1, ["answer"]))
        self.assertEqual(late.stderr, f"refused: {ID}: the messages up to {FIRST['ts']} were answered meanwhile, or need "
                                      "no answer; nothing was posted\n")

    def test_a_run_with_a_newer_message_answers_only_that_one(self):
        for no_ts in (False, True):
            with self.subTest(no_ts=no_ts):
                self.start_over()
                self.wake(FIRST)
                self.sit_still()
                self.threads({ID: [PARENT, FIRST, SECOND]}, no_ts=no_ts)
                self.assertEqual(self.precheck().returncode, 0)
                self.assertEqual(self.answer(FIRST).returncode, 0)
                self.assertEqual(self.answer(FIRST, SECOND, text="both").returncode, 1)
                self.assertEqual(self.answer(SECOND, text="the newer").returncode, 0)
                self.assertEqual(self.replies(), ["answer", "the newer"])

    def test_the_precheck_wakes_nobody_while_a_run_posts(self):
        self.wake(FIRST)
        self.sit_still()
        codes = []
        self.while_posting(lambda: (self.sit_still(), codes.append(self.precheck().returncode)))
        self.assertEqual(codes, [1])

    def test_a_follow_up_adds_the_answer_that_the_reply_promised(self):
        self.wake(FIRST)
        self.assertEqual(self.answer(text="I will check").returncode, 0)
        self.end_run()
        self.ok("slack.py", "post", ID, "--text-file", self.reply("Friday"), "--follow-up", FIRST["ts"])
        self.assertEqual(self.replies(), ["I will check", "Friday"])
        self.later(minutes=30)
        self.assertEqual(self.precheck().returncode, 1)


class Dies(OneReply):
    """A run dies, or loses Slack's answer, while it posts."""

    def test_before_the_post_the_question_wakes_the_next_run_which_answers_it(self):
        for waiting in (False, True):
            with self.subTest(waiting=waiting):
                self.start_over()
                self.wake(FIRST)
                if waiting:
                    self.ok("state.py", "consult", ID, FIRST["ts"])
                self.killed(after_post=False)
                self.assertEqual((self.answer().returncode, self.replies()), (1, []), "it may be posting still")
                self.later(minutes=25)
                self.assertEqual(self.precheck().returncode, 0)
                self.assertEqual(self.new_texts(), ["question?"])
                self.assertEqual((self.answer().returncode, self.replies()), (0, ["answer"]))

    def test_after_the_post_nobody_answers_again(self):
        self.wake(FIRST)
        self.killed(after_post=True)
        self.later(minutes=25)
        self.assertEqual(self.precheck().returncode, 1)
        self.assertEqual((self.answer().returncode, self.replies()), (1, ["answer"]))
        self.end_run()
        self.threads({ID: [PARENT, FIRST, msg(9, ALICE, "one more?")]})
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual(self.new_texts(), ["one more?"])

    def answer_through(self, script):
        """main(slack post) with an adapter that only runs this shell script."""
        adapter = os.path.join(self.home, "own_adapter.sh")
        with open(adapter, "w", encoding="utf-8") as f:
            f.write(f"#!/bin/sh\ncat >/dev/null\n{script}\n")
        os.chmod(adapter, 0o755)
        with mock.patch.object(hierophant, "adapter_command", lambda home, name: [adapter]):
            return self.main(slack, *self.command()[1:])

    def asked_after_registration(self, text, user=ALICE):
        """Moves the registration to after FIRST, which the tests post 20 minutes ahead, and posts a message after it."""
        threads = self.state("threads.json")
        created = datetime.datetime.fromtimestamp(float(SECOND["ts"]), datetime.timezone.utc)
        threads["threads"][0]["created_at"] = hierophant.iso(created)
        self.save("threads.json", threads)
        self.threads({ID: [PARENT, FIRST, msg(9, user, text)]})

    def registered_again(self):
        self.ok("register.py", "stop", LINK)
        self.ok("register.py", "add", LINK)

    def test_a_lost_answer_is_found_by_the_next_read(self):
        self.lost(posted=True)
        self.assertEqual(self.precheck().returncode, 1)
        p = self.state("progress.json")[ID]
        self.assertEqual((p["handled_ts"], len(p["posted"]), "posting" in p), (FIRST["ts"], 1, False))

    def test_a_reply_that_is_not_there_is_posted_after_10_minutes(self):
        self.lost(posted=False)
        self.assertEqual(self.precheck().returncode, 1, "it may still arrive")
        self.later(minutes=11)
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual((self.answer().returncode, self.replies()), (0, ["answer"]))
        self.assertEqual(len(self.calls("post_reply")), 1)

    def test_a_lost_follow_up_is_left_to_the_owner(self):
        self.wake(FIRST)
        self.assertEqual(self.answer(text="I will check").returncode, 0)
        self.end_run()
        self.fail_op("post_reply", kind="adapter", message="timed out")
        lost = self.run_script("slack.py", "post", ID, "--text-file", self.reply("Friday"), "--follow-up", FIRST["ts"])
        self.assertEqual(lost.returncode, 1)
        self.assertIn("no run posts a follow-up again, so say it on the thread's Orca item", lost.stderr)
        self.ok("state.py", "ack-lost", ID, self.state("progress.json")[ID]["posting"]["at"])
        self.later(minutes=11)
        self.assertEqual(self.precheck().returncode, 1)
        self.assertNotIn("posting", self.state("progress.json")[ID])

    def test_the_same_words_from_someone_else_or_from_before_the_question_are_not_the_reply(self):
        self.lost(posted=False)
        before = {"ts": f"{float(FIRST['ts']) - 1:.6f}", "user": OWNER, "text": "answer"}
        self.threads({ID: [PARENT, before, FIRST, dict(SECOND, text="answer")]})
        self.save(os.path.join("mirror", f"{ID}.json"), {"messages": []})
        self.later(minutes=11)
        self.assertEqual(self.precheck().returncode, 0)
        self.assertIn("question?", self.new_texts())

    def test_what_slack_refused_can_be_posted_again_at_once(self):
        for kind, message in (("rate_limited", "ratelimited"), ("permanent", "is_archived"), ("refused", "expired")):
            with self.subTest(kind=kind):
                self.start_over()
                self.wake(FIRST)
                self.fail_op("post_reply", kind=kind, message=message, times=1)
                self.assertEqual(self.answer().returncode, 1)
                self.end_run()
                self.assertEqual(self.precheck().returncode, 0)
                self.assertEqual((self.answer().returncode, self.replies()), (0, ["answer"]))

    def test_what_an_adapter_of_your_own_refused_in_words_can_be_posted_again_at_once(self):
        for error in ({"kind": "adapter", "message": "ratelimited"}, {"message": "channel_not_found"}):
            with self.subTest(error=error):
                self.start_over()
                self.wake(FIRST)
                code, _, err = self.answer_through(f"echo {shlex.quote(json.dumps({'error': error}))}; exit 1")
                self.assertEqual((code, err.split(":")[0]), (1, "refused"))
                self.end_run()
                self.assertEqual(self.precheck().returncode, 0)
                self.assertEqual((self.answer().returncode, self.replies()), (0, ["answer"]))

    def test_an_adapter_that_ends_without_an_answer_may_have_posted_whatever_it_said_last(self):
        self.wake(FIRST)
        code, _, err = self.answer_through("echo 'HTTP 429 Too Many Requests' >&2; exit 1")
        self.assertEqual(code, 1)
        self.assertIn("nobody knows whether the reply is in the thread", err)
        self.end_run()
        self.assertEqual(self.precheck().returncode, 1)

    def test_a_new_registration_does_not_wait_for_a_lost_post(self):
        self.lost(posted=False)
        self.registered_again()
        self.asked_after_registration("new question?")
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual(self.new_texts(), ["new question?"])
        self.assertEqual(self.answer(text="late").returncode, 1, "the messages from before it are settled")
        new = self.state("pending.json")["threads"][0]["new"][0]
        self.assertEqual((self.answer(new, text="the new answer").returncode, self.replies()), (0, ["the new answer"]))

    def test_a_lost_reply_that_shows_up_after_a_new_registration_wakes_nobody(self):
        self.lost(posted=False)
        self.registered_again()
        self.asked_after_registration("answer", user=OWNER)
        self.assertEqual(self.precheck().returncode, 1)
        self.assertEqual(len(self.state("progress.json")[ID]["posted"]), 1)

    def test_a_question_in_the_words_of_a_reply_lost_before_a_new_registration_wakes_a_run(self):
        self.lost(posted=False)
        self.registered_again()
        self.asked_after_registration("Answer?")
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual(self.new_texts(), ["Answer?"])

    def test_a_reply_in_the_words_of_one_lost_before_a_new_registration_is_not_posted_twice(self):
        self.lost(posted=False)
        self.registered_again()
        self.asked_after_registration("new question?")
        self.assertEqual(self.precheck().returncode, 0)
        self.lost(self.state("pending.json")["threads"][0]["new"][0], posted=True)
        self.assertEqual(self.precheck().returncode, 1)
        self.later(minutes=11)
        self.assertEqual((self.precheck().returncode, self.replies()), (1, ["answer"]))

    def test_an_earlier_reply_in_the_same_words_is_not_the_lost_one(self):
        self.wake(FIRST)
        self.assertEqual(self.answer().returncode, 0)
        self.end_run()
        with open(self.fixture, encoding="utf-8") as f:
            earlier = json.load(f)["threads"][ID]
        question = msg(5, ALICE, "one more?")
        self.threads({ID: [*earlier, question]})
        self.assertEqual(self.precheck().returncode, 0)
        self.lost(question, posted=False)
        self.registered_again()
        self.assertEqual(self.precheck().returncode, 1)
        self.threads({ID: [*earlier, question, msg(9, OWNER, "answer")]})
        self.assertEqual(self.precheck().returncode, 1, "its own reply wakes nobody")

    def test_the_owners_same_words_wake_a_run_once_a_lost_reply_can_no_longer_arrive(self):
        self.lost(posted=False)
        self.registered_again()
        self.later(minutes=11)
        self.assertEqual(self.precheck().returncode, 1)
        self.asked_after_registration("answer", user=OWNER)
        self.age(read_at=5)
        self.assertEqual(self.precheck().returncode, 0)

    def test_an_extension_goes_on_waiting_for_a_lost_post(self):
        self.lost(posted=False)
        self.ok("register.py", "add", LINK)
        self.assertEqual(self.precheck().returncode, 1)
        self.assertIn("posting", self.state("progress.json")[ID])

    def test_the_run_that_reports_an_expiry_can_tell_that_a_lost_reply_is_not_there(self):
        for posted in (False, True):
            with self.subTest(posted=posted):
                self.start_over()
                self.lost(posted=posted)
                self.expire(ago=TOO_LATE)
                self.assertEqual(self.precheck().returncode, 0)
                self.assertEqual([r["id"] for r in self.state("pending.json")["expired"]], [ID])
                claim = json.loads(self.ok("state.py", "show").stdout)["progress"][ID]["posting"]
                self.assertEqual((claim["up_to"], claim["text"]), (FIRST["ts"], "answer"))
                read = json.loads(self.ok("slack.py", "read", ID).stdout)
                self.assertEqual([m["text"] for m in read["messages"]], ["parent", "question?"] + ["answer"] * posted)

    def test_the_run_that_reports_an_expiry_is_told_what_a_run_was_too_late_to_answer(self):
        self.lost(posted=False)
        self.later(minutes=11)
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual(self.unanswered(), {}, "that run may still answer it")
        self.expire()
        late = self.answer()
        self.assertEqual(late.returncode, 1)
        self.assertIn("the registration expired", late.stderr)
        self.end_run()
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual(self.unanswered(), {ID: ["question?"]})

    def test_the_run_that_reports_a_stop_is_told_what_no_run_answered(self):
        self.wake(FIRST)
        self.end_run()
        self.fail_op("read_thread", kind="permanent", message="channel_not_found")
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual(self.unanswered(), {ID: ["question?"]})

    def test_the_run_that_reports_an_expiry_is_told_of_no_message_that_is_settled(self):
        for settle in (self.answer, lambda: self.run_script("state.py", "handled", ID, FIRST["ts"])):
            self.start_over()
            self.wake(FIRST)
            self.assertEqual(settle().returncode, 0)
            self.end_run()
            self.expire()
            self.assertEqual(self.precheck().returncode, 0)
            self.assertEqual(self.unanswered(), {})

    def test_the_run_that_reports_an_expiry_is_told_of_the_owners_messages_only_when_they_get_replies(self):
        for reply_to_owner in ("true", "false"):
            with self.subTest(reply_to_owner=reply_to_owner):
                self.config(max_active=5, reply_to_owner=reply_to_owner)
                self.start_over()
                self.wake(dict(FIRST, user=OWNER, text="mine?"), SECOND)
                self.end_run()
                self.expire()
                self.assertEqual(self.precheck().returncode, 0)
                mine = ["mine?"] if reply_to_owner == "true" else []
                self.assertEqual(self.unanswered(), {ID: mine + ["another question?"]})

    def read_and_told(self):
        """What the run that reports the end is told once it has read the thread, as SKILL.md says."""
        self.assertEqual(self.precheck().returncode, 0)
        self.assertTrue(json.loads(self.ok("slack.py", "read", ID).stdout)["complete"])
        return self.unanswered()

    def test_the_run_that_reports_an_expiry_is_told_what_was_asked_during_a_consult_wait(self):
        first, second = self.asked(1600, "question?"), self.asked(1550, "asked while it waits?")
        self.registered_hours_ago(first, hours=30)
        self.ok("state.py", "consult", ID, first["ts"])
        self.end_run()
        self.threads({ID: [PARENT, first, second, self.asked(0, "asked after the deadline?")]})
        self.assertEqual(self.precheck().returncode, 1, "it waits for the consult answer")
        self.expire(ago=TOO_LATE)
        self.assertEqual(self.read_and_told(), {ID: ["question?", "asked while it waits?"]})

    def test_the_run_that_reports_an_expiry_is_told_what_was_asked_during_the_wait_for_a_lost_reply(self):
        for posted in (False, True):
            with self.subTest(posted=posted):
                self.start_over()
                first = self.asked(1600, "question?")
                self.registered_hours_ago(first, hours=30)
                self.lost(first, posted=posted)
                with open(self.fixture, encoding="utf-8") as f:
                    thread = json.load(f)["threads"][ID]
                self.threads({ID: thread + [self.asked(1550, "asked while it waits?")]})
                self.assertEqual(self.precheck().returncode, 1, "it waits for the reply")
                self.expire(ago=TOO_LATE)
                self.assertEqual(self.read_and_told(), {ID: ["question?", "asked while it waits?"]},
                                 "the lost reply itself is no message to answer")

    def test_the_run_that_reports_an_expiry_is_told_what_was_asked_right_before_it(self):
        first = self.asked(100, "question?")
        self.registered_hours_ago(first)
        self.assertEqual(self.answer(first).returncode, 0)
        self.end_run()
        self.threads({ID: [PARENT, first, self.asked(2, "asked too late?")]})
        self.expire()
        self.assertEqual(self.read_and_told(), {ID: ["asked too late?"]})

    def test_the_run_that_reports_a_stop_is_told_what_was_asked_before_it(self):
        first = self.asked(100, "question?")
        self.registered_hours_ago(first)
        self.assertEqual(self.answer(first).returncode, 0)
        self.end_run()
        self.threads({ID: [PARENT, first, self.asked(2, "asked before the stop?"), self.asked(-2, "asked after it?")]})
        self.fail_op("read_thread", kind="permanent", message="channel_not_found", times=1)
        self.assertEqual(self.read_and_told(), {ID: ["asked before the stop?"]})


class LostFollowUp(OneReply):
    """The answer that a reply promised for later does not reach the thread, and no run is left to say so."""

    def follow_up(self, text="Friday"):
        return "slack.py", "post", ID, "--text-file", self.reply(text), "--follow-up", FIRST["ts"]

    def promise(self):
        self.wake(FIRST)
        self.assertEqual(self.answer(text="I will check").returncode, 0)
        self.end_run()

    def promise_and_die(self, *, after_post=False):
        self.promise()
        self.killed(self.follow_up(), after_post=after_post)

    def told(self):
        """The texts of the lost answers that the precheck wakes a run for now."""
        code = self.precheck().returncode
        lost = (self.state("pending.json") or {}).get("lost_follow_ups", [])
        self.assertEqual(code, 0 if lost else 1)
        return [e["text"] for e in lost]

    def ack(self):
        [lost] = self.state("pending.json")["lost_follow_ups"]
        return self.run_script("state.py", "ack-lost", ID, lost["at"])

    def show_in_thread(self, text="Friday"):
        with open(self.fixture, encoding="utf-8") as f:
            messages = json.load(f)["threads"][ID]
        self.threads({ID: [*messages, msg(9, OWNER, text)]})

    def test_wakes_a_run_once_which_posts_nothing(self):
        self.promise_and_die()
        self.assertEqual(self.told(), [], "it may still arrive")
        self.later(minutes=11)
        self.assertEqual(self.told(), ["Friday"])
        [lost] = self.state("pending.json")["lost_follow_ups"]
        self.assertEqual((lost["id"], lost["registration"]["url"], lost["up_to"]), (ID, LINK, FIRST["ts"]))
        self.assertEqual(self.ack().returncode, 0)
        self.end_run()
        self.later(minutes=30)
        self.assertEqual((self.told(), self.replies()), ([], ["I will check"]))

    def test_wakes_the_next_run_too_when_the_one_that_tells_dies(self):
        self.promise_and_die()
        self.later(minutes=11)
        self.assertEqual(self.told(), ["Friday"])
        self.later(minutes=25)
        self.assertEqual(self.told(), ["Friday"])

    def test_in_the_thread_after_all_wakes_nobody(self):
        self.promise_and_die(after_post=True)
        self.later(minutes=11)
        self.assertEqual(self.told(), [])

    def test_that_shows_up_before_the_next_run_tells_wakes_nobody(self):
        self.config(max_active=5, reply_to_owner="false")
        self.promise_and_die()
        self.later(minutes=11)
        self.assertEqual(self.told(), ["Friday"])
        self.show_in_thread()
        self.later(minutes=25)
        self.save("pending.json", None, minutes_old=25)
        self.assertEqual(self.precheck().returncode, 1)

    def test_posted_again_before_the_next_run_tells_wakes_nobody(self):
        self.promise_and_die()
        self.later(minutes=11)
        self.assertEqual(self.told(), ["Friday"])
        self.ok(*self.follow_up())
        self.end_run()
        self.assertEqual(self.told(), [])

    def test_whose_run_lost_the_answer_and_then_died_wakes_a_run(self):
        self.promise()
        self.fail_op("post_reply", kind="adapter", message="timed out")
        self.assertEqual(self.run_script(*self.follow_up()).returncode, 1)
        self.later(minutes=11)
        self.assertEqual(self.told(), ["Friday"])

    def test_is_told_after_a_new_registration_which_does_not_wait_for_it(self):
        self.promise_and_die()
        self.ok("register.py", "stop", LINK)
        self.ok("register.py", "add", LINK)
        self.assertEqual(self.told(), [], "it may still arrive")
        self.later(minutes=11)
        self.assertEqual(self.told(), ["Friday"])

    def test_that_arrives_after_a_new_registration_wakes_nobody(self):
        self.promise_and_die()
        self.ok("register.py", "stop", LINK)
        self.ok("register.py", "add", LINK)
        self.show_in_thread()
        self.assertEqual(self.told(), [])
        self.later(minutes=11)
        self.assertEqual(self.told(), [])

    def test_is_told_after_the_registration_expired(self):
        self.promise_and_die()
        self.later(minutes=11)
        self.assertEqual(self.told(), ["Friday"])
        self.expire()
        self.later(minutes=25)
        self.assertEqual(self.told(), ["Friday"])

    def test_told_with_the_expiry_is_not_told_again_after_a_new_registration(self):
        self.promise_and_die()
        self.expire()
        self.assertEqual(self.precheck().returncode, 0)
        self.ack_expired()
        self.end_run()
        self.ok("register.py", "add", LINK)
        self.later(minutes=11)
        self.assertEqual(self.told(), [])

    def test_told_with_the_stop_is_not_told_again_after_a_new_registration(self):
        self.promise_and_die()
        fixture = json.loads(open(self.fixture, encoding="utf-8").read())["threads"]
        self.fail_op("read_thread", kind="permanent", message="channel_not_found")
        self.assertEqual(self.precheck().returncode, 0)
        self.ack_stopped()
        self.end_run()
        self.threads(fixture)
        self.ok("register.py", "add", LINK)
        self.later(minutes=11)
        self.assertEqual(self.told(), [])

    def test_is_told_while_the_thread_waits_on_the_consult_bot(self):
        self.promise_and_die()
        self.ok("register.py", "stop", LINK)
        self.ok("register.py", "add", LINK)
        progress = self.state("progress.json")
        waits_until = hierophant.now() + datetime.timedelta(hours=2)
        progress[ID]["consult_until"] = hierophant.iso(waits_until)
        self.save("progress.json", progress)
        self.later(minutes=11)
        self.assertEqual(self.told(), ["Friday"])

    def test_told_by_two_runs_is_acknowledged_once(self):
        self.promise_and_die()
        self.later(minutes=11)
        self.assertEqual(self.told(), ["Friday"])
        self.assertEqual(self.ack().returncode, 0)
        late = self.ack()
        self.assertEqual(late.returncode, 1)
        self.assertIn("no lost follow-up", late.stderr)


if __name__ == "__main__":
    unittest.main()
