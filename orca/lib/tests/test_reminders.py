"""The daily reminders on the items of a bot: reminders.py against the fake items of fake_items.py."""
import contextlib
import datetime
import fcntl
import io
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import fake_items  # noqa: E402
import reminders  # noqa: E402

ASKED, OTHER = "もう一度始めますか？", "名前を変えますか？"


def hours_ago(hours):
    return (datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
            - datetime.timedelta(hours=hours)).isoformat()


class Writer:
    def __init__(self, state):
        self.write_stop = lambda content: save(state.stop, content)
        self.write_owner_questions = lambda content: save(state.owner_questions, content)


def save(path, content):
    if content is None:
        with contextlib.suppress(FileNotFoundError):
            os.remove(path)
        return
    with open(path, "w", encoding="utf-8") as f:
        json.dump(content, f)


def read(path):
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


@contextlib.contextmanager
def locked(state):
    with open(state.lock, "a", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield Writer(state)


def reminders_of(home, stands=lambda *_: True):
    state = types.SimpleNamespace(**{name: os.path.join(home, f"{name}.json") for name in ("stop", "owner_questions")},
                                  lock=os.path.join(home, "state.lock"))
    return reminders.Reminders(state, locked, ("stop",), stands)


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        os.symlink(os.path.join(HERE, "fake_items.py"), os.path.join(self.home, "orca"))
        self.reminders = reminders_of(self.home)
        self.state = self.reminders.state
        env = mock.patch.dict(os.environ, PATH=self.home + os.pathsep + os.environ["PATH"],
                              FAKE_ORCA=os.path.join(self.home, "orca.json"), FAKE_ORCA_LOCK=self.state.lock)
        env.start()
        self.addCleanup(env.stop)
        self.items = fake_items.Items(os.environ["FAKE_ORCA"])

    def send(self, code=0):
        """What the agent runs. It is a process of its own, which a test can kill."""
        script = "import sys; sys.path.insert(0, sys.argv[1]); import test_reminders; " \
                 "sys.exit(test_reminders.reminders_of(sys.argv[2]).send())"
        r = subprocess.run([sys.executable, "-c", script, HERE, self.home], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r.stdout

    def stopped(self, hours):
        """The owner was told of a stop on item 7 this long ago."""
        self.items.asks(7, "原因は直りましたか？")
        save(self.state.stop, {"since": "x", "message": "config is broken", "reported": True,
                               "told": {"item": 7, "at": hours_ago(hours)}})

    def asked(self, hours, *more):
        """The owner was asked on item 3 this long ago. Returns the id of the event."""
        event = self.items.asks(3, ASKED, *more)
        question = dict(reminders.find_question(3, ASKED), told={"item": 3, "at": hours_ago(hours)})
        with locked(self.state) as writer:
            self.reminders.keep(writer, "q", question)
        return event


class Stops(Case):
    def test_the_owner_hears_of_it_once_every_24_hours_on_the_same_item(self):
        self.stopped(hours=23)
        self.assertEqual(self.reminders.due(), [])
        self.send()
        self.assertEqual(self.items.reminders(7), [])
        for day in (1, 2):
            self.age_stop()
            self.assertEqual([r.name for r in self.reminders.due()], ["stop"])
            self.send()
            self.send()
            self.assertEqual(len(self.items.reminders(7)), day)
            self.assertIn("config is broken", self.items.reminders(7)[-1])
        self.assertEqual(self.items.read()["items"]["7"]["item"]["status"], "needs-you")
        self.assertEqual(list(self.items.read()["items"]), ["7"])

    def age_stop(self):
        stop = read(self.state.stop)
        at = datetime.datetime.fromisoformat(stop["told"]["at"]) - datetime.timedelta(hours=24)
        save(self.state.stop, dict(stop, told={"item": 7, "at": at.isoformat()}))

    def test_a_reminder_asks_nothing_so_the_open_questions_stay(self):
        self.stopped(hours=25)
        self.send()
        [call] = self.items.calls("set")
        self.assertNotIn("--ask", call)

    def test_a_run_that_died_after_it_wrote_does_not_make_the_next_one_write_again(self):
        self.stopped(hours=25)
        self.items.write(die="set")
        self.send(code=-9)
        self.assertEqual([r.name for r in self.reminders.due()], ["stop"])
        self.assertIn("told again", self.send())
        self.assertEqual(len(self.items.reminders(7)), 1)
        self.assertEqual(self.reminders.due(), [])

    def test_when_orca_fails_a_later_run_tells_it(self):
        self.stopped(hours=25)
        self.items.write(fail="set")
        self.send(code=1)
        self.assertEqual([r.name for r in self.reminders.due()], ["stop"])
        self.items.write(fail=None)
        self.send()
        self.assertEqual(len(self.items.reminders(7)), 1)

    def test_no_word_once_it_is_fixed(self):
        self.stopped(hours=25)
        save(self.state.stop, None)
        self.assertEqual(self.reminders.due(), [])
        self.send()
        self.assertEqual(self.items.reminders(7), [])

    def test_an_item_that_was_closed_opens_again(self):
        self.stopped(hours=25)
        self.items.change(7, status="done", closedAt=1)
        self.send()
        self.assertIsNone(self.items.read()["items"]["7"]["item"]["closedAt"])
        self.assertEqual(len(self.items.reminders(7)), 1)

    def test_the_agent_tells_it_anew_when_the_item_is_gone(self):
        self.stopped(hours=25)
        self.items.remove(7)
        self.assertIn("its item is gone", self.send())
        self.assertIs(read(self.state.stop)["reported"], False)
        self.assertEqual(self.reminders.due(), [])

    def test_a_stop_that_the_owner_was_not_told_of_is_no_reminder(self):
        save(self.state.stop, {"since": "x", "message": "m", "reported": False})
        self.assertEqual(self.reminders.due(), [])


class Questions(Case):
    def assert_over(self):
        self.assertEqual([r.name for r in self.reminders.due()], ["q"])
        self.assertIn("the owner has answered", self.send())
        self.assertEqual(self.items.reminders(3), [])
        self.assertIsNone(read(self.state.owner_questions))

    def assert_told_again(self):
        self.send()
        self.assertEqual(len(self.items.reminders(3)), 1)
        self.assertIn(ASKED, self.items.reminders(3)[0])
        self.assertEqual(self.reminders.due(), [])

    def test_not_before_24_hours(self):
        self.asked(23)
        self.assertEqual(self.reminders.due(), [])

    def test_without_an_answer(self):
        self.asked(25)
        self.assert_told_again()

    def test_what_the_owner_wrote_before_the_question_is_no_answer(self):
        self.items.asks(3, OTHER)
        self.items.says(3, "はい")
        self.asked(25)
        self.assert_told_again()

    def test_an_answer(self):
        event = self.asked(25)
        self.items.says(3, "はい", answers=event)
        self.assert_over()

    def test_after_a_plain_comment_the_question_is_still_open(self):
        self.asked(25)
        self.items.says(3, "あとで見ます")
        self.assert_told_again()

    def test_an_answer_in_words_of_the_owner_that_the_agent_read(self):
        self.asked(25)
        self.reminders.answered(4)
        self.assertEqual([r.name for r in self.reminders.due()], ["q"])
        for _ in range(2):
            self.reminders.answered(3)
            self.assertIsNone(read(self.state.owner_questions))

    def test_an_answer_to_an_older_question_is_none_to_this_one(self):
        older = self.items.asks(3, OTHER)
        self.asked(25)
        self.items.says(3, "はい", answers=older)
        self.assert_told_again()

    def test_one_of_two_questions_has_an_answer(self):
        event = self.asked(25, OTHER)
        self.items.says(3, f"{OTHER} → はい", answers=event)
        self.assert_told_again()
        self.items.says(3, f"{ASKED} → いいえ", answers=event)
        self.age_question()
        self.assertIn("the owner has answered", self.send())
        self.assertEqual(len(self.items.reminders(3)), 1)

    def age_question(self):
        saved = read(self.state.owner_questions)
        saved["questions"]["q"]["told"]["at"] = hours_ago(25)
        save(self.state.owner_questions, saved)

    def test_a_question_that_was_asked_again_beside_a_new_one_still_waits(self):
        self.asked(25)
        again = self.items.asks(3, OTHER, ASKED)
        self.assert_told_again()
        self.age_question()
        self.items.says(3, f"{OTHER} → はい\n{ASKED} → はい", answers=again)
        self.assertIn("the owner has answered", self.send())

    def test_a_question_that_was_joined_with_others_still_waits(self):
        self.asked(25)
        joined = self.items.asks(3, OTHER, f"{ASKED} また、ほかの件も進めますか？")
        self.items.says(3, f"{OTHER} → はい", answers=joined)
        self.assert_told_again()

    def test_an_answer_to_newer_questions_in_other_words(self):
        self.asked(25)
        newer = self.items.asks(3, OTHER)
        self.assertEqual([r.name for r in self.reminders.due()], ["q"])
        self.items.says(3, "はい", answers=newer)
        self.assert_over()

    def test_a_question_that_was_asked_again_gets_24_hours_of_its_own(self):
        self.asked(25)
        now = datetime.datetime.now(datetime.timezone.utc).timestamp()
        self.items.asks(3, OTHER, ASKED, at=int(now - 23 * 3600) * 1000)
        self.assertIn("asked again", self.send())
        self.assertEqual((self.items.reminders(3), self.reminders.due()), ([], []))

    def test_a_question_saved_while_a_reminder_goes_out_stays(self):
        stopped = set("q")
        running = reminders_of(self.home, stands=lambda name, _: name in stopped)
        self.asked(25)
        outcome = reminders._send

        def meanwhile(reminder):
            stopped.add("new")
            question = reminders.find_question(3, ASKED)
            with locked(self.state) as writer:
                running.keep(writer, "new", question)
            return outcome(reminder)
        with mock.patch.object(reminders, "_send", meanwhile), contextlib.redirect_stdout(io.StringIO()):
            running.send()
        self.assertEqual(sorted(read(self.state.owner_questions)["questions"]), ["new", "q"])

    def test_a_closed_item(self):
        self.asked(25)
        self.items.change(3, closedAt=1)
        self.assert_over()

    def test_one_without_a_subject_is_forgotten(self):
        self.asked(25)
        gone = reminders_of(self.home, stands=lambda *_: False)
        self.assertEqual(gone.due(), [])
        with locked(self.state) as writer:
            gone.prune(writer)
        self.assertIsNone(read(self.state.owner_questions))

    def test_only_what_the_item_asked_can_be_kept(self):
        self.items.asks(3, OTHER)
        with self.assertRaisesRegex(reminders.NotAsked, OTHER):
            reminders.find_question(3, ASKED)


if __name__ == "__main__":
    unittest.main()
