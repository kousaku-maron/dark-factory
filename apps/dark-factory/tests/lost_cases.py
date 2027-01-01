"""What test-stuck.sh checks with the built command and its server about jobs that nobody reports, and about the owner's answers."""
import json
import os
import time

import fake_world
from report_cases import run_of
from stuck_cases import BUILT, Case, read, write

LIVE = {"state": "ready", "stage": "input_accepted", "liveness": "live"}
ENDED = {"state": "succeeded", "stage": "settled", "liveness": "exited"}
DONE = {"done": {"at_seconds": 1, "inputs": ["ci:1"], "result": None, "notes": []}}
FAILED = {"failed": {"at_seconds": 1, "why": "x", "result": None}}
LOST = {"lost": {"at_seconds": 1, "why": "x"}}
QUESTION = {"id": "fix-9", "run": "999999999999", "bot": "bot:abc", "item": 1, "subject": {"repository": "OWNER/my-app", "pr": 9}, "inputs": ["ci:1"],
            "is_open": True, "said": []}


def working(number, **changes):
    return run_of(id=f"fix-{number}", run=str(number) * 12, state={"working": {"heard_at_seconds": int(time.time())}}, **changes)


class Boxes(Case):
    def box(self, *runs, questions=()):
        f = self.factory()
        f.work = f"{f.box}/work.json"
        if runs or questions:
            write(f.work, json.dumps({"runs": list(runs), "questions": list(questions)}))
        if questions:
            self.add_question(f)
        return f

    def add_question(self, f, *links):
        with f.change() as world:
            number = len(world["items"]) + 1
            world["items"][str(number)] = {"events": [], "item": {
                "number": number, "title": "x", "status": "needs-you", "closedAt": None, "links": list(links)}}
            fake_world.add_event(world, number, "bot", "which?", ask={"context": None, "questions": []})

    def serve_a_turn(self, f):
        """The server takes the boxes in the order of their names, so it is through with the first one when this one's run is lost."""
        last = f"{f.folder}/dark-factory/factories/z-last"
        os.makedirs(last)
        write(f"{last}/work.json", json.dumps({"runs": [run_of(handed_at_seconds=1)], "questions": []}))
        f.serve_until(lambda: "lost" in read(f"{last}/work.json")["runs"][0]["state"])

    def asked_of_lives(self, f):
        return sorted(c for c in f.world["calls"] if c.startswith(("orca worker-show", "orca chats")))


class Lost(Boxes):
    def test_only_runs_at_work_are_asked_about_and_one_that_ended_may_still_report(self):
        f = self.box(working(1, dispatch="ctx_1", chat="chat-1"), working(2, dispatch="ctx_2"), working(3, dispatch="ctx_gone"),
                     working(4, chat="chat-1"), working(5, chat="chat-2"), working(6), working(7, dispatch="ctx_1"),
                     run_of(id="fix-8", run="888888888888", dispatch="ctx_8"), run_of(id="fix-9", run="999999999999", dispatch="ctx_9", state=DONE))
        with f.change() as world:
            world["dispatches"] = {"ctx_1": LIVE, "ctx_2": ENDED}
            world["chats"] = {"abc": [{"id": "chat-1", "lastActivityAt": 1, "closed": True}]}
        before = f.file("work")
        self.serve_a_turn(f)
        self.assertEqual(self.asked_of_lives(f), ["orca chats --bot abc --all", *(
            f"orca worker-show --dispatch {d}" for d in ("ctx_1", "ctx_2", "ctx_gone"))])
        self.assertEqual(f.file("work"), before)
        with open(f"{f.folder}/serve.log") as said:
            self.assertNotIn("ctx_gone", said.read())

    def test_a_run_that_never_started_is_lost_also_in_a_paused_box(self):
        f = self.box(run_of(handed_at_seconds=int(time.time()) - 15 * 60))
        f.run("pause", "my-app")
        f.serve_until(lambda: "lost" in f.file("work")["runs"][0]["state"])
        self.assertEqual(f.file("work")["runs"][0]["state"]["lost"]["why"], "bot:abc did not start it in 15 min")

    def test_what_the_owner_answers_and_that_the_item_is_closed_is_recorded(self):
        f = self.box(questions=[QUESTION])
        f.say("A", answers="e1")
        f.serve_until(lambda: f.file("work")["questions"][0]["said"])
        question = f.file("work")["questions"][0]
        self.assertEqual((question["said"], question["is_open"]), ([{"event": "e2", "text": "A", "answers": "e1"}], True))
        with f.change() as world:
            fake_world.close_item(world, 1, "owner")
            world["items"]["1"]["events"].append({"id": "e9", "kind": "reassigned", "actor": {"kind": "owner"}, "data": {"to": {"kind": "owner"}}})
        f.serve_until(lambda: not f.file("work")["questions"][0]["is_open"])
        closed = f.file("work")["questions"][0]
        self.assertEqual((closed["said"], closed["closed_by_owner"]), (question["said"], True))

    def test_the_item_of_a_run_that_nobody_reported_becomes_its_question(self):
        """Run 7 is lost in this turn, 8 has failed, 6 was lost and left only an item that asks nothing, and 5 left nothing."""
        f = self.box(run_of(handed_at_seconds=1), run_of(id="fix-8", run="888888888888", state=FAILED),
                     run_of(id="fix-6", run="666666666666", state=LOST), run_of(id="fix-5", run="555555555555", state=LOST))
        for run in ("aaaaaaaaaaaa", "888888888888", "666666666666"):
            self.add_question(f, f"{f.work}#{run}")
        with f.change() as world:
            fake_world.add_event(world, 2, "owner", "A")
            fake_world.close_item(world, 2, "owner")
            world["items"]["3"]["events"] = []
        f.serve_until(lambda: f.file("work")["questions"])
        work = f.file("work")
        self.assertEqual([(r["id"], r["left_no_question"]) for r in work["runs"]], [("fix-6", True), ("fix-5", True)])
        self.assertEqual([(q["id"], q["run"], q["bot"], q["item"], q["inputs"], q["is_open"], [s["text"] for s in q["said"]]) for q in work["questions"]],
                         [("fix-7", "aaaaaaaaaaaa", "bot:abc", 1, ["ci:1"], True, []), ("fix-8", "888888888888", "bot:abc", 2, ["ci:1"], False, ["A"])])

    def test_without_an_answer_of_orca_nobody_says_that_there_is_no_question(self):
        f = self.box(run_of(handed_at_seconds=1))
        self.add_question(f, f"{f.work}#aaaaaaaaaaaa")
        with f.change() as world:
            world["orca_is_down"] = True
        self.serve_a_turn(f)
        self.assertEqual([(list(r["state"]), r["left_no_question"]) for r in f.file("work")["runs"]], [(["lost"], False)])
        with f.change() as world:
            world["orca_is_down"] = False
        f.serve_until(lambda: f.file("work")["questions"])
        self.assertEqual(f.file("work")["runs"], [])

    def test_a_report_that_comes_while_the_server_reads_the_item_stays(self):
        f = self.box(working(7), questions=[QUESTION])
        f.say("A")
        with f.change() as world:
            world["hooks"].append({"at": ["orca show 1"], "runs": [BUILT, "job", "report", "fix-7", "done", "--run", "7" * 12, "--inputs", "ci:1"]})
        f.serve_until(lambda: f.file("work")["questions"][0]["said"])
        self.assertEqual(f.world["hooks"], [])
        self.assertEqual(f.file("work")["runs"][0]["state"]["done"]["inputs"], ["ci:1"])

    def test_orca_is_not_asked_when_nothing_is_at_work(self):
        for runs in ([], [run_of(), run_of(id="fix-8", run="888888888888", dispatch="ctx_8", state=DONE),
                          run_of(id="fix-9", run="999999999999", dispatch="ctx_9", state=FAILED, left_no_question=True)]):
            with self.subTest(len(runs)):
                f = self.box(*runs)
                before = f.file("work") if runs else None
                self.serve_a_turn(f)
                self.assertEqual(self.asked_of_lives(f), [])
                self.assertEqual(f.file("work") if os.path.exists(f.work) else None, before)


class Over(Boxes):
    """The inputs of the question on item 1 are all done, and the owner did not answer it."""

    def setUp(self):
        self.f = self.box(questions=[dict(QUESTION, inputs=[])])

    def item(self):
        return self.f.world["items"]["1"]

    def ten_minutes_later(self):
        self.f.rewrite("work", lambda work: [q.update(tried_at_seconds=q["tried_at_seconds"] - 600) for q in work["questions"]])

    def test_job_next_closes_the_item_and_then_the_record_goes(self):
        self.assertEqual(self.f.next(bot="bot:other"), "")
        self.assertNotIn("orca done 1", " ".join(self.f.world["calls"]))
        self.assertIn("has something to ask the owner", self.f.next("--peek"))
        self.assertIn("- Closed item 1, because all that it asked about is done.", self.f.next())
        self.assertIsNotNone(self.item()["item"]["closedAt"])
        self.assertEqual(self.item()["reason"], "答えの前に、この質問で聞いていた仕事が全部済んだ")
        self.assertEqual(self.f.file("work")["questions"], [])
        self.assertEqual((self.f.next("--peek"), self.f.next()), ("", ""))

    def test_wherever_it_dies_the_item_is_closed_and_the_record_goes_later(self):
        for call in ("orca show 1", "orca done 1"):
            with self.subTest(call):
                self.setUp()
                with self.f.change() as world:
                    world["hooks"].append({"at": [call], "kill": True})
                self.f.next()
                self.assertEqual(len(self.f.file("work")["questions"]), 1)
                self.assertEqual(self.f.next("--peek"), "")
                self.ten_minutes_later()
                self.assertIn("Closed item 1", self.f.next())
                self.assertEqual((self.item()["item"]["closedAt"], self.f.file("work")["questions"]), (1, []))
        # The server needs no bot once the item is closed.
        self.setUp()
        with self.f.change() as world:
            world["hooks"].append({"at": ["orca done 1"], "kill": True})
        self.f.next()
        self.f.serve_until(lambda: not self.f.file("work")["questions"])

    def test_without_orca_the_record_stays(self):
        with self.f.change() as world:
            world["orca_is_down"] = True
        self.assertEqual(self.f.next(), "")
        self.assertIn("It is tried again in 10 min", self.f.said)
        self.assertEqual((len(self.f.file("work")["questions"]), self.f.next("--peek")), (1, ""))

    def test_an_answer_that_was_there_first_is_kept(self):
        self.f.say("A")
        self.assertIn("- Item 1 has an answer", self.f.next())
        self.assertIsNone(self.item()["item"]["closedAt"])
        self.assertEqual([s["text"] for s in self.f.file("work")["questions"][0]["said"]], ["A"])

        self.setUp()
        with self.f.change() as world:
            world["hooks"].append({"at": ["orca show 1"], "owner_says": "B"})
        self.assertIn("- Item 1 has an answer", self.f.next())
        self.assertEqual([s["text"] for s in self.f.file("work")["questions"][0]["said"]], ["B"])
        self.assertEqual(self.f.next("--peek"), "")

    def test_an_item_that_orca_does_not_have_holds_nothing_up(self):
        with self.f.change() as world:
            del world["items"]["1"]
        self.f.next()
        self.assertEqual(self.f.file("work")["questions"], [])
