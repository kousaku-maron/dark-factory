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
QUESTION = {"id": "fix-9", "run": "999999999999", "item": 1, "subject": {"repository": "OWNER/my-app", "pr": 9}, "inputs": ["ci:1"],
            "is_open": True, "said": []}


def working(number, **changes):
    return run_of(id=f"fix-{number}", run=str(number) * 12, state={"working": {"heard_at_seconds": int(time.time())}}, **changes)


class Lost(Case):
    def box(self, *runs, questions=()):
        f = self.factory()
        f.work = f"{f.box}/work.json"
        if runs or questions:
            write(f.work, json.dumps({"runs": list(runs), "questions": list(questions)}))
        if questions:
            with f.change() as world:
                world["items"]["1"] = {"events": [], "item": {
                    "number": 1, "title": "x", "status": "needs-you", "closedAt": None, "links": []}}
                fake_world.add_event(world, 1, "bot", "which?", ask={"context": None, "questions": []})
        return f

    def serve_a_turn(self, f):
        """The server takes the boxes in the order of their names, so it is through with the first one when this one's run is lost."""
        last = f"{f.folder}/dark-factory/factories/z-last"
        os.makedirs(last)
        write(f"{last}/work.json", json.dumps({"runs": [run_of(handed_at_seconds=1)], "questions": []}))
        f.serve_until(lambda: "lost" in read(f"{last}/work.json")["runs"][0]["state"])

    def asked_of_lives(self, f):
        return sorted(c for c in f.world["calls"] if c.startswith(("orca worker-show", "orca chats")))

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
            world["items"]["1"]["item"]["closedAt"] = 1
        f.serve_until(lambda: not f.file("work")["questions"][0]["is_open"])
        self.assertEqual(f.file("work")["questions"][0]["said"], question["said"])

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
                          run_of(id="fix-9", run="999999999999", dispatch="ctx_9", state=FAILED)]):
            with self.subTest(len(runs)):
                f = self.box(*runs)
                before = f.file("work") if runs else None
                self.serve_a_turn(f)
                self.assertEqual(self.asked_of_lives(f), [])
                self.assertEqual(f.file("work") if os.path.exists(f.work) else None, before)
