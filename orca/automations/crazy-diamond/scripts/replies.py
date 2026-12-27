#!/usr/bin/env python3
"""Writes crazy-diamond's replies to review comments. Nobody else posts, drafts, or deletes one.

    replies.py [--home DIR] write --repo <OWNER/REPO> --pr <N> --input-file <json>
                                                  (a worker) records what it found for each comment, and writes each reply
                                                  as the replies setting and the owner's answers allow. A
                                                  wont_fix_allowed finding is posted without the owner only when
                                                  reply_permission.py refuses nothing, and no flag skips that
    replies.py [--home DIR] thread --repo <OWNER/REPO> --pr <N> --comment <id> [--thread <thread id>]
                                                  prints the comment's author, everything written there in order, and
                                                  `read`, which changes when that author writes, edits, or deletes
                                                  something there
    replies.py [--home DIR] ask --repo <OWNER/REPO> --pr <N> --comment-file <path> [--append] [--max <n>]
                                                  writes the open questions about replies to the path, records that
                                                  the owner was asked them, and prints the arguments of their orca bot
                                                  item set; --append adds them to a comment that is there; exit 1 when
                                                  none is open or fits
    replies.py [--home DIR] answer --repo <OWNER/REPO> --pr <N> --item <n> --spec-file <path>
                                   [--read <id>=<fix|decline|keep_draft>]... [--restart]
                                                  reads the owner's answers from the item, records them, writes the
                                                  replies that are decided, and writes the spec of the worker for the
                                                  changes they want. --read says what words that match no option mean;
                                                  it never allows a post. --restart also puts the changes of earlier
                                                  answers in the spec, for when their worker is gone
    replies.py [--home DIR] note --repo <OWNER/REPO> --pr <N> --item <n> --comment-file <path>
                                                  writes to the path what the item does not say yet about the replies
                                                  that were posted by a permission, and prints the arguments of its orca
                                                  bot item comment; exit 1 when there is nothing left to note
    replies.py [--home DIR] settle --repo <OWNER/REPO> --pr <N> [--owner-approved]
                                                  tries again what is decided and not on GitHub yet; safe to run again.
                                                  --owner-approved also posts on a merged or closed PR
    replies.py [--home DIR] list [--repo <OWNER/REPO>] [--pr <N>]
                                                  prints every reply and where it is; asks GitHub nothing

A reply to a thread cannot be posted while its author has a pending review. So when the pending review holds nothing
but this script's own unedited drafts, and all of them are decided, it deletes them, and then posts. It leaves
everything where it is when the owner wrote anything there. The text is in replies.json before a draft is deleted, and each
reply ends with a mark, so a run after a crash neither loses nor repeats one.

Exit codes: 0 done; 1 a reply could not be written as it should be, or nothing to ask; 2 usage or refused input;
10 config; 11 gh auth; 12 GitHub.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import sys

import cli_args
import crazy_diamond
import github
import orca_item
import reply_github
import reply_input
import reply_ledger
import reply_permission
import reply_questions
import reply_settler
import state_files
from crazy_diamond import ALLOWED, WONT_FIX
from github import GhError
from record_fields import TriageError
from reply_ledger import (
    ANSWERED, ANSWER_POST, DECLINE, DRAFT, DROPPED, FIX, KEEP, POST, body, goal, is_final, same_text, step,
)

USAGE = __doc__.split("\n\n", 1)[1]
SKILL = os.path.join(crazy_diamond.SCRIPTS_DIR, "..", "skills", "crazy-diamond", "SKILL.md")
STOP_CODES = {"config": 10, "auth": 11, "api": 12}


@contextlib.contextmanager
def writing(state):
    """Holds <state>/replies.lock and yields the ledger. A worker waits here while another one writes to GitHub, and the
    precheck does not, because it only reads the file."""
    os.makedirs(state.dir, exist_ok=True)
    with open(os.path.join(state.dir, "replies.lock"), "a", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield reply_ledger.load(state)


def policies_now(cfg, state, key, facts=()):
    """{comment id: policy} by today's config for the PR's replies that are not on GitHub for good, and for the comments
    in facts. Asks GitHub only when an override names a team."""
    records = (reply_ledger.load(state)["prs"].get(key) or {"comments": {}})["comments"].values()
    known = {r["comment"]["id"]: r["comment"] for r in records if not is_final(r)}
    return github.reply_policies(cfg.replies, [*{**known, **{f["id"]: f for f in facts}}.values()])


def renew_policies(pr, policies):
    for cid in policies.keys() & pr["comments"].keys():
        pr["comments"][cid]["policy"] = policies[cid]


# ---------------------------------------------------------------- what a worker found

def read_facts(state, repo, number, threads):
    """read_comments() of {comment id: its thread id, or None for the one an earlier write named}, and the threads"""
    known = (reply_ledger.load(state)["prs"].get(f"{repo}#{number}") or {}).get("comments", {})
    threads = {cid: thread or (known.get(cid) or {"comment": {}})["comment"].get("thread") for cid, thread in threads.items()}
    return reply_github.read_comments(repo, number, threads), threads


def read_thread(state, repo, number, comment, thread):
    facts, threads = read_facts(state, repo, number, {comment: thread})
    place = reply_github.read_places(threads)[comment]
    return {"comment": comment, "url": facts[comment]["url"], "author": facts[comment]["author"],
            "read": reply_permission.read_mark(place),
            "said": [{"author": s.author, "url": s.url, "body": s.body, "by_commenter": s in place.own} for s in place.said]}


def write(cfg, state, repo, number, raw):
    entries = reply_input.parse_input(raw)
    facts, _ = read_facts(state, repo, number, {e["comment"]: e["thread"] for e in entries})
    policies = policies_now(cfg, state, f"{repo}#{number}", facts.values())
    with writing(state) as ledger:
        pr = ledger["prs"].setdefault(f"{repo}#{number}", {"url": "", "next": 1, "comments": {}})
        renew_policies(pr, policies)
        for entry in entries:
            cid = entry["comment"]
            fact, old = facts[cid], pr["comments"].get(cid)
            thread = entry["thread"] or (old["comment"]["thread"] if old else None)
            edited = bool(old) and fact["updated_at"] > old["comment"]["updated_at"]
            findings = reply_input.merged(number, pr, old, entry, edited)
            record = {"comment": {k: fact[k] for k in ("id", "type", "url", "updated_at", "root", "author", "class")}
                      | {"thread": thread},
                      "policy": policies[cid], "changed_at": state_files.now_iso(), "findings": findings,
                      "written": old["written"] if old else None, "why": old["why"] if old and is_final(old) else None}
            if (record["written"] or {}).get("as") == DROPPED and not same_text(body(record), body(old)):
                record["written"] = None
            if goal(record) in (POST, DRAFT) and not any(f["text"] for f in findings):
                raise TriageError(f"{cid}: its reply is a {goal(record)}, so a finding needs text")
            if old and "sending" in old:
                record["sending"] = old["sending"]
            if reply_ledger.is_posted(record) and not same_text(body(record), body(old)):
                record["why"] = "this reply was posted before, so the new text is not on GitHub"
            pr["comments"][cid] = record
        settler = reply_settler.Settler(state, ledger, repo, number)
        settler.save()
        settler.run()
        return [reply_ledger.summary(pr["comments"][e["comment"]]) for e in entries]


# ---------------------------------------------------------------- what the owner answered

def answer(cfg, state, repo, number, item, readings, bot_home, restart):
    """(what was decided, the answers nobody can act on yet, the replies, the spec of the worker or None)"""
    events = orca_item.events(item)
    key = f"{repo}#{number}"
    policies = policies_now(cfg, state, key)
    with writing(state) as ledger:
        pr = ledger["prs"].get(key) or {"comments": {}}
        renew_policies(pr, policies)
        by_id = {f["id"]: (r, f) for r in pr["comments"].values() for f in r["findings"]}
        by_owner = ("needs_owner", WONT_FIX, ALLOWED)
        unknown = [fid for fid in readings if fid not in by_id or by_id[fid][1]["kind"] not in by_owner]
        if unknown:
            raise TriageError(f"{key} has no finding {', '.join(unknown)} that the owner decides")
        decided, unclear, held = [], [], set()
        still_open = {f["id"] for r in pr["comments"].values() for f in r["findings"] if not f.get("owner")}
        still_open |= {f["id"] for r in pr["comments"].values() for f in reply_ledger.open_questions(r)}
        for fid, (record, finding) in by_id.items():
            found = None
            if finding["kind"] in by_owner and not reply_ledger.is_posted(record):
                found = reply_questions.read_answers(number, record, finding, events)
                if not found and reply_ledger.decision(finding) == ANSWER_POST:
                    found = reply_questions.words_since_approval(number, finding, events)
            if fid in readings:
                found = found or reply_questions.last_words(finding, events)
                if found is None:
                    raise TriageError(f"item {item} has no new comment of the owner that --read {fid} could be about")
                if found["decision"]:
                    raise TriageError(f"the owner answered {fid} with the option {found['label']!r}; leave out --read {fid}")
                found["decision"] = readings[fid]
            if found is None:
                continue
            if found["decision"] is None:
                if goal(record) == POST and not is_final(record):
                    record["why"] = "the owner wrote on the item after they approved this reply, so it was not posted yet"
                    held.add(record["comment"]["id"])
                elif fid not in still_open:
                    continue
                unclear.append({"finding": fid, "words": found["words"], "event": found["event"]})
                continue
            old_text = body(record)
            if found["decision"] != FIX:
                finding.update(kind=ALLOWED if finding["kind"] == ALLOWED else WONT_FIX, text=reply_questions.line_of(finding))
                for key_ in ("question", "changes", "declined"):
                    finding.pop(key_, None)
            finding.update(owner={**found, "item": item}, heard=found["event"])
            record["changed_at"] = state_files.now_iso()
            if (record["written"] or {}).get("as") == DROPPED and (
                    found["decision"] == ANSWER_POST or not same_text(old_text, body(record))):
                record["written"] = None
            decided.append({"finding": fid, **{k: found[k] for k in ("decision", "label", "words", "event")}})
        if not pr["comments"]:
            return decided, unclear, [], None
        touched = {d["finding"] for d in decided}
        settler = reply_settler.Settler(state, ledger, repo, number, held=held)
        settler.save()
        settler.run()
        shown = [r for r in pr["comments"].values()
                 if r["comment"]["id"] in held or any(f["id"] in touched for f in r["findings"])]
        # The worker of an earlier answer may still be at its changes.
        to_fix = [r for r in (pr["comments"].values() if restart else shown) if step(r) == ANSWERED]
        return (decided, unclear, [reply_ledger.summary(r) for r in shown],
                worker_spec(bot_home, repo, number, pr["url"], to_fix) if to_fix else None)


def skill_part(text, heading, until):
    """The part of SKILL.md under this heading."""
    start = text.index(f"\n{heading}\n") + 1
    return text[start:text.index(f"\n{until}", start + len(heading)) + 1].strip()


def worker_spec(bot_home, repo, number, url, records):
    """The whole spec of the worker for the changes the owner chose. It is made here, and not written by an agent, so that
    the rule for the replies always reaches the worker."""
    with open(SKILL, encoding="utf-8") as f:
        skill = f.read()
    state_py = "python3 <bot home>/scripts/crazy-diamond/state.py --home <bot home>"
    work, template = [], []
    for record in records:
        work.append(f"## Comment {record['comment']['url']}\n")
        for f in record["findings"]:
            owner = f.get("owner")
            work.append(f"- {f['id']} ({f['kind']}): {f['text']}")
            if f["kind"] == "needs_owner":
                work.append(f"  - The owner was asked: {f['question']}")
            if owner:
                work.append(f"  - The owner's answer ({owner['decision']}, event {owner['event']} on item {owner['item']}): "
                            f"{owner['words']}")
        template.append({"comment": record["comment"]["id"], "findings": [
            {"id": f["id"], "kind": "fixed", "text": "<what you changed, with the commit>"}
            if reply_ledger.decision(f) == FIX and f["kind"] != "fixed" else
            {"id": f["id"], "kind": f["kind"], "text": f["text"]} for f in record["findings"]]})
    parts = [
        f"# Make the changes the owner chose on {repo}#{number}\n\nPR: {url}\n",
        "The owner answered the questions below about review comments. Make each change whose answer is `fix`, and nothing "
        "else.\n",
        *work,
        "\n## Steps\n",
        f"1. Run `{state_py} hold {repo} {number} --for 2h`. When it exits 3, a crazy-diamond worker is on the PR: wait for "
        "it to end, then hold again. Hold again before the time runs out.",
        f"2. Check out the PR's head branch (`gh pr checkout {number}`), make the changes, run the related checks, and push.",
        "3. After the push landed, write the replies. Save this JSON with your own words to a file, and run "
        f"`python3 <bot home>/scripts/crazy-diamond/replies.py --home <bot home> write --repo {repo} --pr {number} "
        "--input-file <file>`. This step is a part of the work, also when another instruction says to submit nothing: the "
        "command never submits a review, and it leaves as a draft what the setting or the owner keeps a draft. Keep the "
        "text of a finding you did not work on: the owner approved that text, and another one is asked about again.",
        "```json\n" + json.dumps({"replies": template}, ensure_ascii=False, indent=2) + "\n```",
        "   When you could not make a change, leave its `kind` as `needs_owner` with a new `text`, `question`, and "
        "`declined`, as under \"Replies\" below.",
        "4. When you pushed a commit, follow \"Propagating to stacked PRs\" below.",
        f"5. Last, also when the work fails: `{state_py} release {repo} {number}`. Then report, with the output of step 3.",
        "\nYou have no `run`, so leave out the rule below that starts with `state.py started`. The hold is in its place.\n",
        skill_part(skill, "## 4. Worker instructions", "### Going on after a move"),
        skill_part(skill, "### Replies", "## 5."),
        skill_part(skill, "### Propagating to stacked PRs", "### Replies"),
    ]
    return "\n".join(parts).replace("<bot home>", bot_home) + "\n"


# ---------------------------------------------------------------- command line

def parse(args, required, optional=(), switches=(), many=()):
    """{flag: value} of the arguments; a flag in many has a list. Raises TriageError."""
    out, it = {flag: [] for flag in many}, iter(args)
    for flag in it:
        if flag in switches:
            out[flag] = True
            continue
        value = next(it, None)
        if flag not in (*required, *optional, *many) or value is None or (flag in out and flag not in many):
            raise TriageError(f"unexpected argument {flag}\n\n{USAGE}")
        if flag in many:
            out[flag].append(value)
        else:
            out[flag] = value
    missing = [flag for flag in required if flag not in out]
    if missing:
        raise TriageError(f"missing {', '.join(missing)}\n\n{USAGE}")
    if "--repo" in out and not re.fullmatch(crazy_diamond.REPO_RE, out["--repo"]):
        raise TriageError(f"--repo must be OWNER/REPO, got {out['--repo']!r}")
    for flag in ("--pr", "--item", "--max"):
        if flag in out:
            if not re.fullmatch(r"[1-9][0-9]*", out[flag]):
                raise TriageError(f"{flag} must be a whole number of 1 or more, got {out[flag]!r}")
            out[flag] = int(out[flag])
    return out


def parse_readings(pairs):
    readings = {}
    for pair in pairs:
        fid, _, meaning = pair.partition("=")
        if meaning not in (FIX, DECLINE, KEEP) or fid in readings:
            raise TriageError(f"--read takes <finding id>=<{FIX}|{DECLINE}|{KEEP}>, each finding once, got {pair!r}")
        readings[fid] = meaning
    return readings


def emit(data):
    print(json.dumps(data, ensure_ascii=False, indent=2))


def undone(replies):
    return int(any(r["step"] == reply_ledger.UNWRITTEN or r["result"] == "not_written" for r in replies))


def main(argv):
    home, rest = cli_args.home_arg(argv)
    if not rest:
        return cli_args.usage_exit(USAGE)
    cmd, args = rest[0], rest[1:]
    pr_flags = ("--repo", "--pr")
    try:
        cfg = crazy_diamond.load_config(home)
        state = state_files.State(cfg.state_dir)
        if cmd == "write":
            opts = parse(args, (*pr_flags, "--input-file"))
            with open(opts["--input-file"], encoding="utf-8") as f:
                raw = json.load(f)
            replies = write(cfg, state, opts["--repo"], opts["--pr"], raw)
            emit({"replies": replies})
            return undone(replies)
        if cmd == "thread":
            opts = parse(args, (*pr_flags, "--comment"), ("--thread",))
            emit(read_thread(state, opts["--repo"], opts["--pr"], opts["--comment"], opts.get("--thread")))
            return 0
        if cmd == "ask":
            opts = parse(args, (*pr_flags, "--comment-file"), ("--max",), ("--append",))
            return ask(state, opts)
        if cmd == "note":
            return note(state, parse(args, (*pr_flags, "--item", "--comment-file")))
        if cmd == "answer":
            opts = parse(args, (*pr_flags, "--item", "--spec-file"), switches=("--restart",), many=("--read",))
            decided, unclear, replies, spec = answer(cfg, state, opts["--repo"], opts["--pr"], opts["--item"],
                                                     parse_readings(opts["--read"]), home, "--restart" in opts)
            if spec:
                with open(opts["--spec-file"], "w", encoding="utf-8") as f:
                    f.write(spec)
            emit({"decided": decided, "unclear": unclear, "replies": replies,
                  "worker_spec": opts["--spec-file"] if spec else None})
            return undone(replies)
        if cmd == "settle":
            opts = parse(args, pr_flags, switches=("--owner-approved",))
            key = f"{opts['--repo']}#{opts['--pr']}"
            policies = policies_now(cfg, state, key)
            with writing(state) as ledger:
                if key not in ledger["prs"]:
                    raise TriageError(f"{key} has no replies")
                renew_policies(ledger["prs"][key], policies)
                reply_settler.Settler(state, ledger, opts["--repo"], opts["--pr"], "--owner-approved" in opts).run()
                replies = [reply_ledger.summary(r) for r in ledger["prs"][key]["comments"].values()
                           if step(r) != reply_ledger.SETTLED or (r["written"] or {}).get("as") != POST]
            emit({"replies": replies})
            return undone(replies)
        if cmd == "list":
            opts = parse(args, (), pr_flags)
            emit([{"pr": key, **reply_ledger.summary(r)} for key, pr in sorted(reply_ledger.load(state)["prs"].items())
                  for r in pr["comments"].values()
                  if opts.get("--repo") in (None, key.rpartition("#")[0])
                  and opts.get("--pr") in (None, int(key.rpartition("#")[2]))])
            return 0
    except crazy_diamond.ConfigError as e:
        print(e, file=sys.stderr)
        return STOP_CODES["config"]
    except GhError as e:
        print(e.message, file=sys.stderr)
        return STOP_CODES[e.kind]
    except (OSError, ValueError, TriageError) as e:
        return cli_args.usage_exit(str(e))
    return cli_args.usage_exit(USAGE)


def note(state, opts):
    pr = reply_ledger.load(state)["prs"].get(f"{opts['--repo']}#{opts['--pr']}") or {"comments": {}}
    text = reply_questions.note(pr["comments"].values(), orca_item.events(opts["--item"]), reply_questions.MAX_COMMENT)
    if not text:
        print("the item says it all already", file=sys.stderr)
        return 1
    with open(opts["--comment-file"], "w", encoding="utf-8") as f:
        f.write(text)
    emit({"orca_args": ["--text-file", opts["--comment-file"]]})
    return 0


def ask(state, opts):
    path = opts["--comment-file"]
    before = ""
    if "--append" in opts:
        with open(path, encoding="utf-8") as f:
            before = f.read().rstrip("\n") + "\n\n"
    with writing(state) as ledger:
        pr = ledger["prs"].get(f"{opts['--repo']}#{opts['--pr']}") or {"comments": {}}
        comment, ids, orca_args, left_out = reply_questions.ask(
            opts["--pr"], pr["comments"].values(), min(opts.get("--max", reply_questions.MAX_ASKS), reply_questions.MAX_ASKS),
            reply_questions.MAX_COMMENT - len(before))
        for finding in (f for r in pr["comments"].values() for f in r["findings"] if f["id"] in ids):
            finding["asked"] = True
        if ids:
            state_files.write_json(state.replies, ledger)
    if not ids:
        print(f"no question fits; {left_out} left out" if left_out else "no question about a reply is open", file=sys.stderr)
        return 1
    with open(path, "w", encoding="utf-8") as f:
        f.write(before + comment)
    emit({"findings": ids, "left_out": left_out,
          "orca_args": [*([] if before else ["--comment-file", path]), *orca_args]})
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
