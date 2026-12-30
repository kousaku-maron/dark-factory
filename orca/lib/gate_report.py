"""Sums up the logs of machine_gate.py: `python3 orca/lib/machine_gate.py report`."""
from __future__ import annotations

import collections
import statistics
import time

from machine_gate import START, alive, duration, parse


def report(place):
    return "\n".join([_report_runs(place), *_report_workers(place)])


def _lines(*paths):
    lines = []
    for path in paths:
        try:
            with open(path, encoding="utf-8") as f:
                lines += [parse(line) for line in f]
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
        out.append(f"  waited: median {duration(statistics.median(waits))}, longest {duration(max(waits))}, "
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
    if alive(events["wait"]["pid"]):
        return "running now" if "start" in events else "waiting now"
    return NO_END


def _counts(counter):
    return ", ".join(f"{name} {count}" for name, count in counter.most_common())
