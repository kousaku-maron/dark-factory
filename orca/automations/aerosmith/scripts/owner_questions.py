"""What the owner was asked about tasks that stopped at a limit: of workers that did not finish them or did no work on them, or
of an issue from GitHub that came back. Each is in owner-questions.json, so that the owner is reminded until they answer
(reminders.py). Python standard library only.
"""
import state_writer
import work_ledger

import reminders  # state_writer puts orca/lib on sys.path

WORKER_LOST = "worker_lost"  # the kind of the events that ask one


def find(tasks, item, prompt):
    """The question that the owner was asked about these tasks on the item, or raises reminders.NotAsked. Call it without
    the lock."""
    return dict(reminders.find_question(item, prompt), tasks=sorted(tasks))


def idle_name(tasks):
    return f"idle:{','.join(sorted(tasks))}"


def of(state):
    """The reminders of aerosmith."""
    def stands(_, question):
        ledger = work_ledger.read_ledger(state) or work_ledger.empty_ledger(None)
        tasks = [ledger["tasks"][tid] for tid in question["tasks"] if tid in ledger["tasks"]]
        return any(t["state"] == work_ledger.STOPPED and ledger["tickets"][t["ticket"]].get("active") for t in tasks)
    return reminders.Reminders(state, state_writer.locked, ("stop",), stands)
