#!/usr/bin/env python3
"""Decides whether the hierophant-green agent wakes. No model.

    precheck.py [--home DIR]

Runs every minute (the Automation's schedule). It reads into each registered thread's mirror only what is
newer, and only when the thread is due:

- A thread with a new message (from anyone) seen in the last poll.quiet_after is read on every run.
- A quieter thread is read once every poll.quiet_every; on other runs it is not read, and Codex never starts.
- A thread waiting on a consult answer, or backing off after Slack's rate limit, is not read.
- After its deadline a thread is read until one read shows all that came before it.
- A thread with a post nobody knows the end of (progress `posting`) is read on every run, and wakes nobody until a read
  shows the reply, which settles the messages it answers, or SETTLE_SECONDS passed without it, which drops the claim.

A rate limit ends this run's reads; the next run goes on, least recently read thread first. A thread whose
first read of a run was refused twice in a row backs off (poll.quiet_every, doubling, at most 30 minutes).

Any other failed read is recorded in progress `error`. A failure that retrying cannot fix (such as
channel_not_found, not_in_channel, or a revoked token), or the MAX_FAILURES-th failed run in a row, stops the
registration: progress `stopped` holds when and why, it is neither read nor posted to again, and it wakes the
agent once to tell the owner, until /emerald-splash registers the thread again.

A thread wakes the agent when its mirror is complete and holds a new message: one posted after the thread was
registered and after the last message the agent handled, from anyone, the owner too, but not a reply the agent
posted (its ts is in progress `posted`), one from config ignore_users, or, unless reply_to_owner holds for the
registration, one from the owner. The owner is the user its Slack link's adapter names with own_user, asked the
first time a thread is read through that link and kept in owners.json; a link that cannot name it fails the read
as above. After the deadline only a message from before it wakes the agent, for hierophant.LAST_ANSWER at most.

An expired registration with no such message left, and a stopped one, wake the agent until it has reported the end,
and so does a follow-up (slack.py post --follow-up) that is not in the thread SETTLE_SECONDS after its post began, until
the agent has told the owner (progress `lost_follow_ups`). Writes
state/hierophant-green/pending.json and exits 0 when there is anything; exits 1 when there is nothing, when
another precheck holds the lock, when a run is still working on pending.json, or on a problem (printed on stderr).
"""
import datetime
import os
import sys
import time

import hierophant
import slack
import state_writer
from hierophant import AdapterError, Problem

BUSY_SECONDS = 20 * 60  # a pending.json this young is being answered; an older one is from a run that died
JITTER = datetime.timedelta(seconds=15)  # a minute schedule fires a little early or late
MAX_BACKOFF = datetime.timedelta(minutes=30)
MAX_PAGES = 20  # per thread per run; the rest waits for the next run
SETTLE_SECONDS = 10 * 60  # a post begun this long ago is in the thread or never will be, also when its run died
OWN_REPLY_SKEW = 5 * 60  # seconds Slack's clock may be ahead of this one when matching a reply whose ts is not known


def own_reply(p, owner, messages, text, after):
    """The ts of the first message after that time which is the reply with this text: from the owner, as whom replies are
    posted, and not known as another reply. None when there is none."""
    return next((m["ts"] for m in messages if m["user"] == owner and float(m["ts"]) > after
                 and m["ts"] not in (p.get("posted") or ()) and hierophant.same_text(m["text"], text)), None)


def in_thread(p, owner, messages, claim):
    """The ts of the reply of a claim (state.claim_post) as own_reply finds it, or None."""
    return own_reply(p, owner, messages, claim["text"], max(float(claim["up_to"]), float(claim["at"]) - OWN_REPLY_SKEW))


def can_arrive(p, at):
    """Whether a reply begun at the time at may still turn up in the thread after the last read."""
    return hierophant.parse_iso(p["read_at"]).timestamp() < at + SETTLE_SECONDS


def settle_claim(p, owner, messages):
    """Ends the claim of a post (state.claim_post) once the thread's messages tell whether the reply is there. Returns
    the progress; its `posting` stays while they do not tell yet. Not finding the reply after SETTLE_SECONDS wakes the
    agent for the messages again: a question nobody answers goes unseen, and a second reply does not. A follow-up's
    message was answered already and wakes nobody, so the follow-up goes to `lost_follow_ups` instead."""
    claim = p.get("posting")
    if not claim:
        return p
    up_to, at = float(claim["up_to"]), float(claim["at"])
    ts = in_thread(p, owner, messages, claim)
    if ts:
        return hierophant.with_fields(p, dict(hierophant.settled_fields(p, up_to), posting=None,
                                              posted=hierophant.with_posted(p, ts)))
    if can_arrive(p, at):
        return p
    ended = {"posting": None, "consult_until": None} if up_to >= float(p.get("woke_ts") or 0) else {"posting": None}
    return hierophant.with_fields(p, dict(ended, lost_follow_ups=hierophant.with_lost(p, claim)))


def settle_lost(p, owner, messages):
    """Forgets each lost follow-up that the thread shows after all. Returns the progress. Call it before settle_unmatched,
    which moves the reply of the same follow-up into `posted`, where in_thread does not look."""
    lost = [f for f in p.get("lost_follow_ups") or () if not in_thread(p, owner, messages, f)]
    return hierophant.with_fields(p, {"lost_follow_ups": lost or None})


def settle_unmatched(p, owner, messages):
    """Moves a reply whose ts is not known into `posted` once a read shows it, or forgets it after SETTLE_SECONDS.
    Returns the progress. Call it after settle_claim: of two replies in the same words, the claim's own comes first,
    because not finding that one posts it again."""
    reply = p.get("unmatched_reply")
    if not reply:
        return p
    at = hierophant.parse_iso(reply["at"]).timestamp()
    ts = own_reply(p, owner, messages, reply["text"], at - OWN_REPLY_SKEW)
    if ts:
        return hierophant.with_fields(p, {"unmatched_reply": None, "posted": hierophant.with_posted(p, ts)})
    return p if can_arrive(p, at) else hierophant.with_fields(p, {"unmatched_reply": None})


def after(p, key, at):
    return bool(p.get(key)) and hierophant.parse_iso(p[key]) > at


def read_to_deadline(reg, p):
    """Whether the mirror holds all that was posted before the deadline: a read that began after it reached the end."""
    return bool(p.get("complete") and p.get("read_at")) and \
        hierophant.parse_iso(p["read_at"]) >= hierophant.parse_iso(reg["expires_at"])


def due(cfg, reg, p, at):
    """Whether a thread is read on this run."""
    if after(p, "backoff_until", at):
        return False
    if p.get("posting") or p.get("lost_follow_ups"):
        return True
    if after(p, "consult_until", at):
        return False
    if not hierophant.is_active(reg, at):
        return not read_to_deadline(reg, p)
    if not p.get("complete") or not p.get("changed_at") or not p.get("read_at"):
        return True
    if at - hierophant.parse_iso(p["changed_at"]) < cfg.quiet_after:
        return True
    return at - hierophant.parse_iso(p["read_at"]) >= cfg.quiet_every - JITTER


def learn_owner(home, cfg, reg):
    """The owner's Slack user id through this registration's Slack link: from owners.json, or else from the
    adapter's own_user, kept in owners.json. AdapterError when the adapter cannot tell it."""
    owner = hierophant.known_owner(home, cfg, reg)
    if owner:
        return owner
    try:
        out = hierophant.run_adapter(home, cfg, reg, "own_user", {})
    except AdapterError as e:
        raise AdapterError(e.kind, f"cannot learn the owner's Slack user id: {e.message}") from None
    owner = out.get("user")
    if not isinstance(owner, str) or not hierophant.USER_ID.fullmatch(owner):
        raise AdapterError(hierophant.PERMANENT, f"cannot learn the owner's Slack user id: own_user answered {owner!r}")
    with state_writer.locked(home) as writer:
        writer.write_owners(dict(hierophant.load_owners(home), **{hierophant.owner_key(cfg, reg): owner}))
    return owner


def read_due(home, cfg, threads, progress, at):
    """Reads the due threads, least recently read first, until Slack's rate limit stops the run. Returns {id:
    (registration, the progress fields its read sets)} for save()."""
    regs = [r for r in threads if hierophant.answers(r, progress.get(r["id"], {}), at)
            and due(cfg, r, progress.get(r["id"], {}), at)]
    regs.sort(key=lambda r: progress.get(r["id"], {}).get("read_at", ""))
    reads = {}
    for reg in regs:
        p = progress.get(reg["id"], {})
        try:
            learn_owner(home, cfg, reg)
            pages, added, done, error = slack.refresh(home, cfg, reg, MAX_PAGES)
        except AdapterError as e:
            pages, added, done, error = 0, 0, False, e
        fields = slack.read_fields(at, pages, added, done)
        p = hierophant.with_fields(p, fields)
        if error and hierophant.classify(error) == hierophant.RATE_LIMITED:
            if not reads and not pages:  # this thread's own read was refused, not one after another's
                fields["rate_limited"] = p.get("rate_limited", 0) + 1
                if fields["rate_limited"] >= 2:
                    wait = min(cfg.quiet_every * 2 ** (fields["rate_limited"] - 2), MAX_BACKOFF)
                    fields["backoff_until"] = hierophant.iso(at + wait)
            fields["error"] = f"{hierophant.iso(at)} {error}"
            reads[reg["id"]] = reg, fields
            print(f"{reg['url']}: rate limited; the next run goes on", file=sys.stderr)
            return reads
        if error:
            fields["error"] = f"{hierophant.iso(at)} {error}"
            fields["failures"] = p.get("failures", 0) + 1
            if hierophant.classify(error) == hierophant.PERMANENT or fields["failures"] >= hierophant.MAX_FAILURES:
                fields["stopped"] = {"at": hierophant.iso(at), "reason": str(error)}
                print(f"{reg['url']}: stopped: {error}", file=sys.stderr)
            else:
                print(f"{reg['url']}: read failed: {error}", file=sys.stderr)
        reads[reg["id"]] = reg, fields
    return reads


def busy(home):
    """Whether a run is answering pending.json."""
    try:
        return time.time() - os.path.getmtime(hierophant.state_path(home, "pending.json")) < BUSY_SECONDS
    except FileNotFoundError:
        return False


def run(home):
    if busy(home):
        print("busy: a run is answering pending.json")
        return 1
    cfg = hierophant.load_config(home)
    at = hierophant.now()
    reads = read_due(home, cfg, hierophant.load_threads(home), hierophant.load_progress(home), at)
    with state_writer.locked(home) as writer:
        return save(writer, home, cfg, reads, at)


def save(writer, home, cfg, reads, at):
    """Adds what read_due read to the state as it is now, because the owner and the agent went on meanwhile, and wakes
    the agent when that leaves it something to do. Returns the exit code."""
    threads = hierophant.load_threads(home)
    progress = {k: v for k, v in hierophant.load_progress(home).items() if hierophant.find(threads, k)}
    for reg_id, (read, fields) in reads.items():
        reg = hierophant.find(threads, reg_id)
        if reg is None:
            continue
        if reg != read:  # registered again meanwhile, maybe with another Slack link: its failures count from now
            fields = dict(fields, error=None, failures=None, stopped=None)
        progress[reg_id] = hierophant.with_fields(progress.get(reg_id, {}), fields)
    if busy(home):  # a run that was taken for dead went on, and still answers the messages of its own pending.json
        writer.write_progress(progress)
        print("busy: the run answering pending.json went on while this one read")
        return 1
    stopped = [{"id": r["id"], "registration": r, **progress[r["id"]]["stopped"]} for r in threads
               if progress.get(r["id"], {}).get("stopped") and not hierophant.end_told(r, progress[r["id"]])]
    woke, expired, lost = [], [], []
    for reg in threads:
        p = progress.get(reg["id"], {})
        owner = hierophant.known_owner(home, cfg, reg)
        if not hierophant.answers(reg, p, at):
            if not p.get("stopped") and not hierophant.end_told(reg, p):
                expired.append(reg)
            # it is not read any more, so only the time tells that nothing arrives
            lost += [{"id": reg["id"], "registration": reg, **f} for f in p.get("lost_follow_ups") or ()
                     if float(f["at"]) + SETTLE_SECONDS <= at.timestamp()]
            continue
        over = not hierophant.is_active(reg, at)
        if not p.get("complete") or not owner or (over and not read_to_deadline(reg, p)):
            continue
        messages = hierophant.mirrored(home, reg["id"])
        p = settle_lost(settle_claim(p, owner, messages), owner, messages)
        p = progress[reg["id"]] = settle_unmatched(p, owner, messages)
        lost += [{"id": reg["id"], "registration": reg, **f} for f in p.get("lost_follow_ups") or ()
                 if not can_arrive(p, float(f["at"]))]
        new = [m for m in hierophant.new_messages(cfg, reg, owner, messages, p)
               if not over or hierophant.by_deadline(reg, m["ts"])]
        if not new:
            expired += [reg] if over else []
        elif not p.get("posting") and not after(p, "consult_until", at):
            woke.append({"id": reg["id"], "registration": reg, "new": new,
                         "reply_to_owner": hierophant.reply_to_owner(cfg, reg)})
            p["woke_ts"] = new[-1]["ts"]
    writer.write_progress(progress)
    writer.keep_mirrors([r["id"] for r in threads])
    if not woke and not expired and not stopped and not lost:
        print("nothing new")
        return 1
    writer.write_pending({"created_at": hierophant.iso(at), "threads": woke, "expired": expired, "stopped": stopped,
                          "lost_follow_ups": lost})
    print(f"pending: {len(woke)} thread(s) to answer, {len(expired)} expiry(ies), {len(stopped)} stop(s) and "
          f"{len(lost)} lost follow-up(s) to report")
    return 0


def main(argv):
    home, rest = hierophant.home_arg(argv)
    if rest:
        return hierophant.usage_exit(__doc__.split("\n\n", 1)[1])
    mine = False
    try:
        with state_writer.reading(home, 0):
            mine = True
            return run(home)
    except state_writer.LockBusy as e:
        print(f"busy: {e}" if mine else "busy: another precheck is reading")
        return 1
    except Problem as e:
        print(f"problem: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
