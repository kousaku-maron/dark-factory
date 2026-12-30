"""Runs the real command as real processes: UDON=<path of udon> python3 -B test_udon.py [-v] [name]"""
import concurrent.futures
import fcntl
import json
import os
import random
import shutil
import subprocess
import tempfile
import time
import unittest

UDON = os.environ["UDON"]
GIB = 1024 ** 3
PLENTY = {"free": 1000 * GIB, "pressure": 0.0}


class Udon:
    """The command on one folder."""

    def __init__(self, folder):
        self.folder = folder
        self.file = os.path.join(folder, "queue.json")

    def call(self, command, *args, stdin=""):
        return subprocess.run([UDON, command, "--dir", self.folder, *args], input=stdin, capture_output=True, text=True, timeout=60)

    def answer(self, command, *args, message=None):
        p = self.call(command, *args, stdin="" if message is None else json.dumps(message))
        if p.returncode != 0:
            raise AssertionError(f"udon {command}: exit {p.returncode}: {p.stderr}")
        return json.loads(p.stdout)

    def put(self, source, max_running, orders):
        return self.answer("put", message=report(source, max_running, orders))

    def next(self, memory=PLENTY, start_within=300):
        return self.answer("next", message={"format": 1, "memory": memory, "start_within": start_within})

    def orders(self):
        return self.answer("list")["orders"]

    def states(self):
        return {order["id"]: order["state"] for order in self.orders()}

    def order(self):
        return [order["id"] for order in self.orders()]

    def saved(self):
        with open(self.file, encoding="utf-8") as f:
            return f.read()


def report(source, max_running, orders):
    return {"format": 1, "source": source, "max_running": max_running, "orders": orders}


def taken(answer):
    return [take["id"] for take in answer["take"]]


class Tests(unittest.TestCase):
    def setUp(self):
        root = tempfile.mkdtemp(prefix="udon-test.")
        self.addCleanup(shutil.rmtree, root)
        self.udon = Udon(os.path.join(root, "made", "queue"))

    def test_the_whole_story_of_a_order(self):
        self.assertEqual(self.udon.put("check", 1, [{"id": "app#8"}, {"id": "app#9"}]), {"format": 1, "trouble": []})
        answer = self.udon.next()
        ticket = answer["take"][0].pop("ticket")
        self.assertIsInstance(ticket, int)
        nothing = {"kind": "", "title": "", "why": "", "starter": "", "content": None}
        self.assertEqual(answer["take"], [{"source": "check", "id": "app#8", "tries": 1, **nothing}])
        self.assertEqual([(w["source"], w["id"], w["reason"]) for w in answer["waits"]], [("check", "app#9", "no_slot")])
        self.assertEqual(self.udon.next()["take"], [])
        self.udon.put("check", 1, [{"id": "app#8", "run": "w1"}, {"id": "app#9"}])
        self.assertEqual(
            self.udon.orders()[0],
            {"place": 1, "source": "check", "id": "app#8", "state": "running", "run": "w1", "tries": 0, "reason": "", "detail": "", **nothing},
        )
        self.udon.put("check", 1, [{"id": "app#9"}])
        self.assertEqual(taken(self.udon.next()), ["app#9"])

    def test_an_order_comes_back_as_its_source_wrote_it(self):
        content = '{"z":[1,2.50,1e400,12345678901234567890123],"a":{"model":null,"text":"\\u3046\\n\\"q\\"","on":true},"z":"twice"}'
        text = json.dumps(report("a", 1, [{"id": "1", "kind": "check", "title": "Check it", "why": "it blocks 2", "starter": "command", "content": "CONTENT"}]))
        self.assertEqual(self.udon.call("put", stdin=text.replace('"CONTENT"', content)).returncode, 0)
        kept = content.replace("\\u3046", "\u3046")
        for _ in range(2):
            self.assertIn(kept, self.udon.call("list").stdout)
        p = self.udon.call("next", stdin='{"format":1,"memory":null,"start_within":300}')
        self.assertIn(kept, p.stdout)
        take = json.loads(p.stdout)["take"][0]
        self.assertEqual([take[key] for key in ("kind", "title", "why", "starter")], ["check", "Check it", "it blocks 2", "command"])

    def test_the_report_changes_what_an_order_says(self):
        self.udon.put("a", 1, [{"id": "1", "title": "old", "content": {"n": 1}}, {"id": "2"}])
        self.udon.put("a", 1, [{"id": "2"}, {"id": "1", "title": "new", "content": {"n": 2}}])
        first = self.udon.orders()[0]
        self.assertEqual((first["id"], first["title"], first["content"]), ("1", "new", {"n": 2}))

    def test_a_source_withdraws_an_order_that_no_worker_has(self):
        self.udon.put("a", 2, [{"id": "running", "run": "w"}, {"id": "taken"}, {"id": "waiting"}])
        self.udon.put("b", 1, [{"id": "waiting", "waits": [{"reason": "held"}]}])
        self.udon.next()
        for order, withdrawn in (("waiting", True), ("waiting", False), ("taken", True), ("running", False), ("unknown", False)):
            self.assertEqual(self.udon.answer("withdraw", "a", order), {"format": 1, "withdrawn": withdrawn, "trouble": []}, order)
        self.assertEqual([(o["source"], o["id"], o["state"]) for o in self.udon.orders()], [("a", "running", "running"), ("b", "waiting", "waiting")])

    def test_each_reason(self):
        stacked = {"reason": "stacked", "detail": "waits for 1"}
        self.udon.put("a", 1, [{"id": "1", "run": "w"}, {"id": "2"}, {"id": "3", "waits": [stacked]}])
        self.udon.put("b", 9, [{"id": "4"}])
        details = set()
        for memory in ({"free": GIB, "pressure": 0.0}, {"free": 1000 * GIB, "pressure": 5.0}, {"free": 3 * GIB, "pressure": None}):
            waits = self.udon.next(memory)["waits"]
            self.assertEqual([(w["id"], w["reason"]) for w in waits], [("2", "no_slot"), ("3", "stacked"), ("4", "no_memory")])
            self.assertEqual(waits[1]["detail"], "waits for 1")
            details.add(waits[2]["detail"])
            listed = [(j["id"], j["reason"], j["detail"]) for j in self.udon.orders() if j["state"] == "waiting"]
            self.assertEqual(listed, [(w["id"], w["reason"], w["detail"]) for w in waits])
        self.assertEqual(len(details), 3, details)
        self.assertEqual(taken(self.udon.next(None)), ["4"])

    def test_a_person_moves_a_order(self):
        self.udon.put("a", 1, [{"id": "1"}, {"id": "2"}])
        self.udon.put("b", 1, [{"id": "3"}])
        for place, order in (("first", ["3", "1", "2"]), ("2", ["1", "3", "2"]), ("last", ["1", "2", "3"]), ("1", ["3", "1", "2"]), ("99", ["1", "2", "3"])):
            self.assertEqual(self.udon.answer("move", "b", "3", place), {"format": 1, "trouble": []})
            self.assertEqual(self.udon.order(), order, place)
        self.udon.answer("move", "b", "3", "9" * 30)
        self.assertEqual(self.udon.order(), ["1", "2", "3"])
        self.udon.put("b", 1, [{"id": "4"}, {"id": "3"}])
        self.assertEqual(self.udon.order(), ["1", "2", "3", "4"])

    def test_back_and_a_ticket_that_comes_late(self):
        self.udon.put("a", 1, [{"id": "1"}, {"id": "2"}])
        old = str(self.udon.next()["take"][0]["ticket"])
        self.assertTrue(self.udon.answer("back", old)["returned"])
        self.assertEqual(self.udon.states(), {"1": "waiting", "2": "waiting"})
        again = self.udon.next()["take"][0]
        self.assertEqual((again["id"], again["tries"]), ("1", 2))
        self.assertEqual(self.udon.answer("back", old), {"format": 1, "returned": False, "trouble": []})
        self.assertEqual(self.udon.states(), {"1": "taken", "2": "waiting"})

    def test_an_order_that_nobody_starts_comes_back(self):
        self.udon.put("a", 1, [{"id": "1"}, {"id": "2"}])
        self.udon.next(start_within=3)
        self.assertEqual(self.udon.states(), {"1": "taken", "2": "waiting"})
        time.sleep(3.1)
        self.assertEqual(self.udon.states(), {"1": "waiting", "2": "waiting"})
        self.assertEqual(self.udon.next()["take"][0]["tries"], 2)

    BAD_CALLS = (
        [("put", (), text) for text in ("", "{", "[]", '{"format":1}')]
        + [
            ("put", (), json.dumps(message))
            for message in (
                {**report("a", 1, []), "format": 2},
                report("", 1, []),
                report("a", -1, []),
                report("a", 1, [{"id": ""}]),
                report("a", 1, [{"id": "1"}, {"id": "2"}, {"id": "1"}]),
                report("a", 1, [{"id": "1", "waits": [{"reason": "", "detail": "x"}]}]),
            )
        ]
        + [
            ("next", (), json.dumps({"format": 1, "memory": None, "start_within": 300, **change}))
            for change in ({"format": 2}, {"start_within": 0}, {"start_within": -1}, {"start_within": 10 ** 18}, {"memory": {"free": -1}})
        ]
        + [("next", (), '{"format":1,"memory":null}')]
        + [("move", ("a", "1", place), "") for place in ("0", "", "-1", "+1", "1.5", "up")]
        + [("move", ("a", "9", "1"), ""), ("move", ("b", "1", "1"), ""), ("move", ("a", "1"), "")]
        + [("back", (ticket,), "") for ticket in ("", "x", "-1")]
        + [("back", (), ""), ("withdraw", ("a",), ""), ("list", ("more",), ""), ("nothing", (), "")]
    )

    def test_bad_input_changes_nothing(self):
        for command, args, stdin in self.BAD_CALLS:
            with self.subTest("no folder", command=command, args=args, stdin=stdin):
                p = self.udon.call(command, *args, stdin=stdin)
                self.assertEqual((p.returncode, p.stdout), (20, ""))
                self.assertTrue(p.stderr.startswith("udon: "), p.stderr)
                self.assertFalse(os.path.exists(os.path.dirname(self.udon.folder)))
        self.udon.put("a", 1, [{"id": "1"}])
        before = self.udon.saved()
        for command, args, stdin in self.BAD_CALLS:
            with self.subTest("a queue", command=command, args=args, stdin=stdin):
                p = self.udon.call(command, *args, stdin=stdin)
                self.assertEqual((p.returncode, p.stdout), (20, ""))
                self.assertEqual(self.udon.saved(), before)
        self.assertEqual(subprocess.run([UDON], capture_output=True).returncode, 20)
        self.assertEqual(subprocess.run([UDON, "list", "--dir", ""], capture_output=True).returncode, 20)

    def test_a_newer_queue_is_left_alone(self):
        self.udon.put("a", 1, [{"id": "1"}])
        newer = json.dumps({"format": 2, "orders": "another shape"})
        with open(self.udon.file, "w", encoding="utf-8") as f:
            f.write(newer)
        for command, args, stdin in (
            ("put", (), json.dumps(report("a", 1, []))),
            ("next", (), '{"format":1,"memory":null,"start_within":300}'),
            ("back", ("1",), ""),
            ("move", ("a", "1", "first"), ""),
            ("withdraw", ("a", "1"), ""),
            ("list", (), ""),
        ):
            p = self.udon.call(command, *args, stdin=stdin)
            self.assertEqual((p.returncode, p.stdout), (21, ""), command)
        self.assertEqual(self.udon.saved(), newer)

    def test_a_broken_queue_is_put_aside_and_fills_again(self):
        for junk in (b"", b"{", b"\xff\xfe", b"null", b'{"format":1}', b'{"format":0}'):
            with self.subTest(junk=junk):
                self.udon.put("a", 1, [{"id": "1"}])
                with open(self.udon.file, "wb") as f:
                    f.write(junk)
                answer = self.udon.put("a", 1, [{"id": "1"}])
                self.assertEqual(len(answer["trouble"]), 1)
                self.assertIn("queue.json.broken", answer["trouble"][0])
                with open(self.udon.file + ".broken", "rb") as f:
                    self.assertEqual(f.read(), junk)
                self.assertEqual(self.udon.answer("list")["trouble"], [])
                self.assertEqual(self.udon.states(), {"1": "waiting"})

    def test_a_broken_queue_is_told_even_when_the_order_to_move_is_gone_with_it(self):
        self.udon.put("a", 1, [{"id": "1"}])
        with open(self.udon.file, "w", encoding="utf-8") as f:
            f.write("{")
        p = self.udon.call("move", "a", "1", "first")
        self.assertEqual(p.returncode, 20)
        self.assertIn("queue.json.broken", p.stderr)

    def test_a_lock_that_another_process_holds(self):
        self.udon.put("a", 1, [{"id": "1"}])
        with open(os.path.join(self.udon.folder, ".udon.lock"), "a", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            start = time.monotonic()
            p = self.udon.call("list")
            waited = time.monotonic() - start
        self.assertEqual((p.returncode, p.stdout), (22, ""))
        self.assertGreater(waited, 9)
        self.assertEqual(self.udon.states(), {"1": "waiting"})

    def test_calls_at_once_give_no_order_twice_and_lose_none(self):
        sources = {f"s{n}": [{"id": f"s{n}/{i}"} for i in range(12)] for n in range(6)}

        def work(source):
            took = []
            for end in range(1, 13):
                self.udon.put(source, 12, sources[source][:end])
                took += self.udon.next()["take"]
            return took

        with concurrent.futures.ThreadPoolExecutor(len(sources)) as pool:
            took = [take for takes in pool.map(work, sources) for take in takes]
        every = sorted(order["id"] for orders in sources.values() for order in orders)
        self.assertEqual(sorted(take["id"] for take in took), every)
        self.assertEqual(len({take["ticket"] for take in took}), len(took))
        self.assertEqual(sorted(self.udon.order()), every)

    def test_a_kill_at_any_moment_leaves_a_whole_queue(self):
        orders = {source: [{"id": f"{source}/{i}"} for i in range(20)] for source in ("a", "b")}
        every = sorted(order["id"] for source in orders for order in orders[source])
        for source in orders:
            self.udon.put(source, 3, orders[source])
        start = time.monotonic()
        for _ in range(10):
            self.udon.next()
        one_call = (time.monotonic() - start) / 10
        rng, calls, killed, half_written = random.Random(3), 0, 0, 0
        while killed < 300:
            calls += 1
            self.assertLess(calls, 10_000, "the calls end before the kill")
            source = rng.choice("ab")
            args, message = rng.choice((
                (["put"], report(source, 3, orders[source])),
                (["next"], {"format": 1, "memory": PLENTY, "start_within": 1}),
                (["move", source, f"{source}/{rng.randrange(20)}", str(rng.randint(1, 40))], None),
            ))
            p = subprocess.Popen(
                [UDON, args[0], "--dir", self.udon.folder, *args[1:]],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            try:
                p.stdin.write(json.dumps(message).encode())
                p.stdin.close()
            except BrokenPipeError:
                pass
            time.sleep(rng.uniform(0, one_call))
            p.kill()
            killed += p.wait() != 0
            half_written += len(os.listdir(self.udon.folder)) > 2
            self.assertEqual(sorted(order["id"] for order in json.loads(self.udon.saved())["orders"]), every)
        self.assertEqual(self.udon.answer("list")["trouble"], [])
        self.assertEqual(sorted(os.listdir(self.udon.folder)), [".udon.lock", "queue.json"])
        print(f"\n  killed {killed} of {calls} calls; {half_written} of them left a half-written file")

    @unittest.skipUnless(os.path.exists("/dev/full"), "this system has no /dev/full")
    def test_a_full_disk_under_stdout(self):
        self.udon.put("a", 1, [])
        with open("/dev/full", "w", encoding="utf-8") as full:
            p = subprocess.run([UDON, "list", "--dir", self.udon.folder], stdout=full, stderr=subprocess.PIPE)
        self.assertEqual(p.returncode, 23)

    @unittest.skipIf(os.geteuid() == 0, "root may write everywhere")
    def test_a_folder_that_cannot_be_written(self):
        self.udon.put("a", 1, [{"id": "1"}])
        before = self.udon.saved()
        os.chmod(self.udon.folder, 0o500)
        self.addCleanup(os.chmod, self.udon.folder, 0o700)
        p = self.udon.call("put", stdin=json.dumps(report("a", 1, [])))
        self.assertEqual((p.returncode, p.stdout), (23, ""))
        self.assertEqual(self.udon.saved(), before)


if __name__ == "__main__":
    unittest.main()
