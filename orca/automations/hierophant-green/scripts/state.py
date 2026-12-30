#!/usr/bin/env python3
"""The run state of hierophant-green, for the agent. It never adds, extends, or stops a registration.

    state.py [--home DIR] show                   pending.json, progress.json, the registrations, and as `unanswered`, per
                                                 registration that pending.json says expired or stopped, the messages
                                                 from before that end that no run answered or marked handled, as far
                                                 as the thread was read: run slack.py read <id> first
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
    state.py [--home DIR] ack-lost <id> <at>     the owner has been told that the follow-up whose post began at <at> is
                                                 not known to be in the thread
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
TOLD = {"threads": lambda e: e["new"][-1]["ts"], "expired": lambda e: e["expires_at"], "stopped": lambda e: e["at"],
        "lost_follow_ups": lambda e: e["at"]}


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
        if any(e["id"] == reg_id and TOLD[part](e) == named for e in pending.get(part) or ()):
            writer.touch_pending()
        yield writer


def mark_handled(home, reg_id, up_to, posted_ts=None, text="", posted_at=""):
    """Everything up to up_to is handled, as hierophant.settled_fields says. After a reply, its claim (claim_post) ends
    and its ts never wakes the agent. With a reply but no ts from the adapter ("" as posted_ts), everything up to
    posted_at is handled, unless that is after the deadline, and the reply's text is kept so that the precheck can tell the reply apart when it reads it
    (unmatched_reply). A lost follow-up with this text to the same message is in the thread now."""
    with recording(home, "threads", reg_id, up_to) as writer:
        p = hierophant.load_progress(home).get(reg_id, {})
        fields = hierophant.settled_fields(p, up_to)
        if posted_ts:
            fields["posted"] = hierophant.with_posted(p, posted_ts)
        elif posted_ts == "":
            reg = hierophant.find(hierophant.load_threads(home), reg_id)
            if reg and hierophant.by_deadline(reg, posted_at):  # a later reply wakes nobody anyway
                fields["handled_ts"] = f"{max(float(fields['handled_ts']), float(posted_at)):.6f}"
            fields["unmatched_reply"] = hierophant.unmatched_reply(text, posted_at)
        if posted_ts is not None and (p.get("posting") or {}).get("up_to") == up_to:
            fields["posting"] = None
        if posted_ts is not None:
            fields["lost_follow_ups"] = [f for f in p.get("lost_follow_ups") or () if f["up_to"] != up_to or
                                         not hierophant.same_text(f["text"], text)] or None
        return hierophant.update_progress(writer, home, reg_id, **fields)


def claim_post(home, reg_id, first, up_to, text):
    """Takes the right to post the one reply to the messages from first to up_to, or raises Problem when
    hierophant.refusal refuses it, when one of them has its answer, or while another claim on the thread is open. first is
    None for a follow-up, which answers them again. Saved before the post, so that a run that dies with it leaves the text
    and the time by which the precheck finds out whether the reply is in the thread (precheck.settle_claim). Returns the
    claim, for release_claim."""
    with state_writer.locked(home) as writer:
        reg, p = registration(home, reg_id), hierophant.load_progress(home).get(reg_id, {})
        claim = {"up_to": up_to, "at": f"{time.time():.6f}", "text": text}
        if first is None:
            claim["follow_up"] = True  # when it is lost, no message wakes a run again (hierophant.with_lost)
        if p.get("posting"):
            raise Problem(f"{reg_id}: another post to this thread is not settled yet; nothing was posted")
        answered = p.get("answered_ts") or "0"
        if first and float(first) <= float(answered):
            raise Problem(f"{reg_id}: the messages up to {answered} were answered meanwhile, or need no answer; nothing "
                          "was posted")
        refusal = hierophant.refusal(reg, dict(p, posting=claim), hierophant.now())
        if refusal:
            raise Problem(refusal)
        hierophant.update_progress(writer, home, reg_id, posting=claim)
        return claim


def release_claim(home, reg_id, claim, error):
    """Ends a claim whose reply is surely not in the thread, for the AdapterError. When that is one that retrying does not
    fix, and the deadline has passed, it stops the registration too, so that the precheck wakes a run to tell the owner
    what has no answer instead of one to try again every minute."""
    with state_writer.locked(home) as writer:
        if (hierophant.load_progress(home).get(reg_id, {}).get("posting") or {}).get("at") != claim["at"]:
            return
        reg, at = hierophant.find(hierophant.load_threads(home), reg_id), hierophant.now()
        ends = reg and not hierophant.is_active(reg, at) and hierophant.classify(error) == hierophant.PERMANENT
        stopped = {"stopped": {"at": hierophant.iso(at), "reason": f"cannot post the answer: {error}"}} if ends else {}
        hierophant.update_progress(writer, home, reg_id, posting=None, **stopped)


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


def told_claim(p):
    """The progress fields once the owner was told that the follow-up of an open claim is not known to be in the thread, so
    that no run tells it again (hierophant.with_lost)."""
    claim = p.get("posting") or {}
    return {"posting": dict(claim, told=True)} if claim.get("follow_up") else {}


def ack_lost(home, reg_id, at):
    """at is that of an entry in `lost_follow_ups`, or of the claim of a follow-up nobody knows the end of yet."""
    with recording(home, "lost_follow_ups", reg_id, at) as writer:
        registration(home, reg_id)
        p = hierophant.load_progress(home).get(reg_id, {})
        claim, lost = p.get("posting") or {}, p.get("lost_follow_ups") or []
        if claim.get("follow_up") and claim["at"] == at:
            return hierophant.update_progress(writer, home, reg_id, **told_claim(p))
        left = [f for f in lost if f["at"] != at]
        if left == lost:
            raise Problem(f"{reg_id}: no lost follow-up of {at} is left to tell; nothing was acknowledged")
        return hierophant.update_progress(writer, home, reg_id, lost_follow_ups=left or None)


def ack_expired(home, reg_id, expires_at):
    with recording(home, "expired", reg_id, expires_at) as writer:
        reg = registration(home, reg_id)
        if reg["expires_at"] != expires_at:
            raise Problem(f"{reg_id}: registered again, until {reg['expires_at']}; nothing was acknowledged")
        told = told_claim(hierophant.load_progress(home).get(reg_id, {}))
        return hierophant.update_progress(writer, home, reg_id, expiry_reported=expires_at, **told)


def ack_stopped(home, reg_id, at):
    with recording(home, "stopped", reg_id, at) as writer:
        registration(home, reg_id)
        p = hierophant.load_progress(home).get(reg_id, {})
        stopped = p.get("stopped")
        if not stopped:
            raise Problem(f"{reg_id}: not stopped; it was registered again")
        if stopped["at"] != at:
            raise Problem(f"{reg_id}: stopped again at {stopped['at']}: {stopped['reason']}; nothing was acknowledged")
        return hierophant.update_progress(writer, home, reg_id, stop_reported=at, **told_claim(p))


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
    """{id: the messages posted before the end and never settled}, for the registrations whose end pending.json tells of.
    No later run answers them, because a post is refused by then. They come from the mirror, so what was posted after its
    last read, such as during a consult wait, is there only once slack.py read ran. A message that woke a run counts also
    when Slack's clock is ahead, and a reply that nobody knows to be in the thread is none of them."""
    ends = [(r, r["expires_at"]) for r in pending.get("expired") or []]
    ends += [(e["registration"], min(e["at"], e["registration"]["expires_at"])) for e in pending.get("stopped") or []]
    cfg, found = hierophant.load_config(home) if ends else None, {}
    for reg, end in ends:
        p, owner = progress.get(reg["id"], {}), hierophant.known_owner(home, cfg, reg)
        last = max(hierophant.parse_iso(end).timestamp(), float(p.get("woke_ts") or 0))
        lost = [r["text"] for r in (p.get("posting"), p.get("unmatched_reply"), *(p.get("lost_follow_ups") or ())) if r]
        new = hierophant.new_messages(cfg, reg, owner, hierophant.mirrored(home, reg["id"]), p)
        found[reg["id"]] = [m for m in new if float(m["ts"]) <= last and not (
            m["user"] == owner and any(hierophant.same_text(m["text"], text) for text in lost))]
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
        acks = {"ack-expired": ack_expired, "ack-stopped": ack_stopped, "ack-lost": ack_lost}
        if len(rest) == 3 and rest[0] in acks:
            print(json.dumps(acks[rest[0]](home, rest[1], rest[2])))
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
