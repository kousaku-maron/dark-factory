"""Runs a command when this machine has room for it right now, and otherwise ends at once without running it.

    python3 -I dev/lib/start_now.py <text> <command>...   # exits with 75 and prints the text when it does not run it
    python3 -I dev/lib/start_now.py check                 # exits 0: this Python can run it

`machine_gate.py run` waits for a turn instead. This one starts only when no run goes on and none waits, so it never
goes ahead of one that waits, and it never waits itself. The rest is the same, and the code of it is there.
"""
import functools
import os
import sys

# `python3 -I` puts no folder of this repository on the path.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "orca", "lib"))
import machine_gate as gate  # noqa: E402  pylint: disable=wrong-import-position

EX_TEMPFAIL = 75  # as in sysexits.h: it did not happen now and may work later

REFUSED = {**gate.WAITS_FOR, "running": "another run goes on"}


def start_now(place, about, machine, limits, log, say, text):
    """The Slot of this run, or the end of this process. text: what to do instead. Of two that come at once one starts,
    because it holds the lock until it has its Slot."""
    with open(place.gate, "a", encoding="utf-8") as lock:
        first = gate.try_lock(lock) and not place.waiting()
        view = gate.look(place, machine, limits, log)
        if not first:
            answer = gate.Answer(False, "not-first")
        elif view.running:
            answer = gate.Answer(False, "running")
        else:
            # decide() starts anything on a machine where nothing runs. This asks it about one more run beside another,
            # which started long ago, so that only the load counts.
            answer = gate.decide(1, None, view.load, limits)
        if answer.start:
            log.rotate(limits.log_bytes)
            return gate.start_run(place, about, machine, log, view, answer.why)
    log.add("end", outcome="refused", why=answer.why)
    say(f"does not start: {REFUSED[answer.why]}. {view.what_goes_on(machine.wall())}\n{text}")
    sys.exit(EX_TEMPFAIL)


if __name__ == "__main__" and sys.argv[1:] != ["check"]:
    advice, *command = sys.argv[1:]
    sys.exit(gate.exit_code(gate.run(command, gate.Place(), gate.Machine(),
                                     wait=functools.partial(start_now, text=advice))))
