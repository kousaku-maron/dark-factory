"""What was posted before the deadline still gets its one answer after it, such as when the agent could not run until then,
and the owner is always told that the registration ended."""
import datetime
import json
import os
import re
import unittest
from unittest import mock

from test_hierophant_green import HERE, ID, LINK, PARENT, SCRIPTS, Home, link
from test_one_reply import OneReply

import hierophant  # test_state_writer, which test_one_reply imports, puts scripts/ on sys.path
import slack
import state_writer

SKILL = os.path.join(os.path.dirname(SCRIPTS), "skills", "hierophant-green", "SKILL.md")


class LastAnswer(OneReply):
    def setUp(self):
        super().setUp()
        self.first = self.asked(100, "question?")

    def agent_down(self, *messages, hours=5):
        """The first question woke a run that never started, and its pending.json is old by now."""
        self.registered_hours_ago(self.first, hours=hours)
        self.sit_still()
        self.threads({ID: [PARENT, self.first, *messages]})

    def end(self, minutes_ago=20):
        self.expire(ago=datetime.timedelta(minutes=minutes_ago))

    def woken_for(self):
        """(the messages to answer, the expiries to tell) of the run that the precheck wakes now, or None."""
        if self.precheck().returncode:
            return None
        return self.new_texts(), [r["id"] for r in self.state("pending.json")["expired"]]

    def assert_over(self):
        """The next run tells the owner of the expiry, and after that nothing wakes one."""
        self.assertEqual(self.woken_for(), ([], [ID]))
        self.ack_expired()
        self.end_run()
        self.assertIsNone(self.woken_for())

    def test_a_question_that_waited_past_the_deadline_is_answered_once_and_then_it_ends(self):
        self.agent_down()
        self.end()
        self.assertEqual(self.woken_for(), (["question?"], []))
        self.assertEqual(self.answer(self.first).returncode, 0)
        self.assertEqual((self.answer(self.first, text="again").returncode, self.replies()), (1, ["answer"]))
        self.end_run()
        self.assert_over()
        self.assertEqual(self.replies(), ["answer"])

    def test_all_that_was_asked_before_the_deadline_is_answered_together_and_nothing_after_it(self):
        second, late = self.asked(21, "asked right before it?"), self.asked(19, "asked after it?")
        self.agent_down(second, late)
        self.end()
        self.assertEqual(self.woken_for(), (["question?", "asked right before it?"], []))
        self.assertEqual(self.answer(self.first, late).returncode, 1, "that would answer the late one")
        self.assertEqual(self.answer(self.first, second).returncode, 0)
        refused = self.answer(late)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("the registration expired", refused.stderr)
        self.end_run()
        self.assert_over()
        self.assertEqual(self.replies(), ["answer"])

    def test_a_question_that_needs_no_reply_ends_it_too(self):
        self.agent_down()
        self.end()
        self.assertEqual(self.woken_for(), (["question?"], []))
        self.ok("state.py", "handled", ID, self.first["ts"])
        self.end_run()
        self.assert_over()

    def test_a_run_woken_before_the_deadline_can_answer_after_it(self):
        self.registered_hours_ago(self.first)
        self.end(minutes_ago=1)
        self.assertEqual((self.answer(self.first).returncode, self.replies()), (0, ["answer"]))
        self.end_run()
        self.assert_over()

    def test_a_question_nobody_read_before_the_deadline_is_answered(self):
        self.registered_hours_ago(self.first)
        self.assertEqual(self.answer(self.first).returncode, 0)
        self.end_run()
        with open(self.fixture, encoding="utf-8") as f:
            thread = json.load(f)["threads"][ID]
        self.threads({ID: [*thread, self.asked(2, "asked right before it?")]})
        self.age(read_at=5, changed_at=5)
        self.end(minutes_ago=1)
        self.fail_op("read_thread", kind="rate_limited", message="ratelimited", times=1)
        self.assertIsNone(self.woken_for(), "nobody knows yet whether something is left to answer")
        self.assertEqual(self.woken_for(), (["asked right before it?"], []))

    def test_a_thread_that_cannot_be_read_after_the_deadline_is_told_to_the_owner(self):
        self.agent_down(self.asked(10, "asked after it?"))
        self.end()
        self.fail_op("read_thread", message="timed out", times=hierophant.MAX_FAILURES)
        for _ in range(hierophant.MAX_FAILURES - 1):
            self.assertIsNone(self.woken_for())
        self.assertEqual(self.woken_for(), ([], []))
        self.assertEqual([e["id"] for e in self.state("pending.json")["stopped"]], [ID])
        self.ok("slack.py", "read", ID)
        self.assertEqual(self.unanswered(), {ID: ["question?"]})

    def test_a_registration_the_owner_stopped_answers_nothing(self):
        for woken in (False, True):
            with self.subTest(woken=woken):
                self.start_over()
                self.agent_down()
                self.end()
                if woken:
                    self.assertEqual(self.woken_for(), (["question?"], []))
                self.ok("register.py", "stop", LINK)
                refused = self.answer(self.first)
                self.assertEqual((refused.returncode, self.replies()), (1, []))
                self.assertIn("no such registration", refused.stderr)
                if woken:
                    self.end_run()
                else:
                    self.sit_still()
                self.assertIsNone(self.woken_for())

    def test_stopped_while_the_reply_is_sent_nothing_is_posted(self):
        self.agent_down()
        self.end()
        self.assertEqual(self.woken_for(), (["question?"], []))
        refusals = []

        def stop():
            refusals.append(hierophant.post_refusal(self.home, *ID.split("-")))
            self.ok("register.py", "stop", LINK)
            refusals.append(hierophant.post_refusal(self.home, *ID.split("-")))
        self.while_posting(stop, self.first)
        self.assertIsNone(refusals[0], "the adapter asks this right before it sends")
        self.assertIn("not registered", refusals[1])

    def test_a_day_after_the_deadline_the_question_goes_to_the_owner(self):
        self.first = self.asked(26 * 60, "question?")
        self.agent_down(hours=30)
        self.end(minutes_ago=24 * 60 + 1)
        self.assertEqual(self.woken_for(), ([], [ID]))
        self.assertEqual(self.unanswered(), {ID: ["question?"]})
        refused = self.answer(self.first)
        self.assertEqual((refused.returncode, self.replies()), (1, []))
        self.assertIn("the registration expired", refused.stderr)

    def test_once_the_owner_was_told_that_it_ended_nothing_is_posted(self):
        self.agent_down()
        self.end()
        self.assertEqual(self.woken_for(), (["question?"], []))
        self.ack_expired()
        self.assertEqual((self.answer(self.first).returncode, self.replies()), (1, []))
        self.end_run()
        self.assertIsNone(self.woken_for())

    def test_a_follow_up_is_not_posted_after_the_deadline(self):
        self.registered_hours_ago(self.first)
        self.assertEqual(self.answer(self.first, text="I will check").returncode, 0)
        self.end(minutes_ago=1)
        late = self.run_script("slack.py", "post", ID, "--text-file", self.reply("Friday"), "--follow-up",
                               self.first["ts"])
        self.assertEqual((late.returncode, self.replies()), (1, ["I will check"]))
        self.assertIn("the registration expired", late.stderr)

    def test_a_reply_nobody_knows_the_end_of_is_not_posted_twice(self):
        for posted in (False, True):
            with self.subTest(posted=posted):
                self.start_over()
                self.registered_hours_ago(self.first)
                self.end(minutes_ago=1)
                self.threads({ID: [PARENT, self.first, self.asked(0, "asked after it?")]})
                self.lost(self.first, posted=posted)
                if posted:
                    self.assert_over()
                else:
                    self.assertIsNone(self.woken_for(), "it may still arrive")
                    self.later(minutes=11)
                    self.assertEqual(self.woken_for(), (["question?"], []))
                    self.assertEqual(self.answer(self.first).returncode, 0)
                self.assertEqual(self.replies(), ["answer"])

    def test_the_answer_of_the_consult_bot_is_posted_after_the_deadline(self):
        self.registered_hours_ago(self.first)
        self.ok("state.py", "consult", ID, self.first["ts"])
        self.end_run()
        self.end(minutes_ago=1)
        self.assertIsNone(self.woken_for(), "a run waits for the answer")
        self.assertEqual((self.answer(self.first).returncode, self.replies()), (0, ["answer"]))
        self.assert_over()

    def test_a_consult_wait_that_ends_with_no_answer_wakes_a_run(self):
        self.registered_hours_ago(self.first)
        self.ok("state.py", "consult", ID, self.first["ts"])
        self.end_run()
        self.end(minutes_ago=1)
        self.age(consult_until=121)
        self.assertEqual(self.woken_for(), (["question?"], []))

    def test_a_late_answer_that_slack_will_never_take_is_told_to_the_owner_with_all_that_waits(self):
        self.registered_hours_ago(self.first)
        self.threads({ID: [PARENT, self.first, self.asked(2, "asked right before it?")]})
        self.age(read_at=5, changed_at=5)
        self.end(minutes_ago=1)
        self.fail_op("post_reply", kind="permanent", message="is_archived")
        self.assertEqual(self.answer(self.first).returncode, 1)
        self.end_run()
        self.assertEqual(self.woken_for(), ([], []))
        [stopped] = self.state("pending.json")["stopped"]
        self.assertIn("is_archived", stopped["reason"])
        self.ok("slack.py", "read", ID)
        self.assertEqual(self.unanswered(), {ID: ["question?", "asked right before it?"]})
        self.ack_stopped()
        self.end_run()
        self.assertIsNone(self.woken_for())

    def test_a_late_answer_that_slack_refused_for_now_is_tried_again(self):
        self.agent_down()
        self.end()
        self.assertEqual(self.woken_for(), (["question?"], []))
        self.fail_op("post_reply", kind="rate_limited", message="ratelimited", times=1)
        self.assertEqual(self.answer(self.first).returncode, 1)
        self.end_run()
        self.assertEqual(self.woken_for(), (["question?"], []))
        self.assertEqual(self.answer(self.first).returncode, 0)

    def test_the_second_of_two_runs_is_told_that_the_first_answered(self):
        self.registered_hours_ago(self.first)
        self.end(minutes_ago=1)
        self.assertEqual(self.answer(self.first).returncode, 0)
        late = self.answer(self.first, text="again")
        self.assertEqual((late.returncode, self.replies()), (1, ["answer"]))
        self.assertIn("were answered meanwhile", late.stderr)

    def test_a_message_posted_after_the_deadline_while_the_precheck_reads_wakes_nobody(self):
        self.registered_hours_ago(self.first)
        self.end_run()
        self.threads({ID: [PARENT, self.first, self.asked(-1, "asked after it?")]})
        self.expire(ago=datetime.timedelta(seconds=-30))
        self.assertEqual(self.woken_for(), (["question?"], []))

    def test_registering_again_tells_which_messages_get_no_answer(self):
        self.registered_hours_ago(self.first)
        self.ok("state.py", "consult", ID, self.first["ts"])
        self.end_run()
        self.assertNotIn("no answer", self.ok("register.py", "add", LINK).stdout, "an extension goes on waiting")
        self.end(minutes_ago=1)
        told = self.ok("register.py", "add", LINK).stdout
        self.assertIn(f"/p{self.first['ts'].replace('.', '')}?thread_ts=", told)
        self.assertNotIn("the owner's own", told)
        self.assertNotIn("no answer", self.ok("register.py", "add", LINK).stdout)

    def assert_named_until_the_end_is_told(self, end, ack):
        """Registering again after that end names the question, unless the owner was told of the end by then."""
        for owner_told in (False, True):
            with self.subTest(owner_told=owner_told):
                self.start_over()
                end()
                if owner_told:
                    self.assertEqual(self.precheck().returncode, 0)
                    ack()
                    self.end_run()
                told = self.ok("register.py", "add", LINK).stdout
                self.assertEqual(f"/p{self.first['ts'].replace('.', '')}?thread_ts=" in told, not owner_told, told)

    def test_registering_again_days_after_the_deadline_tells_which_messages_get_no_answer(self):
        for days in (1, 3):
            with self.subTest(days=days):
                self.first = self.asked((days * 24 + 2) * 60, "question?")

                def end():
                    self.agent_down(hours=days * 24 + 6)
                    self.end(minutes_ago=days * 24 * 60 + 5)
                self.assert_named_until_the_end_is_told(end, self.ack_expired)

    def test_registering_again_after_a_stop_tells_which_messages_get_no_answer(self):
        def end():
            self.agent_down()
            self.end()
            self.fail_op("read_thread", kind="permanent", message="channel_not_found")
            self.assertEqual(self.precheck().returncode, 0)
            self.assertEqual([e["id"] for e in self.state("pending.json")["stopped"]], [ID])
            self.sit_still()
        self.assert_named_until_the_end_is_told(end, self.ack_stopped)

    def test_registering_again_through_another_slack_link_tells_which_messages_get_no_answer(self):
        may_be_own = "may be the owner's own"
        path = os.path.join(self.home, "config", "automations", "hierophant-green.yaml")
        other_adapter = os.path.join(self.home, "other_adapter.py")
        os.symlink(os.path.join(HERE, "fake_slack.py"), other_adapter)
        for reply_to_owner in ("true", "false"):
            for link_now in (f'adapter: "{other_adapter}"',
                             f'adapter: "{os.path.join(HERE, "fake_slack.py")}"\n      link_name: "other"'):
                with self.subTest(link_now=link_now, reply_to_owner=reply_to_owner):
                    self.config(max_active=5, reply_to_owner=reply_to_owner)
                    self.start_over()
                    self.agent_down()
                    self.fail_op("read_thread", kind="permanent", message="channel_not_found")
                    self.assertEqual(self.precheck().returncode, 0)
                    self.assertIn("stopped", self.state("progress.json")[ID])
                    self.sit_still()
                    self.end()
                    with open(path, encoding="utf-8") as f:
                        config = f.read()
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(re.sub(r'adapter: ".*"', lambda _: link_now, config))
                    told = self.ok("register.py", "add", LINK).stdout
                    self.assertIn(f"/p{self.first['ts'].replace('.', '')}?thread_ts=", told)
                    self.assertEqual(may_be_own in told, reply_to_owner == "false", told)

    def test_a_late_reply_with_no_ts_leaves_the_other_question_from_before_the_deadline(self):
        self.registered_hours_ago(self.first)
        second = self.asked(2, "asked right before it?")
        self.threads({ID: [PARENT, self.first, second, self.asked(0, "asked after it?")]}, no_ts=True)
        self.age(read_at=5, changed_at=5)
        self.end(minutes_ago=1)
        self.assertEqual(self.answer(self.first).returncode, 0)
        self.end_run()
        self.assertEqual(self.woken_for(), (["asked right before it?"], []))
        self.assertEqual(self.answer(second, text="the other").returncode, 0)
        self.end_run()
        self.assert_over()

    def test_a_read_that_began_before_the_deadline_does_not_count_as_one_after_it(self):
        self.threads({ID: [PARENT]})
        began, ended = hierophant.now(), hierophant.now() + datetime.timedelta(minutes=4)
        clock, run_adapter = [began], hierophant.run_adapter

        def slowly(*args):
            clock[0] = ended
            return run_adapter(*args)
        with mock.patch.object(hierophant, "now", lambda: clock[0]), \
                mock.patch.object(hierophant, "run_adapter", slowly):
            self.assertEqual(self.main(slack, "read", ID)[0], 0)
        self.assertEqual(self.state("progress.json")[ID]["read_at"], hierophant.iso(began))


class EndIsTold(OneReply):
    """A registration that ended stays until the owner was told, however long that takes."""

    def write_another(self, n=1):
        self.ok("register.py", "add", link(n))

    def test_an_expiry(self):
        self.expire(ago=datetime.timedelta(days=3))
        self.write_another()
        self.ok("register.py", "stop", link(1))
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual([r["id"] for r in self.state("pending.json")["expired"]], [ID])
        self.ack_expired()
        self.end_run()
        self.write_another()
        self.assertEqual([r["url"] for r in self.registered()], [link(1)])

    def test_a_stop(self):
        self.fail_op("read_thread", message="channel_not_found")
        self.assertEqual(self.precheck().returncode, 0)
        self.end_run()
        self.expire(ago=datetime.timedelta(days=3))
        self.write_another()
        self.assertEqual(self.precheck().returncode, 0)
        self.assertIn(ID, [e["id"] for e in self.state("pending.json")["stopped"]])
        self.ack_stopped()
        self.write_another(2)
        self.assertNotIn(LINK, [r["url"] for r in self.registered()])

    def test_a_lost_follow_up(self):
        self.expire(ago=datetime.timedelta(days=3))
        lost = {"up_to": "1.0", "at": "1.0", "text": "Friday"}
        self.save("progress.json", {ID: {"expiry_reported": self.registered()[0]["expires_at"],
                                         "lost_follow_ups": [lost]}})
        self.write_another()
        self.assertEqual(self.precheck().returncode, 0)
        self.assertEqual([e["text"] for e in self.state("pending.json")["lost_follow_ups"]], ["Friday"])
        self.ok("state.py", "ack-lost", ID, "1.0")
        self.write_another(2)
        self.assertNotIn(LINK, [r["url"] for r in self.registered()])


class ManualRun(Home):
    """A manual Run now reads what the precheck prints, as step 0 of SKILL.md says."""

    def test_only_nothing_new_means_that_there_is_nothing_to_do(self):
        self.ok("register.py", "add", LINK)
        nothing = self.precheck()
        with state_writer.reading(self.home, 0):
            busy = self.precheck()
        self.assertEqual([(r.returncode, r.stdout.strip()) for r in (nothing, busy)],
                         [(1, "nothing new"), (1, "busy: another precheck is reading")])
        with open(SKILL, encoding="utf-8") as f:
            step = f.read().split("\n## 0. ")[1].split("\n## ")[0]
        [finish] = re.findall(r"[^.]*nothing to do: finish\.", step)
        self.assertIn("`nothing new`", finish)
        self.assertNotIn("busy", finish)
        self.assertRegex(step, r"`busy:`[^.]*(wait a minute|a minute later)")


if __name__ == "__main__":
    unittest.main()
