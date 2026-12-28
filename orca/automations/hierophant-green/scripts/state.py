#!/usr/bin/env python3
"""The run state of hierophant-green, for the agent. It never adds, extends, or stops a registration.

    state.py [--home DIR] show                   pending.json, progress.json, the registrations, and as `unanswered`, per
                                                 registration that pending.json says expired or stopped, the messages
                                                 that woke a run and got no answer
    state.py [--home DIR] handled <id> <ts> [<reply ts>]
                                                 nothing to post: the messages that woke you need no reply. <ts>
                                                 is that of the last one (pending `new`). <reply ts> is that of a
                                                 reply slack.py post could not record, as it says
    state.py [--home DIR] handled <id> <ts> --text-file <path> --posted-at <when>
                                                 the same for a reply whose ts Slack did not tell
    state.py [--home DIR] consult <id> <ts> [<hours>]
                                                 do not wake for this thread while you wait on the consult bot
                                                 (default 2 hours); slack.py post or handled ends it. <ts> is that
                                                 of the last message that woke you, as for handled
    state.py [--home DIR] ack-expired <id> <expires_at>
                                                 the owner has been told this registration expired at <expires_at>
    state.py [--home DIR] ack-stopped <id> <at>  the owner has been told why reading this thread stopped at <at>
    state.py [--home DIR] done <created_at>      deletes the pending.json with this created_at, and the attachments
                                                 slack.py files saved, at the end of a run
"""
import contextlib
import datetime
import json
import sys
import time

import hierophant
import state_writer
from hierophant import Problem

USAGE = __doc__.split("\n\n", 1)[1]
CONSULT_HOURS = 2
TOLD = {"threads": lambda e: e["new"][-1]["ts"], "expired": lambda e: e["expires_at"], "stopped": lambda e: e["at"]}


def checked_ts(text):
    if not hierophant.TS_TEXT.fullmatch(text):
        raise Problem(f"{text}: not the ts of a message")
    return text


def reply_text(path):
    with open(path, encoding="utf-8") as f:
        text = f.read().strip()
    if not text:
        raise Problem(f"{path} is empty")
    return text


@contextlib.contextmanager
def recording(home, part, reg_id, named):
    """locked() for what a run records, which also tells the precheck that the run is still working, so that it wakes no
    second one. named is what the run was told of reg_id in that part of its pending.json (TOLD). When pending.json says
    something else there, it is of another run, and says nothing new about whether that one still works."""
    with state_writer.locked(home) as writer:
        pending = hierophant.read_json(hierophant.state_path(home, "pending.json")) or {}
        entry = hierophant.find(pending.get(part) or [], reg_id)
        if entry and TOLD[part](entry) == named:
            writer.touch_pending()
        yield writer


def mark_handled(home, reg_id, up_to, posted_ts=None, text="", posted_at=""):
    """Everything up to up_to is handled, as hierophant.settled_fields says. After a reply, its claim (claim_post) ends
    and its ts never wakes the agent. With a reply but no ts from the adapter ("" as posted_ts), everything up to
    posted_at is handled, and the reply's text is kept so that the precheck can tell the reply apart when it reads it
    (unmatched_reply)."""
    with recording(home, "threads", reg_id, up_to) as writer:
        p = hierophant.load_progress(home).get(reg_id, {})
        fields = hierophant.settled_fields(p, up_to)
        if posted_ts:
            fields["posted"] = hierophant.with_posted(p, posted_ts)
        elif posted_ts == "":
            fields["handled_ts"] = f"{max(float(fields['handled_ts']), float(posted_at)):.6f}"
            fields["unmatched_reply"] = hierophant.unmatched_reply(text, posted_at)
        if posted_ts is not None and (p.get("posting") or {}).get("up_to") == up_to:
            fields["posting"] = None
        return hierophant.update_progress(writer, home, reg_id, **fields)


def claim_post(home, reg_id, first, up_to, text):
    """Takes the right to post the one reply to the messages from first to up_to, or raises Problem when one of them has
    its answer, or while another claim on the thread is open. first is None for a follow-up, which answers them again.
    Saved before the post, so that a run that dies with it leaves the text and the time by which the precheck finds out
    whether the reply is in the thread (precheck.settle_claim). Returns the claim, for release_claim."""
    with state_writer.locked(home) as writer:
        registration(home, reg_id)
        p = hierophant.load_progress(home).get(reg_id, {})
        if p.get("posting"):
            raise Problem(f"{reg_id}: another post to this thread is not settled yet; nothing was posted")
        answered = p.get("answered_ts") or "0"
        if first and float(first) <= float(answered):
            raise Problem(f"{reg_id}: the messages up to {answered} were answered meanwhile, or need no answer; nothing "
                          "was posted")
        claim = {"up_to": up_to, "at": f"{time.time():.6f}", "text": text}
        hierophant.update_progress(writer, home, reg_id, posting=claim)
        return claim


def release_claim(home, reg_id, claim):
    """Ends a claim whose reply is surely not in the thread."""
    with state_writer.locked(home) as writer:
        if hierophant.load_progress(home).get(reg_id, {}).get("posting") == claim:
            hierophant.update_progress(writer, home, reg_id, posting=None)


def wait_for_consult(home, reg_id, up_to, hours):
    """Only the run that the newest message woke may keep the precheck from waking another, because only its answer ends
    the wait (mark_handled), and only while that message is still to be answered."""
    until = hierophant.now() + datetime.timedelta(hours=hours)
    with recording(home, "threads", reg_id, up_to) as writer:
        p = hierophant.load_progress(home).get(reg_id, {})
        woke = p.get("woke_ts") or "0"
        if float(up_to) < float(woke):
            raise Problem(f"{reg_id}: a newer message, {woke}, woke another run meanwhile; no wait was recorded")
        if float(up_to) <= hierophant.settled_until(registration(home, reg_id), p):
            raise Problem(f"{reg_id}: {up_to} was answered meanwhile, or is from before the thread was registered "
                          "again; no wait was recorded")
        return hierophant.update_progress(writer, home, reg_id, consult_until=hierophant.iso(until))


def ack_expired(home, reg_id, expires_at):
    with recording(home, "expired", reg_id, expires_at) as writer:
        reg = registration(home, reg_id)
        if reg["expires_at"] != expires_at:
            raise Problem(f"{reg_id}: registered again, until {reg['expires_at']}; nothing was acknowledged")
        return hierophant.update_progress(writer, home, reg_id, expiry_reported=expires_at)


def ack_stopped(home, reg_id, at):
    with recording(home, "stopped", reg_id, at) as writer:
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


def unanswered(home, pending, progress):
    """{id: the messages that woke a run and were never settled}, for the registrations whose end pending.json tells of.
    No later run answers them, because a post to an ended registration is refused."""
    ended = (pending.get("expired") or []) + [e["registration"] for e in pending.get("stopped") or []]
    cfg, found = hierophant.load_config(home) if ended else None, {}
    for reg in ended:
        p = progress.get(reg["id"], {})
        new = hierophant.new_messages(cfg, reg, hierophant.known_owner(home, cfg, reg),
                                      hierophant.mirrored(home, reg["id"]), p)
        found[reg["id"]] = [m for m in new if float(m["ts"]) <= float(p.get("woke_ts") or 0)]
    return {reg_id: messages for reg_id, messages in found.items() if messages}


def registration(home, reg_id):
    reg = hierophant.find(hierophant.load_threads(home), reg_id)
    if reg is None:
        raise Problem(f"{reg_id}: no such registration")
    return reg


def main(argv):
    home, rest = hierophant.home_arg(argv)
    try:
        if rest == ["show"]:
            pending = hierophant.read_json(hierophant.state_path(home, "pending.json"))
            progress = hierophant.load_progress(home)
            print(json.dumps({"pending": pending, "progress": progress, "threads": hierophant.load_threads(home),
                              "unanswered": unanswered(home, pending or {}, progress)}, ensure_ascii=False, indent=1))
            return 0
        if len(rest) in (3, 4) and rest[0] == "handled":
            registration(home, rest[1])
            print(json.dumps(mark_handled(home, rest[1], *map(checked_ts, rest[2:]))))
            return 0
        if len(rest) == 7 and rest[0] == "handled" and rest[3] == "--text-file" and rest[5] == "--posted-at":
            registration(home, rest[1])
            print(json.dumps(mark_handled(home, rest[1], checked_ts(rest[2]), "", reply_text(rest[4]),
                                          checked_ts(rest[6]))))
            return 0
        if len(rest) in (3, 4) and rest[0] == "consult":
            registration(home, rest[1])
            hours = float(rest[3]) if len(rest) == 4 else CONSULT_HOURS
            print(json.dumps(wait_for_consult(home, rest[1], checked_ts(rest[2]), hours)))
            return 0
        if len(rest) == 3 and rest[0] in ("ack-expired", "ack-stopped"):
            ack = ack_expired if rest[0] == "ack-expired" else ack_stopped
            print(json.dumps(ack(home, rest[1], rest[2])))
            return 0
        if len(rest) == 2 and rest[0] == "done":
            done(home, rest[1])
            return 0
    except (Problem, ValueError, OSError, state_writer.LockBusy) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    return hierophant.usage_exit(USAGE)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
