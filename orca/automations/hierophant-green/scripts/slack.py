#!/usr/bin/env python3
"""Reads and answers a registered thread through the configured adapter. The agent's only way to post.

    slack.py [--home DIR] read <id>                     the whole thread: {"messages": [{"ts", "user", "text"}],
                                                        "complete"}, from the thread's mirror after reading
                                                        into it what is newer, PAGE messages at a time
    slack.py [--home DIR] files <id>                    saves the attachments of the messages that woke you (pending
                                                        `new`), as the adapter's list_files names them, under
                                                        state/hierophant-green/files/<id>/:
                                                        {"files": [{"ts", "name", "mime_type", "path"}],
                                                        "skipped": [{"ts", "name", "mime_type", "reason"}]}.
                                                        Images, PDFs, and text up to 10 MB; state.py done deletes them
    slack.py [--home DIR] post <id> --text-file <path> --from <ts> --up-to <ts>
                                                        posts the file's text as the one reply to the messages from
                                                        the first <ts> to the last, those that woke you (pending
                                                        `new`), then marks the thread handled up to the last
    slack.py [--home DIR] post <id> --text-file <path> --follow-up <ts>
                                                        posts the answer that an earlier reply to the message <ts>
                                                        promised for later

read prints "complete": false when Slack's rate limit stopped it; run it again a minute later and it goes on
where it stopped. files fails when listing the attachments fails, such as for the rate limit; run it again too.
post refuses unless hierophant.post_refusal allows the thread, and the adapter checks again right before it sends. It
also refuses when one of the messages was answered meanwhile, and while another post to the thread is not settled.
Exit 0 done; 1 refused or failed (nothing is marked handled), maybe posted, or posted with no record of it, which
stderr tells; 2 usage.
"""
import json
import os
import re
import shlex
import sys
import time

import hierophant
import state
import state_writer
from hierophant import AdapterError, Problem

USAGE = __doc__.split("\n\n", 1)[1]


def keep_alive(home):
    """Tells the precheck that the run answering pending.json is still working, so that it wakes no second run."""
    with state_writer.locked(home) as writer:
        writer.touch_pending()


READ_PAGES = 100
READING_SECONDS = 300  # how long `read` waits for the precheck, which Orca stops after this long
UNSAFE_NAME = re.compile(r"[^\w.\- ]+")
MAX_NAME = 80  # characters of a saved file's name, the end kept for its extension, so that it fits a file system


def read_fields(at, pages, added, done):
    """The progress fields a refresh() sets: when the thread was read, whether its mirror is complete, and
    when a new message was last seen. A successful read also ends a rate-limit backoff and the count of failures."""
    fields = dict(read_at=hierophant.iso(at), complete=done, rate_limited=None, backoff_until=None,
                  failures=None) if pages else {}
    return dict(fields, changed_at=hierophant.iso(at)) if added else fields


def refresh(home, cfg, reg, max_pages):
    """Reads the messages newer than the mirror's newest, a PAGE at a time, into the mirror. Hold
    state_writer.reading() first. Returns (pages read, added, done, error): done is false while more pages remain, and
    error is the AdapterError that stopped it, or None."""
    messages = {m["ts"]: m for m in hierophant.mirrored(home, reg["id"])}
    cursor = max(messages, key=float, default="")
    pages, added, error = 0, 0, None
    while pages < max_pages:
        try:
            out = hierophant.run_adapter(home, cfg, reg, "read_thread", dict(cursor=cursor, limit=hierophant.PAGE))
            page, next_cursor = checked_page(out, cursor)
        except AdapterError as e:
            error = e
            break
        pages += 1
        for m in page:
            if m["ts"] not in messages:
                messages[m["ts"]] = m
                added += 1
        with state_writer.locked(home) as writer:
            writer.write_mirror(reg["id"], {"messages": sorted(messages.values(), key=lambda m: float(m["ts"]))})
        cursor = next_cursor
        if not cursor:
            return pages, added, True, None
    return pages, added, False, error


def checked_page(out, cursor):
    """The messages and next cursor of one read_thread answer, or AdapterError when it is malformed."""
    rows, next_cursor = out.get("messages"), out.get("next_cursor") or ""
    if not isinstance(rows, list):
        raise AdapterError("adapter", "read_thread: no list of messages")
    page = []
    for m in rows:
        if not isinstance(m, dict) or not isinstance(m.get("ts"), str) or not hierophant.TS_TEXT.fullmatch(m["ts"]):
            raise AdapterError("adapter", f"read_thread: a message with no ts: {json.dumps(m)[:200]}")
        page.append({"ts": m["ts"], "user": str(m.get("user") or ""), "text": str(m.get("text") or "")})
    if next_cursor and (not hierophant.TS_TEXT.fullmatch(str(next_cursor)) or float(next_cursor) <= float(cursor or 0)):
        raise AdapterError("adapter", f"read_thread: next_cursor {next_cursor!r} does not move past {cursor!r}")
    return page, next_cursor


def woke_messages(home, reg_id):
    pending = hierophant.read_json(hierophant.state_path(home, "pending.json")) or {}
    for entry in pending.get("threads") or []:
        if entry.get("id") == reg_id:
            return entry.get("new") or []
    raise Problem(f"{reg_id}: pending.json holds no messages that woke you for it")


def save_files(home, reg, messages):
    """Saves each attachment of these messages that the agent can read, as the adapter's list_files names them,
    through its read_file. It deletes nothing first: another run may be reading what it saved for the same thread."""
    folder = hierophant.files_dir(home, reg["id"])
    cfg = hierophant.load_config(home)
    saved, skipped = [], []
    listed = hierophant.attachments(home, cfg, reg, messages) if messages else {}
    for ts in sorted(listed, key=float):
        for f in listed[ts]:
            row = {"ts": ts, "name": f["name"], "mime_type": f["mime_type"]}
            reason = hierophant.file_skip(f)
            if not reason:
                keep_alive(home)  # each file starts Codex and downloads, so a long list must not look dead
                name = UNSAFE_NAME.sub("_", f["name"]).lstrip(".")[-MAX_NAME:] or "file"
                path = os.path.join(folder, f["id"], name)
                try:
                    hierophant.run_adapter(home, cfg, reg, "read_file", {"file_id": f["id"], "path": path,
                                                                         "max_bytes": hierophant.MAX_FILE_BYTES})
                except AdapterError as e:
                    reason = str(e)
            if reason:
                skipped.append(dict(row, reason=reason))
            else:
                saved.append(dict(row, path=path))
    return {"files": saved, "skipped": skipped}


def post(home, reg_id, path, first, up_to):
    """Posts the reply in the file at path, once: state.claim_post tells what first and up_to are. Returns the exit
    code."""
    reg = state.registration(home, reg_id)
    refusal = hierophant.post_refusal(home, reg["channel"], reg["thread_ts"])
    if refusal:
        raise Problem(refusal)
    text, cfg = state.reply_text(path), hierophant.load_config(home)
    claim = state.claim_post(home, reg["id"], first, up_to, text)
    try:
        out = hierophant.run_adapter(home, cfg, reg, "post_reply", {"text": text})
    except AdapterError as e:
        if hierophant.surely_not_posted(e):
            state.release_claim(home, reg["id"], claim)
            raise
        then = ("the precheck reads the thread to find out, and wakes a run when it is not there" if first else
                "no run posts a follow-up again, so say it on the thread's Orca item, and then run state.py ack-lost "
                f"{reg['id']} {claim['at']}")
        print(f"nobody knows whether the reply is in the thread: {e}. Do not post it again; {then}", file=sys.stderr)
        return 1
    posted_ts, posted_at = str(out.get("ts") or ""), f"{time.time():.6f}"
    try:
        state.mark_handled(home, reg["id"], up_to, posted_ts, text, posted_at)
    except Exception as e:  # whatever failed, "refused" would make the next run post a second reply
        reply = posted_ts or f"--text-file {shlex.quote(path)} --posted-at {posted_at}"
        print(f"the reply is in the thread, but progress.json has no record of it: {e}. Do not post it again; run "
              f"state.py handled {reg['id']} {up_to} {reply}", file=sys.stderr)
        return 1
    print(json.dumps(out, ensure_ascii=False))
    return 0


def main(argv):
    home, rest = hierophant.home_arg(argv)
    try:
        if rest[:1] in (["read"], ["files"], ["post"]):
            keep_alive(home)
        if len(rest) == 2 and rest[0] == "read":
            reg = state.registration(home, rest[1])
            with state_writer.reading(home, READING_SECONDS):
                pages, added, done, error = refresh(home, hierophant.load_config(home), reg, READ_PAGES)
                fields = read_fields(hierophant.now(), pages, added, done)
                with state_writer.locked(home) as writer:
                    hierophant.update_progress(writer, home, reg["id"], **fields)
            print(json.dumps({"messages": hierophant.mirrored(home, reg["id"]), "complete": done}, ensure_ascii=False,
                             indent=1))
            if error:
                print(f"stopped reading: {error}" + ("; run it again in a minute" if error.kind ==
                                                     hierophant.RATE_LIMITED else ""), file=sys.stderr)
            return 0
        if len(rest) == 2 and rest[0] == "files":
            reg = state.registration(home, rest[1])
            out = save_files(home, reg, woke_messages(home, reg["id"]))
            print(json.dumps(out, ensure_ascii=False, indent=1))
            return 0
        if len(rest) == 8 and rest[0] == "post" and rest[2::2] == ["--text-file", "--from", "--up-to"]:
            first, up_to = map(state.checked_ts, rest[5::2])
            if float(first) > float(up_to):
                raise Problem(f"--from {first} is after --up-to {up_to}")
            return post(home, rest[1], rest[3], first, up_to)
        if len(rest) == 6 and rest[0] == "post" and rest[2::2] == ["--text-file", "--follow-up"]:
            return post(home, rest[1], rest[3], None, state.checked_ts(rest[5]))
    except (Problem, AdapterError, OSError, state_writer.LockBusy) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    return hierophant.usage_exit(USAGE)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
