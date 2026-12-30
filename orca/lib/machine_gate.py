"""Lets heavy work start on this machine only when there is room for it, one start at a time.

    python3 orca/lib/machine_gate.py run <command>...   # waits for its turn, then runs the command (dev/lib/take-turn.sh)
    python3 orca/lib/machine_gate.py worker [--look]    # may one more AI worker start now? Exits 0 for yes, 1 for wait
    python3 orca/lib/machine_gate.py report             # sums up the logs: waits, runs at once, what went wrong

An AI worker mostly waits for its model, so ask_for_worker() looks only at the memory, and never at the CPU or at the
queue of the runs. The heavy tests of a worker wait in that queue themselves.

Everything is in one folder per machine and user (Place), which may vanish at any time nothing runs:

    waiting/     one file per run that waits, named by when it came, and locked for as long as it waits
    gate.lock    held by the one that is first in the queue, while it looks at the machine. The one that came first
                 takes it, so runs start in the order they came
    running/     one file per run that started, locked for as long as it runs
    last-start   its modification time is when the last run started
    log.jsonl    one line per event; log.1.jsonl holds the older ones
    worker-turn  who may start the next AI worker and until when (Turn), locked while somebody asks
    workers.jsonl, workers.1.jsonl  the same as the logs above, for the AI workers

A file in waiting/ or running/ that nobody locks is left over, and whoever sees it deletes it.

There is no process that manages this. flock frees the lock of a process that dies, however it dies, and Python opens
files so that no child gets them, so a program that a test leaves behind holds nothing.

A failure of the gate never stops the work: run() then says so, logs it, and runs the command without a turn, and
ask_for_worker() says so, logs it, and answers yes.

It does not see work that starts without it, other than by the load it makes. Python standard library only, and one
file, so that `python3 -I` runs it.
"""
from __future__ import annotations

import argparse
import collections
import contextlib
import dataclasses
import fcntl
import json
import os
import re
import select
import signal
import stat
import statistics
import subprocess
import sys
import time
import uuid

# Any value skips the gate. A run sets "<pid of the gate>.<run>" for its command, so a run inside it never waits.
SKIP = "DARK_FACTORY_GATE"
FOLDER = "DARK_FACTORY_GATE_DIR"  # another folder, for tests
PROC = os.environ.get("DARK_FACTORY_GATE_PROC", "/proc")  # another meminfo and pressure/, for tests


@dataclasses.dataclass(frozen=True)
class Limits:
    start_gap: float = 60  # between two starts, because the load of a run shows only after a while
    look_every: float = 10
    longest_wait: float = 45 * 60  # then the load and the queue count no more, but start_gap still does
    # The longest of the runs that passed before there was a gate took 40 minutes, at a load average of 80 on 6 CPUs.
    longest_run: float = 90 * 60
    stop_grace: float = 10  # for each step of _stop_all()
    say_every: float = 60
    log_bytes: int = 1_000_000  # of log.jsonl, about 1000 runs
    # There is room when the CPU and the memory are both below these percentages of their Load.
    room: dict = dataclasses.field(default_factory=lambda: {"psi": (40, 5), "loadavg": (80, 85)})
    worker_memory: float = 3 * 2 ** 30  # bytes that must be free for one more worker and one run of the tests
    worker_turn: float = 120  # for the agent a precheck wakes: 9 of 10 ask for their first worker within 56 seconds
    worker_longest_wait: float = 30 * 60  # of short memory, for an Automation none of whose workers run


LIMITS = Limits()


# --- how busy the machine is ---

@dataclasses.dataclass(frozen=True)
class Load:
    """"psi": the time in which something waited for the CPU or for memory, in the last 10 seconds (Linux).
    "loadavg": the load average per CPU, and the memory in use. All in percent."""
    source: str
    cpu: float
    memory: float

    def __str__(self):
        if self.source == "psi":
            return f"CPU pressure {self.cpu:.0f}%, memory pressure {self.memory:.0f}%"
        return f"load average {self.cpu:.0f}% of the CPUs, memory {self.memory:.0f}% used"


def read_load():
    """The Load, or OSError or ValueError when this machine tells neither kind."""
    try:
        return Load("psi", _pressure("cpu"), _pressure("memory"))
    except (OSError, ValueError):
        return Load("loadavg", os.getloadavg()[0] / (os.cpu_count() or 1) * 100, _memory_used())


def _pressure(what):
    with open(f"{PROC}/pressure/{what}", encoding="ascii") as f:
        return _number(r"^some avg10=([\d.]+)", f.read())


def _memory_used():
    total = _meminfo("MemTotal") if _has_meminfo() else int(_output("sysctl", "-n", "hw.memsize"))
    return 100 - 100 * _memory_free() / total


def _memory_free():
    """The bytes a program can still get."""
    return _meminfo("MemAvailable") if _has_meminfo() else memory_free_on_macos(_output("vm_stat"))


def _has_meminfo():
    return os.path.exists(f"{PROC}/meminfo")


def _meminfo(what):
    with open(f"{PROC}/meminfo", encoding="ascii") as f:
        return _number(rf"^{what}:\s+(\d+) kB", f.read()) * 1024


def memory_free_on_macos(vm_stat):
    size = _number(r"page size of (\d+) bytes", vm_stat)
    return size * sum(_number(rf"^Pages {kind}:\s+(\d+)", vm_stat) for kind in ("free", "inactive", "speculative"))


def _number(pattern, text):
    found = re.search(pattern, text, re.MULTILINE)
    if not found:
        raise ValueError(f"no {pattern} in {text[:200]!r}")
    return float(found[1])


def _output(*command):
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=10, check=True).stdout
    except subprocess.SubprocessError as e:
        raise OSError(f"{command[0]}: {e}") from None


# --- the decision ---

@dataclasses.dataclass(frozen=True)
class Answer:
    start: bool
    why: str


def decide(running, since_start, load, limits=LIMITS):
    """running: how many runs go on. since_start: seconds since the last start, None when there was none, and below 0
    when the clock went back, which counts as long ago. load: None when it cannot be read."""
    if not running:
        return Answer(True, "idle")
    if since_start is not None and 0 <= since_start < limits.start_gap:
        return Answer(False, "just-started")
    if load is None:
        return Answer(True, "unmeasured")
    cpu, memory = limits.room[load.source]
    if load.cpu < cpu and load.memory < memory:
        return Answer(True, "room")
    return Answer(False, "busy")


WAITS_FOR = {
    "not-first": "another run is first in the queue",
    "just-started": "a run has only just started",
    "busy": "the machine is busy",
}


# --- the folder ---

class Place:
    def __init__(self, path=None):
        self.path = path or os.environ.get(FOLDER) or f"/tmp/dark-factory-gate-{os.getuid()}"
        self.gate, self.waiting_dir, self.running_dir, self.last_start, self.worker_turn = (
            os.path.join(self.path, name) for name in ("gate.lock", "waiting", "running", "last-start", "worker-turn"))
        self.log, self.old_log, self.worker_log, self.old_worker_log = (
            os.path.join(self.path, name)
            for name in ("log.jsonl", "log.1.jsonl", "workers.jsonl", "workers.1.jsonl"))

    def create(self):
        try:
            os.mkdir(self.path, 0o700)
        except FileExistsError:
            found = os.lstat(self.path)
            if not stat.S_ISDIR(found.st_mode) or found.st_uid != os.getuid():
                raise PermissionError(f"{self.path} is not a folder of this user") from None
        for folder in (self.waiting_dir, self.running_dir):
            os.makedirs(folder, exist_ok=True)

    def running(self):
        """What take_slot() wrote for each run that goes on."""
        return list(_locked_files(self.running_dir).values())

    def take_slot(self, about):
        return _locked_file(self.running_dir, "", about)

    def join_queue(self, now):
        # The time has the same number of digits each time, so the names sort by it.
        return _locked_file(self.waiting_dir, f"{int(now * 1e6):020d}-", {})

    def waiting(self, before=None):
        """How many runs wait, or how many of them came before the one with this Slot."""
        names = _locked_files(self.waiting_dir)
        return sum(before is None or name < os.path.basename(before.path) for name in names)

    def since_start(self, now):
        try:
            return now - os.stat(self.last_start).st_mtime
        except FileNotFoundError:
            return None

    def mark_start(self, now):
        with open(self.last_start, "a", encoding="utf-8"):
            os.utime(self.last_start, (now, now))


def _locked_files(folder):
    """What _locked_file() wrote into each file that is still locked, by name. Deletes the others. Many may do this at
    once: the shared lock keeps nobody from seeing that a file is free, and _locked_file() notices a deleted file."""
    found = {}
    for name in sorted(os.listdir(folder)):
        path = os.path.join(folder, name)
        try:
            with open(path, encoding="utf-8") as f:
                if _try_lock(f, fcntl.LOCK_SH):
                    os.unlink(path)
                else:
                    found[name] = _parse(f.read())
        except FileNotFoundError:
            pass
    return found


def _locked_file(folder, prefix, about):
    """The Slot of a new file that stays locked until its close(), or until this process ends."""
    while True:
        # A new name each time: _locked_files() may still be about to delete the last one.
        path = os.path.join(folder, prefix + uuid.uuid4().hex)
        f = open(path, "x", encoding="utf-8")
        try:
            fcntl.flock(f, fcntl.LOCK_EX)
            if os.path.exists(path):  # else _locked_files() saw it before the lock. Now nobody can delete it.
                f.write(json.dumps(about))
                f.flush()
                return Slot(path, f)
        except BaseException:
            f.close()
            raise
        f.close()


class Slot:
    def __init__(self, path, file):
        self.path, self.file = path, file

    def close(self):
        try:
            os.unlink(self.path)
        except OSError:
            pass
        self.file.close()


def _try_lock(f, kind=fcntl.LOCK_EX):
    try:
        fcntl.flock(f, kind | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


def _parse(text):
    """The JSON object in the text, or {}: a line or a file can be cut off."""
    try:
        found = json.loads(text)
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


class Log:
    """The events of one run: "wait", "start", and "end" once each, and "trouble" for each kind of thing that went
    wrong. A line that cannot be written is only said. files: the log and the older one, when not those of the runs."""

    def __init__(self, place, run, wall, say, files=None):
        self.run, self.wall, self.say = run, wall, say
        self.path, self.old_path = files or (place.log, place.old_log)
        self.troubles = set()

    def add(self, event, **more):
        line = json.dumps({"event": event, "run": self.run, "at": round(self.wall(), 1), **more}) + "\n"
        try:
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, line.encode())  # one write, so lines of two runs never mix
            finally:
                os.close(fd)
        except OSError as e:
            self.say(f"cannot log {event}: {e}")

    def trouble(self, kind, detail, about=None):
        """Once per run for each kind and what it is about."""
        if (kind, about) not in self.troubles:
            self.troubles.add((kind, about))
            self.say(f"{kind}: {detail}")
            self.add("trouble", kind=kind, detail=str(detail)[:300], about=about)

    def rotate(self, most):
        """Only the one that holds the lock does this, or two could each push the other's lines out."""
        try:
            if os.path.getsize(self.path) > most:
                os.replace(self.path, self.old_path)
        except FileNotFoundError:
            pass


# --- waiting for a turn ---

@dataclasses.dataclass(frozen=True)
class View:
    answer: Answer
    running: list
    load: Load | None
    problem: str | None  # why the load is None


def look(place, now, read=read_load, limits=LIMITS):
    running = place.running()
    load = problem = None
    try:
        load = read()
    except (OSError, ValueError) as e:
        problem = str(e)
    return View(decide(len(running), place.since_start(now), load, limits), running, load, problem)


class Interrupted(Exception):
    pass


class Machine:
    """The clocks, the load, and the signals. Tests have one of their own. The signals only end a sleep: whoever slept
    asks for stop_signal, so none arrives in the middle of something."""
    wall = staticmethod(time.time)
    steady = staticmethod(time.monotonic)
    load = staticmethod(read_load)
    stop_signal = None

    def __init__(self):
        self.woken, wake = os.pipe()
        os.set_blocking(wake, False)
        signal.set_wakeup_fd(wake, warn_on_full_buffer=False)
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            if signal.getsignal(number) != signal.SIG_IGN:  # as nohup and a background job want
                signal.signal(number, self._stop)
        signal.signal(signal.SIGCHLD, signal.SIG_DFL)  # when the caller ignores it, a child loses its exit code

    def _stop(self, number, _frame):
        self.stop_signal = number

    def sleep(self, seconds):
        """Until the time is over or a signal comes. The end of a child does not count: read_load() and _stop_all()
        start programs between two sleeps, and each would cut the next sleep short."""
        if select.select([self.woken], [], [], max(0, seconds))[0]:
            os.read(self.woken, 4096)

    def sleep_until_end(self, child, seconds):
        """sleep() that the end of the child ends too."""
        signal.signal(signal.SIGCHLD, lambda *_: None)
        try:
            if child.poll() is None:  # else it ended before the line above
                self.sleep(seconds)
        finally:
            signal.signal(signal.SIGCHLD, signal.SIG_DFL)


def wait_for_turn(place, about, machine, limits, log, say):
    """The Slot of this run, once it may start. Raises Interrupted."""
    began = machine.steady()
    said = None
    first = False
    with contextlib.closing(place.join_queue(machine.wall())) as ticket, open(place.gate, "a", encoding="utf-8") as gate:
        while True:
            if machine.stop_signal:
                raise Interrupted
            first = first or not place.waiting(before=ticket) and _try_lock(gate)
            view = look(place, machine.wall(), machine.load, limits)
            for run in view.running:
                if "pid" in run and not _alive(run["pid"]):
                    log.trouble("lock-left", f"process {run['pid']} is gone, but something holds its lock", run["run"])
            if view.problem:
                log.trouble("load-unreadable", view.problem)
            waited = machine.steady() - began
            left = limits.longest_wait - waited
            answer = view.answer if first else Answer(False, "not-first")
            # Not all at once: those that wait since the same jam also reach the limit together.
            if left <= 0 and not answer.start and view.answer.why != "just-started":
                log.trouble("waited-too-long", f"starts after {_duration(waited)} without a turn")
                answer = Answer(True, "waited-too-long")
            if answer.start:
                slot = place.take_slot({**about, "at": machine.wall()})
                place.mark_start(machine.wall())
                if first:
                    log.rotate(limits.log_bytes)
                log.add("start", why=answer.why, waited=round(waited, 1), others=len(view.running),
                        load=view.load and dataclasses.asdict(view.load))
                if said is not None:
                    say(f"starts after {_duration(waited)}")
                return slot
            if said is None or waited - said >= limits.say_every:
                said = waited
                say(_waiting_line(waited, answer, view, machine.wall()))
            machine.sleep(min(limits.look_every, left) if left > 0 else limits.look_every)


def _waiting_line(waited, answer, view, now):
    runs = ", ".join(f"{os.path.basename(run.get('where', '?'))} for {_duration(now - run.get('at', now))}"
                     for run in view.running)
    return (f"waited {_duration(waited)}: {WAITS_FOR[answer.why]}. Running: {runs or 'nothing'}. "
            f"{view.load or 'load unknown'}. {SKIP}=off starts without waiting.")


def _duration(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    minutes = seconds // 60
    return f"{minutes}m" if minutes < 60 else f"{minutes // 60}h{minutes % 60:02}m"


# --- one more AI worker ---

# What ask_for_worker() leaves behind when the answer is yes. LOOK: nothing. RESERVE: the turn is kept for the one that
# asks, which comes back with START. START: a worker starts right now, and the next one waits until its memory shows.
LOOK, RESERVE, START = "look", "reserve", "start"


@dataclasses.dataclass(frozen=True)
class Memory:
    free: float  # bytes
    pressure: float | None = None  # as in Load, None where nothing tells it


@dataclasses.dataclass(frozen=True)
class WorkerAnswer(Answer):
    memory: Memory | None = None
    soon: bool = False  # there is room, and only the turn of another one is in the way, for minutes at most

    def __str__(self):
        free = f" ({self.memory.free / 2 ** 30:.1f} GB free)" if self.memory else ""
        return f"a worker {'may start' if self.start else 'has to wait'}: {self.why}{free}"


@dataclasses.dataclass(frozen=True)
class Turn:
    """What the last one that asked left. Until `until`, only `who` may start a worker, or nobody when who is None,
    because one has just started. short_since: since when each Automation with no worker has found the memory short."""
    who: str | None = None
    until: float = 0
    short_since: dict = dataclasses.field(default_factory=dict)


def read_memory():
    try:
        return Memory(_memory_free(), _pressure("memory"))
    except (OSError, ValueError):
        return Memory(_memory_free())


def decide_worker(step, turn, who, idle, memory, now, limits=LIMITS):
    """(WorkerAnswer, the Turn it leaves). memory: None when it cannot be read. Then a turn is of no use, because it
    only waits until the memory of a new worker shows."""
    if memory is None:
        return WorkerAnswer(True, "the free memory cannot be read"), turn
    need = limits.worker_memory
    short = (f"less than {need / 2 ** 30:.0f} GB of memory is free" if memory.free < need else
             "programs wait for memory" if (memory.pressure or 0) >= limits.room["psi"][1] else None)
    since, others = min(now, turn.short_since.get(who, now)), {k: v for k, v in turn.short_since.items() if k != who}
    turn = dataclasses.replace(turn, short_since={**others, who: since} if short and idle else others)
    # A turn that starts in the future is of before the clock went back, and counts no more.
    kept = turn.until - max(limits.worker_turn, limits.start_gap) <= now < turn.until
    mine = who is not None and turn.who == who
    if kept and not mine:
        why = "another Automation is about to start one" if turn.who else "another one has only just started"
        return WorkerAnswer(False, why, memory, soon=not short), turn
    if step == RESERVE and mine and turn.until <= now < turn.until + limits.worker_turn:
        return WorkerAnswer(False, "its last turn ran out unused, so others come first", memory), turn
    # Its own turn is a promise: the agent it woke takes memory too, and would be refused for that again and again.
    if short and not (kept or idle and now - since >= limits.worker_longest_wait):
        return WorkerAnswer(False, short, memory), turn
    if step == START:
        turn = Turn(None, now + limits.start_gap, others)
    elif step == RESERVE and not kept:  # asking again makes its own turn no longer
        turn = dataclasses.replace(turn, who=who, until=now + limits.worker_turn)
    why = "it is its turn" if kept else "memory was short for too long" if short else "there is room"
    return WorkerAnswer(True, why, memory), turn


def ask_for_worker(step, who=None, idle=False, place=None, read=read_memory, limits=LIMITS, wall=time.time):
    """The WorkerAnswer to whether one more AI worker may start now. who: the folder an Automation keeps its state in,
    which RESERVE needs. idle: it has work, and none of its workers run. Then short memory keeps it waiting for
    worker_longest_wait, and no longer, or it would never start on a machine that has no more memory to give. Never
    waits longer than a moment, and never raises."""
    if os.environ.get(SKIP):
        return WorkerAnswer(True, f"{SKIP} is set")
    place, who = place or Place(), who and os.path.realpath(who)
    log = Log(place, who, wall, say, (place.worker_log, place.old_worker_log))
    memory = None
    try:
        place.create()
        try:
            memory = read()
        except (OSError, ValueError) as e:
            log.trouble("memory-unreadable", e)
        with open(place.worker_turn, "a+", encoding="utf-8") as f:
            _lock_soon(f)
            f.seek(0)
            saved = _parse(f.read())
            answer, turn = decide_worker(step, Turn(saved.get("who"), saved.get("until", 0), saved.get("short_since", {})),
                                         who, idle, memory, wall(), limits)
            if step != LOOK:
                f.truncate(0)
                f.write(json.dumps(dataclasses.asdict(turn)))
                f.flush()
                log.rotate(limits.log_bytes)
                log.add("worker", step=step, start=answer.start, why=answer.why,
                        memory=memory and dataclasses.asdict(memory))
        return answer
    except Exception as e:  # pylint: disable=broad-except # whatever it is, the work goes on
        log.trouble("gate-failed", f"{type(e).__name__}: {e}. The worker starts without a turn")
        return WorkerAnswer(True, "the gate failed", memory)


def _lock_soon(f):
    """The others hold this lock for milliseconds, so one that keeps it hangs."""
    for _ in range(20):
        if _try_lock(f):
            return
        time.sleep(0.1)
    raise TimeoutError(f"{f.name} stays locked")


# --- running the command ---

TIMEOUT = 124  # the exit code of timeout(1) too


def say(text):
    """Straight to stderr, and to nowhere when nobody can read it: a warning must not stop the tests."""
    try:
        os.write(2, f"machine-gate: {text}\n".encode())
    except OSError:
        pass


def run(command, place, machine, limits=LIMITS):
    """Waits for a turn and runs the command. Returns its exit code, TIMEOUT, or minus the signal that ended the run."""
    about = {"run": uuid.uuid4().hex[:12], "pid": os.getpid(), "where": _folder()}
    log = Log(place, about["run"], machine.wall, say)
    slot = None
    try:
        place.create()
        log.add("wait", pid=about["pid"], where=about["where"], command=" ".join(command)[:200])
        slot = wait_for_turn(place, about, machine, limits, log, say)
    except Interrupted:
        log.add("end", outcome="interrupted")
        return -machine.stop_signal
    except Exception as e:  # pylint: disable=broad-except # whatever it is, the tests must run
        log.trouble("gate-failed", f"{type(e).__name__}: {e}. The command starts without a turn")
    try:
        outcome, code = _supervise(command, about["run"], machine, limits)
    finally:
        if slot:
            slot.close()
    if outcome == "timeout":
        say(f"stopped the command and what it started, because it took over {_duration(limits.longest_run)}")
    log.add("end", outcome=outcome, code=code)
    return code


def _folder():
    try:
        return os.getcwd()
    except OSError:  # it is deleted
        return "?"


def _supervise(command, run_id, machine, limits):
    # In the process group of this process, so that Ctrl-C, Ctrl-Z, and a kill of the group reach the tests as they
    # would without the gate. No file of this process is inheritable; others the caller opened are for the command.
    mark = f"{os.getpid()}.{run_id}"
    child = subprocess.Popen(command, env={**os.environ, SKIP: mark}, close_fds=False)
    stop_at = machine.steady() + limits.longest_run
    while child.poll() is None and not machine.stop_signal and machine.steady() < stop_at:
        machine.sleep_until_end(child, stop_at - machine.steady())
    code = child.returncode
    if code is None and not machine.stop_signal:
        _stop_all(child, mark, machine, limits, told=False)
        return "timeout", TIMEOUT
    if code is not None and code < 0:
        code = 128 - code
    # The command may end on a signal before this process gets it, or without it. Its tests can still run then.
    if code is None or code in (128 + signal.SIGINT, 128 + signal.SIGTERM, 128 + signal.SIGKILL):
        _stop_all(child, mark, machine, limits, told=True)
        return "interrupted", -machine.stop_signal if machine.stop_signal else code
    return "failed" if code else "passed", code


def _stop_all(child, mark, machine, limits, told):
    """Ends the command and what it started: SIGTERM once for each, so that the cleanup a test starts on it can end,
    and SIGKILL for what is left. told: a signal came from outside. Ctrl-C and timeout(1) send it to the tests too, and
    a second one would cut their cleanup short, so the first step only waits."""
    known = _processes_of({child.pid} if child.poll() is None else set(), mark)
    for number in (*([None] if told else []), signal.SIGTERM, signal.SIGKILL):
        # The parents first, which have the lower numbers: a test whose child ends goes on to its cleanup, and its own
        # signal would come in the middle of that.
        for pid in sorted(known) if number else ():
            _send(pid, number)
        stop_at = machine.steady() + limits.stop_grace
        while machine.steady() < stop_at:
            child.poll()  # or it stays as a zombie
            known = _processes_of({pid for pid in known if _alive(pid)}, mark)
            if not known:
                return
            if number == signal.SIGKILL:
                for pid in known:
                    _send(pid, number)
            machine.sleep(0.2)


def _processes_of(known, mark):
    """The known processes and all that came from them. A process whose parent is gone is found by the mark in its
    environment. That works only on Linux, and not when a test took the mark away."""
    found = known | {int(pid) for pid in _listed("/proc") if pid.isdigit() and _has_mark(pid, mark)}
    try:
        table = [tuple(map(int, line.split())) for line in _output("ps", "-A", "-o", "pid=", "-o", "ppid=").splitlines()]
    except (OSError, ValueError):
        return found
    size = 0
    while size != len(found):
        size = len(found)
        found |= {pid for pid, parent in table if parent in found}
    return found


def _listed(folder):
    try:
        return os.listdir(folder)
    except OSError:
        return []


def _has_mark(pid, mark):
    try:
        with open(f"/proc/{pid}/environ", "rb") as f:
            return f"{SKIP}={mark}".encode() in f.read().split(b"\0")
    except OSError:
        return False


def _send(pid, number):
    try:
        os.kill(pid, number)
    except OSError:
        pass


# --- the report ---

def report(place):
    return "\n".join([_report_runs(place), *_report_workers(place)])


def _lines(*paths):
    lines = []
    for path in paths:
        try:
            with open(path, encoding="utf-8") as f:
                lines += [_parse(line) for line in f]
        except FileNotFoundError:
            pass
    return lines


def _times(lines):
    times = [time.strftime("%Y-%m-%d %H:%M", time.localtime(line["at"])) for line in lines if "at" in line]
    return f"from {times[0]} to {times[-1]}"


def _report_workers(place):
    lines = _lines(place.old_worker_log, place.worker_log)
    if not lines:
        return ["No AI worker asked for a start."]
    asked = [line for line in lines if line.get("event") == "worker"]
    starts = collections.Counter(line["why"] for line in asked if line["start"] and line["step"] == START)
    waits = collections.Counter(line["why"] for line in asked if not line["start"])
    troubles = collections.Counter(line["kind"] for line in lines if line.get("event") == "trouble")
    return [f"{sum(starts.values())} AI workers started {_times(lines)}",
            f"  why they started: {_counts(starts) or 'none'}",
            f"  told to wait {sum(waits.values())} times: {_counts(waits) or 'never'}",
            f"  exceptions: {_counts(troubles) or 'none'}"]


def _report_runs(place):
    lines = _lines(place.old_log, place.log)
    runs, troubles = {}, collections.Counter()
    left = set()
    for line in lines:
        event = line.get("event")
        if event == "wait":
            runs[line["run"]] = {event: line}
        elif event == "trouble":
            if line["kind"] == "lock-left":
                left.add(line["about"])
            else:
                troubles[line["kind"]] += 1
        elif line.get("run") in runs:
            runs[line["run"]][event] = line
    if not lines:
        return f"No runs in {place.path}."

    ends = collections.Counter(_state(events) for events in runs.values())
    starts = [events["start"] for events in runs.values() if "start" in events]
    at_once = collections.Counter(start["others"] + 1 for start in starts)
    waits = [start["waited"] for start in starts]
    whys = collections.Counter(start["why"] for start in starts)
    out = [f"{len(runs)} runs {_times(lines)} ({place.path})",
           f"  how they ended: {_counts(ends)}",
           f"  why they started: {_counts(whys)}"]
    if waits:
        out.append(f"  waited: median {_duration(statistics.median(waits))}, longest {_duration(max(waits))}, "
                   f"{sum(wait >= 1 for wait in waits)} of {len(waits)} at all")
        out.append(f"  running at once, counted at each start: most {max(at_once)}; "
                   + ", ".join(f"{n} at once {count} times" for n, count in sorted(at_once.items())))
    for name in ("timeout", "interrupted", NO_END):
        if ends[name]:
            troubles[name] = ends[name]
    out.append(f"  exceptions: {_counts(troubles) or 'none'}")
    out.append(f"  locks that something may have kept after its run: {len(left)}")
    return "\n".join(out)


NO_END = "no end in the log"


def _state(events):
    if "end" in events:
        return events["end"]["outcome"]
    if _alive(events["wait"]["pid"]):
        return "running now" if "start" in events else "waiting now"
    return NO_END


def _counts(counter):
    return ", ".join(f"{name} {count}" for name, count in counter.most_common())


def main(limits=LIMITS):
    parser = argparse.ArgumentParser(description="One start of heavy work at a time on this machine.")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("check", help="exits 0: this Python can run the gate")
    actions.add_parser("report", help="sums up the logs")
    actions.add_parser("worker", help="exits 0 when one more AI worker may start now, and 1 when it has to wait; the "
                       "next one then waits a minute").add_argument("--look", action="store_true", help="only ask")
    actions.add_parser("run", help="waits for a turn and runs the command").add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.action == "run":
        code = run(args.command, Place(), Machine(), limits)
        if code < 0:  # ends as the signal does, so that a loop around this ends too
            signal.signal(-code, signal.SIG_DFL)
            os.kill(os.getpid(), -code)
        return code
    if args.action == "worker":
        answer = ask_for_worker(LOOK if args.look else START, limits=limits)
        print(answer)
        return 0 if answer.start else 1
    if args.action == "report":
        print(report(Place()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
