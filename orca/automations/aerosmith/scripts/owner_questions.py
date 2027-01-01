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
    """The reminders of aerosmith, by its ledger as it is now."""
    ledger = work_ledger.read_ledger(state) or work_ledger.empty_ledger(None)

    def waits(tid):
        task = ledger["tasks"].get(tid, {})
        return task.get("state") == work_ledger.STOPPED and bool(ledger["tickets"][task["ticket"]].get("active"))

    return reminders.Reminders(state, state_writer.locked, ("stop",),
                               lambda _, question: any(waits(tid) for tid in question["tasks"]))
