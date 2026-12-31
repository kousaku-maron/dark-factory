"""The wait of an agent whose worker is next in line, while another worker has only just started.

The agent does not try again in the same run, so without this wait the work stays where it is until a later one."""
import time

import machine_gate

TURN_SECONDS = 90  # an agent may stop a command after 2 minutes


def wait_for_turn(who):
    """Returns once nothing but room is in the way of who, or after TURN_SECONDS, and at once when there is no room or
    somebody else is first. While it waits, who has its place in line, before those that ask later. Call it without a
    lock, and then machine_gate.ask_for_worker(START, who), which decides."""
    stop_at = time.monotonic() + TURN_SECONDS
    if not machine_gate.ask_for_worker(machine_gate.LOOK, who).soon:
        return
    # LOOK leaves no place in line. There is room, so who has no wait for room that this ask could end.
    machine_gate.ask_for_worker(machine_gate.RESERVE, who)
    while time.monotonic() < stop_at and machine_gate.ask_for_worker(machine_gate.LOOK, who).soon:
        time.sleep(1)
