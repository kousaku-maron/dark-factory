"""The decisions of machine_gate.py, with a made-up clock and load. dev/test-run-queue.sh tests it with real processes."""
import dataclasses
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import gate_report  # noqa: E402
import machine_gate  # noqa: E402
from machine_gate import LOOK, RESERVE, START, Answer, Load, Memory, decide  # noqa: E402

CALM = Load("psi", 39.9, 4.9)
BUSY = Load("psi", 98, 4)
NOW = 1_800_000_000


class Machine:
    """A clock that only sleep() moves. later is [(seconds, what happens then)]."""
    stop_signal = None

    def __init__(self, load, later=()):
        self.busy, self.passed, self.later = load, 0, sorted(later, key=lambda pair: pair[0])

    def wall(self):
        return NOW + self.passed

    def steady(self):
        return self.passed

    def load(self):
        if isinstance(self.busy, Exception):
            raise self.busy
        return self.busy

    def sleep(self, seconds):
        assert seconds > 0, "would spin"
        self.passed += seconds
        while self.later and self.later[0][0] <= self.passed:
            self.later.pop(0)[1]()


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        self.place = machine_gate.Place(os.path.join(folder, "gate"))
        self.place.create()
        self.said = []

    def other_run(self, started=NOW - 600, pid=os.getpid()):
        slot = self.place.take_slot({"run": "other", "pid": pid, "where": "/work/other", "at": started})
        self.addCleanup(slot.file.close)
        self.place.mark_start(started)
        return slot

    def wait(self, machine):
        """Waits as a new run does, and returns its "start" line."""
        log = machine_gate.Log(self.place, "mine", machine.wall, self.said.append)
        about = {"run": "mine", "pid": os.getpid(), "where": "/work/mine"}
        slot = machine_gate.wait_for_turn(self.place, about, machine, machine_gate.LIMITS, log, self.said.append)
        self.addCleanup(slot.file.close)
        return self.lines("start")[-1]

    def lines(self, event):
        with open(self.place.log, encoding="utf-8") as f:
            return [line for line in map(json.loads, f) if line["event"] == event]


class Decide(unittest.TestCase):
    def test_nothing_running_starts_whatever_the_rest_says(self):
        self.assertEqual(decide(0, 1, BUSY), Answer(True, "idle"))
        self.assertEqual(decide(0, None, None), Answer(True, "idle"))

    def test_the_minute_after_a_start_waits_even_on_a_calm_machine(self):
        self.assertEqual(decide(1, 0, CALM), Answer(False, "just-started"))
        self.assertEqual(decide(1, 59.9, CALM), Answer(False, "just-started"))
        self.assertEqual(decide(1, 60, CALM), Answer(True, "room"))

    def test_a_start_in_the_future_or_none_counts_as_long_ago(self):
        self.assertEqual(decide(1, -5, CALM), Answer(True, "room"))
        self.assertEqual(decide(1, None, CALM), Answer(True, "room"))

    def test_both_the_cpu_and_the_memory_need_room(self):
        for load, room in [(Load("psi", 39.9, 4.9), True), (Load("psi", 40, 0), False), (Load("psi", 0, 5), False),
                           (Load("loadavg", 79, 84), True), (Load("loadavg", 80, 0), False),
                           (Load("loadavg", 0, 85), False)]:
            self.assertEqual(decide(3, 600, load), Answer(True, "room") if room else Answer(False, "busy"), load)


class Wait(Case):
    def test_an_idle_machine_starts_at_once(self):
        start = self.wait(Machine(BUSY))
        self.assertEqual((start["why"], start["waited"], start["others"], start["load"]),
                         ("idle", 0, 0, dataclasses.asdict(BUSY)))
        self.assertEqual(self.said, [])

    def test_a_start_is_seen_by_the_next_one(self):
        self.wait(Machine(CALM))
        self.assertEqual([run["run"] for run in self.place.running()], ["mine"])
        self.assertEqual(self.place.since_start(NOW + 7), 7)
        self.assertEqual(self.wait(Machine(CALM))["waited"], 60)

    def test_waits_for_the_running_one_to_end(self):
        slot = self.other_run()
        start = self.wait(Machine(BUSY, [(300, slot.close)]))
        self.assertEqual((start["why"], start["waited"], start["others"]), ("idle", 300, 0))

    def test_waits_for_the_machine_to_calm_down(self):
        self.other_run()
        machine = Machine(BUSY)
        machine.later = [(120, lambda: setattr(machine, "busy", CALM))]
        start = self.wait(machine)
        self.assertEqual((start["why"], start["waited"], start["others"]), ("room", 120, 1))

    def test_starts_without_a_turn_after_45_minutes(self):
        self.other_run()
        start = self.wait(Machine(BUSY))
        self.assertEqual((start["why"], start["waited"]), ("waited-too-long", 2700))
        self.assertEqual([line["kind"] for line in self.lines("trouble")], ["waited-too-long"])

    def test_waits_behind_the_first_one_even_when_there_is_room(self):
        first = open(self.place.gate, "a", encoding="utf-8")
        self.assertTrue(machine_gate.try_lock(first))
        self.assertEqual(self.wait(Machine(CALM, [(30, first.close)]))["waited"], 30)

    def test_behind_a_first_one_that_never_goes_it_starts_after_45_minutes_and_is_counted(self):
        with open(self.place.gate, "a", encoding="utf-8") as first:
            machine_gate.try_lock(first)
            self.assertEqual(self.wait(Machine(CALM))["why"], "waited-too-long")
        self.assertEqual([run["run"] for run in self.place.running()], ["mine"])

    def test_those_that_reach_the_45_minutes_together_still_start_a_minute_apart(self):
        self.other_run()
        machine = Machine(BUSY, [(2695, lambda: self.place.mark_start(NOW + 2695))])
        self.assertEqual(self.wait(machine)["waited"], 2760)

    def test_the_one_that_came_first_starts_first(self):
        slot = self.other_run()
        earlier = self.place.join_queue(NOW - 1)
        later = self.place.join_queue(NOW + 1)
        self.addCleanup(later.close)
        self.assertEqual(self.wait(Machine(CALM, [(5, slot.close), (120, earlier.close)]))["waited"], 120)

    def test_one_that_waits_and_dies_is_no_longer_in_the_queue(self):
        dead = self.place.join_queue(NOW - 1)
        dead.file.close()
        self.assertEqual(self.wait(Machine(CALM))["waited"], 0)
        self.assertEqual(os.listdir(self.place.waiting_dir), [])

    def test_the_file_of_a_dead_run_does_not_count_and_goes_away(self):
        self.other_run().file.close()
        self.assertEqual(self.wait(Machine(BUSY))["why"], "idle")
        self.assertEqual(len(os.listdir(self.place.running_dir)), 1)

    def test_a_load_nobody_can_read_does_not_hold_a_run_up(self):
        self.other_run()
        start = self.wait(Machine(ValueError("no numbers")))
        self.assertEqual((start["why"], start["load"]), ("unmeasured", None))
        self.assertEqual([(line["kind"], line["detail"]) for line in self.lines("trouble")],
                         [("load-unreadable", "no numbers")])

    def test_a_lock_whose_run_is_gone_is_logged_once(self):
        gone = subprocess.Popen(["true"])
        gone.wait()
        self.other_run(pid=gone.pid)
        self.wait(Machine(BUSY))
        self.assertEqual([line["about"] for line in self.lines("trouble") if line["kind"] == "lock-left"], ["other"])

    def test_says_each_minute_what_it_waits_for(self):
        slot = self.other_run(started=NOW - 600)
        self.wait(Machine(BUSY, [(150, slot.close)]))
        self.assertEqual(len(self.said), 4)  # at 0, 60 and 120 seconds, and the start
        self.assertIn("other for 10m", self.said[0])
        self.assertIn("CPU pressure 98%", self.said[0])
        self.assertIn("other for 11m", self.said[1])
        self.assertIn("starts after 2m", self.said[3])

    def test_stops_waiting_on_a_signal_and_leaves_nothing(self):
        self.other_run()
        machine = Machine(BUSY)
        machine.later = [(20, lambda: setattr(machine, "stop_signal", 15))]
        with self.assertRaises(machine_gate.Interrupted):
            self.wait(machine)
        self.assertEqual([run["run"] for run in self.place.running()], ["other"])
        self.assertEqual(os.listdir(self.place.waiting_dir), [])
        with open(self.place.gate, "a", encoding="utf-8") as gate:
            self.assertTrue(machine_gate.try_lock(gate))

    def test_a_run_is_counted_from_its_start_while_others_clean_up(self):
        stop = threading.Event()

        def clean():
            while not stop.is_set():
                self.place.running()

        cleaners = [threading.Thread(target=clean) for _ in range(3)]
        for cleaner in cleaners:
            cleaner.start()
        try:
            for i in range(300):
                slot = self.place.take_slot({"run": i})
                self.assertEqual([run["run"] for run in self.place.running()], [i])
                slot.close()
        finally:
            stop.set()
            for cleaner in cleaners:
                cleaner.join()


# With the real Machine, in a process of its own because it sets signal handlers. Its load comes from a program, as on a
# Mac.
REAL_WAIT = """
import dataclasses, subprocess, sys
import machine_gate as gate

class Machine(gate.Machine):
    looks = 0

    def load(self):
        self.looks += 1
        subprocess.run(["true"], check=True)
        return gate.Load("loadavg", 98, 4)

machine, place = Machine(), gate.Place(sys.argv[1])
limits = dataclasses.replace(gate.LIMITS, look_every=0.5, longest_wait=2)
log = gate.Log(place, "mine", machine.wall, gate.say)
gate.wait_for_turn(place, {"run": "mine"}, machine, limits, log, gate.say)
print(machine.looks)
"""


class RealWait(Case):
    def test_a_program_that_tells_the_load_does_not_cut_the_time_between_two_looks_short(self):
        self.other_run(started=time.time() - 600)  # not NOW, because the real Machine has the real clock
        done = subprocess.run([sys.executable, "-c", REAL_WAIT, self.place.path], check=True, capture_output=True,
                              text=True, timeout=60, env={**os.environ, "PYTHONPATH": os.path.dirname(machine_gate.__file__)})
        self.assertLessEqual(int(done.stdout), 5)  # at 0, 0.5, 1, 1.5, and 2 seconds


class StopAll(unittest.TestCase):
    """Made-up processes, each of which ends on the first signal it gets."""
    def signals(self, pids, ps):
        """What each of the marked pids got, in order. ps: {pid: parent} as ps tells it, or the error it ends with."""
        sent, living = [], set(pids)

        def send(pid, number):
            sent.append((pid, number))
            living.discard(pid)

        def output(*_):
            if isinstance(ps, Exception):
                raise ps
            return "".join(f"{pid:5} {parent:5}\n" for pid, parent in ps.items() if pid in living)

        with mock.patch.multiple(machine_gate, _send=send, alive=living.__contains__, _output=output,
                                 _listed=lambda folder: [str(pid) for pid in living], _has_mark=lambda pid, mark: True):
            machine_gate._stop_all(mock.Mock(), "mark", Machine(CALM), machine_gate.LIMITS, told=False)
        return sent

    def assert_terminated(self, order, ps):
        self.assertEqual(self.signals(order, ps), [(pid, signal.SIGTERM) for pid in order])

    def test_a_process_gets_the_signal_before_what_it_started(self):
        self.assert_terminated([2, 8], {2: 1, 8: 2})

    def test_also_when_the_numbers_started_over_and_the_child_has_the_lower_one(self):
        self.assert_terminated([9, 4], {4: 9, 9: 1})
        self.assert_terminated([9, 4, 7, 3], {3: 7, 4: 9, 7: 4, 9: 1})

    def test_a_process_whose_parent_is_unknown_counts_as_a_first_one(self):
        self.assert_terminated([5, 9, 4], {4: 9, 9: 1})  # ps does not tell of 5

    def test_all_get_the_signal_when_the_parents_tell_no_order(self):
        for ps in (OSError("no ps"), ValueError("not a table"), {4: 9, 9: 4}):
            with self.subTest(ps=ps):
                self.assert_terminated([4, 9], ps)


class AskForWorker(Case):
    """a, b, and c each ask under a name. The clock is self.now, and the load of the CPU is self.cpu."""
    ROOM = Memory(3 * 2 ** 30, 4.9)
    SHORT = Memory(3 * 2 ** 30 - 1, 0)
    WAITS_FOR_MEMORY = Answer(False, "less than 3 GB of memory is free")
    JUST_STARTED = Answer(False, "another one has only just started")
    OTHER_TURN = Answer(False, "another Automation is about to start one")
    BEHIND = Answer(False, "another one has waited longer")
    WAITS_FOR_CPU = Answer(False, "the CPU has been too busy for the last 5 minutes")
    JAM = 400

    def setUp(self):
        super().setUp()
        self.now, self.cpu = NOW, 399
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(machine_gate.SKIP, None)

    def ask(self, step, who=None, memory=ROOM, after=0, idle=False, **more):
        def tells(value):
            def read():
                if isinstance(value, Exception):
                    raise value
                return value
            return read

        self.now += after
        found = machine_gate.ask_for_worker(step, who, idle, place=self.place, read=tells(memory),
                                            read_busy=tells(self.cpu), wall=lambda: self.now, **more)
        self.soon = found.soon
        return Answer(found.start, found.why)

    def assert_starts(self, answer, why="there is room"):
        self.assertEqual(answer, Answer(True, why))

    def test_one_starts_when_memory_is_free_and_the_next_one_a_minute_later(self):
        self.assert_starts(self.ask(START, "a"))
        self.assertEqual(self.ask(START, "a", after=59), self.JUST_STARTED)
        self.assertEqual(self.ask(RESERVE, "b"), self.JUST_STARTED)
        self.assert_starts(self.ask(START, "a", after=1))

    def test_waits_while_memory_is_short_or_waited_for(self):
        self.assertEqual(self.ask(START, "a", self.SHORT), self.WAITS_FOR_MEMORY)
        self.assertEqual(self.ask(START, "a", Memory(2 ** 40, 5)), Answer(False, "programs wait for memory"))
        self.assert_starts(self.ask(START, "a", Memory(2 ** 40, None)))

    def test_waits_while_the_cpu_is_busy_and_logs_why_and_how_busy(self):
        self.cpu = self.JAM
        for _ in range(2):
            self.assertEqual(self.ask(START, "a"), self.WAITS_FOR_CPU)
        self.cpu = 399
        self.assert_starts(self.ask(START, "a"))
        with open(self.place.worker_log, encoding="utf-8") as f:
            line = json.loads(f.readline())
        self.assertEqual((line["why"], line["cpu"]), (self.WAITS_FOR_CPU.why, self.JAM))
        self.assertIn("told to wait 2 times: the CPU has been too busy", gate_report.report(self.place))

    def test_with_no_worker_of_its_own_it_waits_for_the_cpu_half_an_hour_and_no_longer(self):
        self.cpu = self.JAM
        for who in "ab":
            self.assertEqual(self.ask(RESERVE, who, idle=who == "b"), self.WAITS_FOR_CPU)
        self.assertEqual(self.ask(RESERVE, "a", after=1800), self.WAITS_FOR_CPU)
        self.assert_starts(self.ask(RESERVE, "b", idle=True), "there was no room for too long")

    def test_a_cpu_that_cannot_be_read_keeps_nobody_waiting(self):
        self.cpu = OSError("no load average")
        self.assertEqual(self.ask(START, "a", self.SHORT), self.WAITS_FOR_MEMORY)
        self.assert_starts(self.ask(START, "a"))
        self.assertIn("exceptions: cpu-unreadable 2", gate_report.report(self.place))

    def test_the_one_that_has_waited_longest_starts_first(self):
        for who, idle in (("a", False), ("b", True), ("c", False)):
            self.assertEqual(self.ask(RESERVE, who, self.SHORT, after=1, idle=idle), self.WAITS_FOR_MEMORY)
        for who in "cb":
            self.assertEqual(self.ask(RESERVE, who, after=60), self.BEHIND)
        self.assert_starts(self.ask(RESERVE, "a", after=60))
        self.assert_starts(self.ask(START, "a", after=20), "it is its turn")
        self.assertEqual(self.ask(RESERVE, "a", after=60), self.BEHIND)
        self.assertEqual(self.ask(RESERVE, "c"), self.BEHIND)
        for who in "bca":
            self.assert_starts(self.ask(START, who, after=60))

    def test_lower_priority_starts_before_older_lower_urgency_and_ties_are_fifo(self):
        self.assertEqual(self.ask(RESERVE, "low", self.SHORT, priority=40), self.WAITS_FOR_MEMORY)
        self.assertEqual(self.ask(RESERVE, "normal-old", self.SHORT, after=1, priority=30), self.WAITS_FOR_MEMORY)
        self.assertEqual(self.ask(RESERVE, "normal-new", self.SHORT, after=1, priority=30), self.WAITS_FOR_MEMORY)
        self.assertEqual(self.ask(RESERVE, "urgent", self.SHORT, after=1, priority=10), self.WAITS_FOR_MEMORY)
        for who, p in (("low", 40), ("normal-old", 30), ("normal-new", 30)):
            self.assertEqual(self.ask(RESERVE, who, after=10, priority=p), self.BEHIND)
        self.assert_starts(self.ask(START, "urgent", after=10, priority=10))
        self.assertEqual(self.ask(RESERVE, "normal-new", after=60, priority=30), self.BEHIND)
        self.assert_starts(self.ask(START, "normal-old", priority=30))
        self.assert_starts(self.ask(START, "normal-new", after=60, priority=30))
        self.assert_starts(self.ask(START, "low", after=60, priority=40))

    def test_missing_or_invalid_priority_defaults_to_30(self):
        saved = {"who": None, "until": 0, "no_room": {},
                 "waiting": {"legacy": {"since": NOW - 60, "asked": NOW - 10},
                             "nullp": {"since": NOW - 50, "asked": NOW - 10, "priority": None},
                             "boolp": {"since": NOW - 40, "asked": NOW - 10, "priority": True},
                             "strp": {"since": NOW - 30, "asked": NOW - 10, "priority": "10"}}}
        with open(self.place.worker_turn, "w", encoding="utf-8") as f:
            json.dump(saved, f)
        self.assertEqual(self.ask(LOOK, "same", priority=30), self.BEHIND)
        self.assert_starts(self.ask(LOOK, "higher", priority=20))
        turn = machine_gate.Turn.of(saved)
        self.assertEqual({k: v.priority for k, v in turn.waiting.items()},
                         {"legacy": 30, "nullp": 30, "boolp": 30, "strp": 30})

    def test_reask_updates_priority_and_keeps_since(self):
        self.ask(RESERVE, "a", self.SHORT, priority=30)
        self.ask(RESERVE, "b", self.SHORT, after=10, priority=20)
        self.assertEqual(self.ask(RESERVE, "a", after=10, priority=30), self.BEHIND)
        self.assert_starts(self.ask(RESERVE, "a", after=10, priority=10))
        with open(self.place.worker_turn, encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved["waiting"]["b"]["since"], NOW + 10)
        self.assertEqual(saved["waiting"]["b"]["priority"], 20)
        # Re-asking with a worse priority falls behind.
        self.assertEqual(self.ask(RESERVE, "a", self.SHORT, after=130, priority=10), self.WAITS_FOR_MEMORY)
        self.assertEqual(self.ask(RESERVE, "a", after=10, priority=40), self.BEHIND)
        with open(self.place.worker_turn, encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved["waiting"]["a"]["priority"], 40)
        self.assertEqual(saved["waiting"]["a"]["since"], NOW + 160)

    def test_priority_cli_flag_and_default(self):
        self.assertEqual(self.said_by("--who", "default", free=1), (1, self.WAITS_FOR_MEMORY.why))
        with open(self.place.worker_turn, encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved["waiting"]["default"]["priority"], 30)
        self.assertEqual(self.said_by("--who", "low", "--priority", "40", free=1), (1, self.WAITS_FOR_MEMORY.why))
        self.assertEqual(self.said_by("--who", "default"), (0, "there is room"))
        self.later(60)
        self.assertEqual(self.said_by("--who", "urgent", "--priority", "10", "--look"), (0, "there is room"))
        self.assertEqual(self.said_by("--who", "low", "--priority", "40"), (0, "there is room"))
        self.later(60)
        self.assertEqual(self.said_by("--who", "urgent", "--priority", "10", free=1), (1, self.WAITS_FOR_MEMORY.why))
        self.assertEqual(self.said_by("--who", "normal", "--priority", "30"), (1, self.BEHIND.why))
        self.assertEqual(self.said_by("--who", "urgent", "--priority", "10"), (0, "there is room"))

    def test_soon_respects_priority(self):
        self.ask(RESERVE, "first", priority=20)
        self.ask(LOOK, "higher", priority=10)
        self.assertTrue(self.soon)
        self.ask(RESERVE, "urgent-waiter", self.SHORT, priority=10)
        self.ask(LOOK, "lower", priority=30)
        self.assertFalse(self.soon)

    def test_one_that_waits_holds_the_others_up_for_5_minutes_after_it_asked(self):
        self.ask(RESERVE, "a", self.SHORT)
        self.assertEqual(self.ask(RESERVE, "a", self.SHORT, after=600), self.WAITS_FOR_MEMORY)
        self.assertEqual(self.ask(RESERVE, "b", after=299), self.BEHIND)
        self.assert_starts(self.ask(RESERVE, "b", after=1))

    def test_one_that_asks_each_half_hour_still_comes_before_those_that_began_to_wait_later(self):
        self.ask(RESERVE, "a", self.SHORT)
        self.assertEqual(self.ask(RESERVE, "b", self.SHORT, after=60), self.WAITS_FOR_MEMORY)
        self.assert_starts(self.ask(START, "b", after=300))
        for who in "bc":
            self.assertEqual(self.ask(RESERVE, who, self.SHORT, after=720), self.WAITS_FOR_MEMORY)
        self.assert_starts(self.ask(RESERVE, "a"))

    def test_one_that_has_not_asked_for_2_hours_comes_back_as_a_new_one(self):
        self.ask(RESERVE, "a", self.SHORT)
        self.ask(RESERVE, "b", self.SHORT, after=7199)
        self.assertEqual(self.ask(LOOK, "a"), Answer(True, "there is room"))
        self.assertEqual(self.ask(RESERVE, "a", after=1), self.BEHIND)

    def test_the_limit_without_room_does_not_wait_for_the_place_in_line(self):
        self.ask(RESERVE, "a", self.SHORT)
        self.ask(RESERVE, "b", self.SHORT, idle=True)
        self.assert_starts(self.ask(RESERVE, "b", self.SHORT, after=1800, idle=True), "there was no room for too long")

    def test_those_without_a_name_share_a_place_in_line(self):
        self.ask(START, memory=self.SHORT)
        self.assertEqual(self.ask(RESERVE, "b", after=60), self.BEHIND)
        self.assert_starts(self.ask(START))

    def command(self, *arguments, free=8, cpu=0):
        """Runs the command `worker` on a machine with this much memory (GB) and load of the CPU (percent). Each one
        gets files of its own, so that none reads what is being written for the next."""
        proc = tempfile.mkdtemp(prefix="proc.", dir=os.path.dirname(self.place.path))
        with open(os.path.join(proc, "meminfo"), "w", encoding="utf-8") as f:
            f.write(f"MemTotal: 16000000 kB\nMemAvailable: {free * 2 ** 20} kB\n")
        with open(os.path.join(proc, "loadavg"), "w", encoding="utf-8") as f:
            f.write(f"0.00 {cpu / 100 * os.cpu_count():.2f} 0.00 1/500 12345\n")
        env = {**os.environ, machine_gate.FOLDER: self.place.path, "DARK_FACTORY_GATE_PROC": proc}
        return subprocess.Popen([sys.executable, machine_gate.__file__, "worker", *arguments], env=env,
                                stdout=subprocess.PIPE, text=True)

    def said_by(self, *arguments, **machine):
        with self.command(*arguments, **machine) as asking:
            said = asking.communicate(timeout=60)[0]
        return asking.returncode, said.split(": ")[1].split(" (")[0]

    def later(self, seconds):
        """The command has the real clock, so what the gate wrote gets older instead."""
        with open(self.place.worker_turn, encoding="utf-8") as f:
            turn = json.load(f)
        turn["until"] -= seconds
        for wait in (*turn["no_room"].values(), *turn["waiting"].values()):
            wait.update(since=wait["since"] - seconds, asked=wait["asked"] - seconds)
        with open(self.place.worker_turn, "w", encoding="utf-8") as f:
            json.dump(turn, f)

    def test_the_command_waits_in_the_same_line_under_its_name(self):
        self.assertEqual(self.said_by("--who", "chat", cpu=self.JAM), (1, self.WAITS_FOR_CPU.why))
        self.now = time.time()
        self.assertEqual(self.ask(RESERVE, "a"), self.BEHIND)
        self.assertEqual(self.said_by("--who", "another chat"), (1, self.BEHIND.why))
        self.assertEqual(self.said_by("--who", "chat", "--look"), (0, "there is room"))
        self.assertEqual(self.said_by("--who", "chat"), (0, "there is room"))
        self.later(60)
        self.assertEqual(self.said_by("--who", "another chat"), (1, self.BEHIND.why))
        self.assert_starts(self.ask(START, "a", after=30))

    def test_the_command_that_does_not_ask_again_holds_the_others_up_for_5_minutes(self):
        self.said_by("--who", "chat", free=1)
        self.now = time.time()
        self.assertEqual(self.ask(RESERVE, "a", after=290), self.BEHIND)
        self.assert_starts(self.ask(RESERVE, "a", after=11))

    def test_the_command_under_a_name_starts_after_half_an_hour_without_room_unless_a_worker_of_it_runs(self):
        for more, answer in (((), (0, "there was no room for too long")),
                             (("--running",), (1, self.WAITS_FOR_CPU.why))):
            who = ("--who", f"chat {more}", *more)
            self.assertEqual(self.said_by(*who, cpu=self.JAM), (1, self.WAITS_FOR_CPU.why))
            self.later(1800)
            self.assertEqual(self.said_by(*who, cpu=self.JAM), answer)
            self.later(60)

    def test_the_queue_of_the_runs_does_not_count(self):
        self.other_run()
        waiting = self.place.join_queue(NOW)
        self.addCleanup(waiting.close)
        self.assert_starts(self.ask(START, "a"))

    def test_a_reserved_turn_is_for_the_one_that_asked(self):
        self.assert_starts(self.ask(RESERVE, "a"))
        self.assertEqual(self.ask(RESERVE, "b"), self.OTHER_TURN)
        self.assertEqual(self.ask(START), self.OTHER_TURN)
        self.assert_starts(self.ask(START, "a", after=119), "it is its turn")
        self.assertEqual(self.ask(START, "a"), self.JUST_STARTED)

    def test_the_agent_that_a_precheck_wakes_gets_its_worker_although_it_takes_memory_itself(self):
        self.ask(RESERVE, "a", idle=True)
        self.assert_starts(self.ask(START, "a", self.SHORT, after=30, idle=True), "it is its turn")

    def test_after_its_turn_it_needs_memory_as_the_others_do(self):
        self.ask(RESERVE, "a")
        self.assertEqual(self.ask(START, "a", self.SHORT, after=120), self.WAITS_FOR_MEMORY)

    def test_soon_says_that_only_the_turn_of_another_is_in_the_way(self):
        def soon(memory=self.ROOM):
            self.ask(LOOK, "b", memory)
            return self.soon

        self.assertFalse(soon())
        for step in (RESERVE, START):
            self.ask(step, "a")
            self.assertEqual((soon(), soon(self.SHORT)), (True, False))
        self.ask(RESERVE, "c")
        self.assertFalse(soon())

    def test_a_turn_that_is_not_used_ends_and_then_goes_to_another(self):
        self.assert_starts(self.ask(RESERVE, "a"))
        self.assert_starts(self.ask(RESERVE, "a", after=119), "it is its turn")
        self.assertEqual(self.ask(RESERVE, "b"), self.OTHER_TURN)
        self.assertEqual(self.ask(RESERVE, "a", after=1), self.BEHIND)
        self.assert_starts(self.ask(RESERVE, "b"))

    def test_an_agent_that_comes_after_its_turn_can_still_start(self):
        self.ask(RESERVE, "a")
        self.assert_starts(self.ask(START, "a", after=120))

    def test_a_look_leaves_nothing(self):
        self.assert_starts(self.ask(LOOK))
        self.assert_starts(self.ask(LOOK))
        self.assert_starts(self.ask(START))
        self.assertEqual(self.ask(LOOK), self.JUST_STARTED)
        self.assertIn("1 AI workers started", gate_report.report(self.place))

    def test_with_no_worker_of_its_own_it_waits_for_memory_half_an_hour_and_no_longer(self):
        self.ask(RESERVE, "a", self.SHORT, idle=True)
        self.assertEqual(self.ask(RESERVE, "a", self.SHORT, after=1799, idle=True), self.WAITS_FOR_MEMORY)
        self.assert_starts(self.ask(RESERVE, "a", self.SHORT, after=1, idle=True), "there was no room for too long")
        self.assert_starts(self.ask(START, "a", self.SHORT, after=30, idle=True), "it is its turn")
        self.assertEqual(self.ask(RESERVE, "a", self.SHORT, after=1800, idle=True), self.WAITS_FOR_MEMORY)

    def test_each_automation_has_a_half_hour_of_its_own(self):
        for who in "ab":
            self.assertEqual(self.ask(RESERVE, who, self.SHORT, idle=True), self.WAITS_FOR_MEMORY)
        self.assert_starts(self.ask(START, "a", self.SHORT, after=1800, idle=True), "there was no room for too long")
        self.assertEqual(self.ask(START, "b", self.SHORT, idle=True), self.JUST_STARTED)
        self.assert_starts(self.ask(START, "b", self.SHORT, after=60, idle=True), "there was no room for too long")

    def test_the_half_hour_begins_again_when_there_was_room_or_a_worker_ran(self):
        for memory, idle in ((self.ROOM, True), (self.SHORT, False)):
            with self.subTest(memory=memory, idle=idle):
                self.ask(START, "a", self.SHORT, after=60, idle=True)
                self.ask(START, "a", memory, after=1700, idle=idle)
                self.assertEqual(self.ask(START, "a", self.SHORT, after=100, idle=True), self.WAITS_FOR_MEMORY)

    def test_the_half_hour_begins_again_for_one_that_did_not_ask_for_2_hours(self):
        self.ask(RESERVE, "a", self.SHORT, idle=True)
        self.ask(RESERVE, "b", self.SHORT, after=7000, idle=True)  # what others ask does not keep the wait of a
        self.assertEqual(self.ask(RESERVE, "a", self.SHORT, after=200, idle=True), self.WAITS_FOR_MEMORY)
        self.assertEqual(self.ask(RESERVE, "a", self.SHORT, after=1799, idle=True), self.WAITS_FOR_MEMORY)
        self.assert_starts(self.ask(RESERVE, "a", self.SHORT, after=1, idle=True), "there was no room for too long")

    def test_one_that_keeps_asking_starts_after_half_an_hour_also_when_it_asks_rarely(self):
        for minutes in (1, 10, 30, 119):
            with self.subTest(minutes=minutes):
                who = f"every {minutes}"
                self.assertEqual(self.ask(RESERVE, who, self.SHORT, after=120, idle=True), self.WAITS_FOR_MEMORY)
                for _ in range(minutes, 30, minutes):
                    self.assertEqual(self.ask(RESERVE, who, self.SHORT, after=60 * minutes, idle=True),
                                     self.WAITS_FOR_MEMORY)
                self.assert_starts(self.ask(RESERVE, who, self.SHORT, after=60 * minutes, idle=True),
                                   "there was no room for too long")

    def test_after_half_an_hour_without_room_an_agent_that_comes_after_its_turn_can_still_start(self):
        self.ask(RESERVE, "a", self.SHORT, idle=True)
        self.ask(RESERVE, "a", self.SHORT, after=1800, idle=True)
        self.assert_starts(self.ask(START, "a", self.SHORT, after=120, idle=True), "there was no room for too long")

    def test_a_clock_that_goes_back_stops_nobody(self):
        self.ask(START, "a", self.SHORT)
        self.ask(START, "a", after=60)
        self.assert_starts(self.ask(START, "b", after=-7200))

    def test_starts_as_before_when_memory_cannot_be_read(self):
        for _ in range(2):
            self.assert_starts(self.ask(START, "a", ValueError("no MemAvailable")), "the free memory cannot be read")
        text = gate_report.report(self.place)
        self.assertIn("2 AI workers started", text)
        self.assertIn("exceptions: memory-unreadable 2", text)

    def test_starts_as_before_when_the_gate_fails(self):
        os.mkdir(self.place.worker_turn)
        for _ in range(2):
            self.assert_starts(self.ask(START, "a", self.SHORT), "the gate failed")
        self.assertIn("exceptions: gate-failed 2", gate_report.report(self.place))
        shutil.rmtree(self.place.path)
        with open(self.place.path, "w", encoding="utf-8"):
            pass
        self.assert_starts(self.ask(START, "a", self.SHORT), "the gate failed")

    def test_starts_as_before_when_another_one_hangs_with_the_lock(self):
        with open(self.place.worker_turn, "a", encoding="utf-8") as f:
            machine_gate.try_lock(f)
            self.assert_starts(self.ask(START, "a", self.SHORT), "the gate failed")

    def test_a_file_that_was_cut_off_counts_as_none(self):
        self.ask(START, "a")
        with open(self.place.worker_turn, "w", encoding="utf-8") as f:
            f.write('{"who": nu')
        self.assert_starts(self.ask(START, "a"))
        self.assertEqual(self.ask(START, "a"), self.JUST_STARTED)

    def test_of_many_that_ask_at_once_one_gets_the_turn(self):
        asking = [self.command("--who", str(number)) for number in range(8)]
        said = [one.communicate(timeout=60)[0] for one in asking]
        self.assertEqual(sorted(one.returncode for one in asking), [0] + [1] * 7)
        self.assertEqual(sorted(said), ["a worker has to wait: another one has only just started (8.0 GB free)\n"] * 7
                         + ["a worker may start: there is room (8.0 GB free)\n"])

    def test_a_long_log_moves_aside_and_still_counts(self):
        limits = dataclasses.replace(machine_gate.LIMITS, log_bytes=100)
        for _ in range(2):
            self.ask(START, after=60, limits=limits)
        self.assertTrue(os.path.exists(self.place.old_worker_log))
        self.assertIn("2 AI workers started", gate_report.report(self.place))

    def test_the_report_counts_the_waits_by_reason(self):
        self.ask(START, "a")
        for _ in range(3):
            self.ask(RESERVE, "a")
        for _ in range(2):
            self.ask(RESERVE, "b", self.SHORT, after=60)
        self.ask(RESERVE, "a")  # a yes that starts nobody
        text = gate_report.report(self.place)
        self.assertIn("1 AI workers started", text)
        self.assertIn("told to wait 5 times: another one has only just started 3, less than 3 GB of memory is free 2", text)


class Report(Case):
    def log(self, run, *events):
        log = machine_gate.Log(self.place, run, lambda: NOW, self.said.append)
        for event, more in events:
            log.add(event, **more)
        return log

    def test_sums_up_what_the_log_has(self):
        gone = subprocess.Popen(["true"])
        gone.wait()

        def wait(pid=gone.pid):
            return "wait", {"pid": pid, "where": "/work/a", "command": "x"}

        def start(waited, others=0, why="idle"):
            return "start", {"why": why, "waited": waited, "others": others, "load": None}

        self.log("a", wait(), start(0), ("end", {"outcome": "passed"}))
        self.log("b", wait(), start(120, 1, "room"), ("end", {"outcome": "failed"}))
        self.log("c", wait(), start(2700, 2, "waited-too-long"), ("end", {"outcome": "timeout"})) \
            .trouble("waited-too-long", "x")
        self.log("d", wait(), start(60))
        self.log("e", wait(os.getpid()))
        for reader in ("f", "g"):  # two runs saw the same lock
            self.log(reader, wait(), ("end", {"outcome": "interrupted"})).trouble("lock-left", "x", "b")
        with open(self.place.log, "a", encoding="utf-8") as f:
            f.write('{"event": "wai')
        text = gate_report.report(self.place)
        for part in ("7 runs", "interrupted 2, passed 1, failed 1, timeout 1, no end in the log 1, waiting now 1",
                     "median 1m, longest 45m, 3 of 4 at all", "most 3; 1 at once 2 times, 2 at once 1 times",
                     "exceptions: interrupted 2, waited-too-long 1, timeout 1, no end in the log 1",
                     "may have kept after its run: 1"):
            self.assertIn(part, text)

    def test_an_empty_log(self):
        self.assertIn("No runs", gate_report.report(self.place))

    def test_a_long_log_moves_aside_and_still_counts(self):
        limits = dataclasses.replace(machine_gate.LIMITS, log_bytes=100)
        for run in ("a", "b"):
            log = self.log(run, ("wait", {"pid": os.getpid(), "where": "/", "command": "x" * 100}))
            log.rotate(limits.log_bytes)
        self.assertFalse(os.path.exists(self.place.log))
        self.assertIn("1 runs", gate_report.report(self.place))


class ReadLoad(unittest.TestCase):
    def test_this_machine_tells_its_load(self):
        load = machine_gate.read_load()
        self.assertGreaterEqual(load.cpu, 0)
        self.assertTrue(0 <= load.memory <= 100, load)

    def test_the_memory_of_a_mac(self):
        vm_stat = ("Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
                   "Pages free:                               10000.\n"
                   "Pages active:                            300000.\n"
                   "Pages inactive:                          200000.\n"
                   "Pages speculative:                         2144.\n")
        self.assertEqual(machine_gate.memory_free_on_macos(vm_stat), (10000 + 200000 + 2144) * 16384)

    def test_this_machine_tells_its_memory(self):
        self.assertGreater(machine_gate.read_memory().free, 0)

    def test_this_machine_tells_how_busy_its_cpu_was(self):
        self.assertGreaterEqual(machine_gate.read_cpu(), 0)
        with mock.patch.object(machine_gate, "PROC", "/nowhere"):  # as on a Mac
            self.assertGreaterEqual(machine_gate.read_cpu(), 0)


if __name__ == "__main__":
    unittest.main()
