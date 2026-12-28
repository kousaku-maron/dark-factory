#!/usr/bin/env python3
"""The run state of hierophant-green, for the agent. It never adds, extends, or stops a registration.

    state.py [--home DIR] show                   pending.json, progress.json, and the registrations
    state.py [--home DIR] handled <id> <ts> [<reply ts>]
                                                 nothing to post: the messages that woke you need no reply. <ts>
                                                 is that of the last one (pending `new`). <reply ts> is that of a
                                                 reply slack.py post could not record, as it says
    state.py [--home DIR] consult <id> [<hours>] do not wake for this thread while you wait on the consult
                                                 bot (default 2 hours); slack.py post or handled ends it
    state.py [--home DIR] ack-expired <id> <expires_at>
                                                 the owner has been told this registration expired at <expires_at>
    state.py [--home DIR] ack-stopped <id> <at>  the owner has been told why reading this thread stopped at <at>
    state.py [--home DIR] done <created_at>      deletes the pending.json with this created_at, and the attachments
                                                 slack.py files saved, at the end of a run
"""
import datetime
import json
import sys
import time

import hierophant
import state_writer
from hierophant import Problem

USAGE = __doc__.split("\n\n", 1)[1]
CONSULT_HOURS = 2


def checked_ts(text):
    if not hierophant.TS_TEXT.fullmatch(text):
        raise Problem(f"{text}: not the ts of a message")
    return text


def mark_handled(home, reg_id, up_to, posted_ts=None, text=""):
    """Everything up to up_to is handled, the last of the messages that woke the agent, and any consult wait ends. When
    a newer message (woke_ts) woke another run meanwhile, that message and that run's wait stay. After a reply, its ts
    never wakes the agent. With a reply but no ts from the adapter, everything up to now is handled, and the reply's
    text is kept so that the precheck can tell the reply apart when it reads it (unmatched_reply)."""
    with state_writer.locked(home) as writer:
        p = hierophant.load_progress(home).get(reg_id, {})
        woke = float(p.get("woke_ts") or 0)
        handled = max(min(float(up_to), woke), float(p.get("handled_ts") or 0))
        fields = {"consult_until": None} if float(up_to) >= woke else {}
        if posted_ts:
            fields["posted"] = ((p.get("posted") or []) + [posted_ts])[-hierophant.POSTED_KEPT:]
        elif posted_ts == "":
            handled = max(handled, time.time())
            fields["unmatched_reply"] = {"text": text, "at": hierophant.iso(hierophant.now())}
        return hierophant.update_progress(writer, home, reg_id, handled_ts=f"{handled:.6f}", **fields)


def wait_for_consult(home, reg_id, hours):
    until = hierophant.now() + datetime.timedelta(hours=hours)
    with state_writer.locked(home) as writer:
        return hierophant.update_progress(writer, home, reg_id, consult_until=hierophant.iso(until))


def ack_expired(home, reg_id, expires_at):
    with state_writer.locked(home) as writer:
        reg = registration(home, reg_id)
        if reg["expires_at"] != expires_at:
            raise Problem(f"{reg_id}: registered again, until {reg['expires_at']}; nothing was acknowledged")
        return hierophant.update_progress(writer, home, reg_id, expiry_reported=expires_at)


def ack_stopped(home, reg_id, at):
    with state_writer.locked(home) as writer:
        registration(home, reg_id)
        stopped = hierophant.load_progress(home).get(reg_id, {}).get("stopped")
        if not stopped:
            raise Problem(f"{reg_id}: not stopped; it was registered again")
        if stopped["at"] != at:
            raise Problem(f"{reg_id}: stopped again at {stopped['at']}: {stopped['reason']}; nothing was acknowledged")
        return hierophant.update_progress(writer, home, reg_id, stop_reported=at)


def done(home, created_at):
    """A run that sits still for over 20 minutes counts as dead, and the precheck may wake the next one. When it ends
    after all, pending.json and the attachments are not its own."""
    with state_writer.locked(home) as writer:
        pending = hierophant.read_json(hierophant.state_path(home, "pending.json"))
        if pending and pending.get("created_at") != created_at:
            raise Problem(f"pending.json is of another run, created at {pending.get('created_at')}; nothing was deleted")
        writer.delete_files()
        writer.write_pending(None)


def registration(home, reg_id):
    reg = hierophant.find(hierophant.load_threads(home), reg_id)
    if reg is None:
        raise Problem(f"{reg_id}: no such registration")
    return reg


def main(argv):
    home, rest = hierophant.home_arg(argv)
    try:
        if rest == ["show"]:
            print(json.dumps({"pending": hierophant.read_json(hierophant.state_path(home, "pending.json")),
                              "progress": hierophant.load_progress(home),
                              "threads": hierophant.load_threads(home)}, ensure_ascii=False, indent=1))
            return 0
        if len(rest) in (3, 4) and rest[0] == "handled":
            registration(home, rest[1])
            print(json.dumps(mark_handled(home, rest[1], *map(checked_ts, rest[2:]))))
            return 0
        if len(rest) in (2, 3) and rest[0] == "consult":
            registration(home, rest[1])
            hours = float(rest[2]) if len(rest) == 3 else CONSULT_HOURS
            print(json.dumps(wait_for_consult(home, rest[1], hours)))
            return 0
        if len(rest) == 3 and rest[0] in ("ack-expired", "ack-stopped"):
            ack = ack_expired if rest[0] == "ack-expired" else ack_stopped
            print(json.dumps(ack(home, rest[1], rest[2])))
            return 0
        if len(rest) == 2 and rest[0] == "done":
            done(home, rest[1])
            return 0
    except (Problem, ValueError, state_writer.LockBusy) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    return hierophant.usage_exit(USAGE)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
