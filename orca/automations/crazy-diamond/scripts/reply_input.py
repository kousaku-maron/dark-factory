"""Checks what a worker gives `replies.py write`, and joins it with what replies.json has. No I/O. Python standard
library only.
"""
from __future__ import annotations

import crazy_diamond
import reply_ledger
import reply_permission
import reply_questions
from crazy_diamond import ALLOWED, WONT_FIX
from record_fields import TriageError, as_count, as_line, as_list, as_object, as_text
from reply_ledger import FIX
from verifier_questions import MAX_ASK, MAX_OPTION_LABEL

MAX_CHANGES = 5


def parse_input(raw):
    entries = []
    for i, entry in enumerate(as_list(as_object(raw, "input", ("replies",))["replies"], "replies", 1)):
        where = f"replies[{i}]"
        as_object(entry, where, ("comment", "findings"), ("thread",))
        findings = []
        for j, f in enumerate(as_list(entry["findings"], f"{where}.findings", 1)):
            at = f"{where}.findings[{j}]"
            as_object(f, at, ("kind",), ("id", "text", "question", "changes", "declined", "allowed"))
            if f["kind"] not in crazy_diamond.REPLY_KINDS:
                raise TriageError(f"{at}.kind: {f['kind']!r} is not one of {', '.join(crazy_diamond.REPLY_KINDS)}")
            silent = f["kind"] == "agree" and not f.get("text")
            out = {"kind": f["kind"], "text": "" if silent else as_line(f.get("text"), f"{at}.text")}
            if "id" in f:
                out["id"] = as_line(f["id"], f"{at}.id")
            out.update({k: f[k] for k in ("question", "changes", "declined") if k in f})
            if f["kind"] != "needs_owner" and any(k in f for k in ("question", "changes", "declined")):
                raise TriageError(f"{at}: question, changes, and declined belong to needs_owner")
            if "allowed" in f:
                if f["kind"] != ALLOWED:
                    raise TriageError(f"{at}: allowed belongs to {ALLOWED}")
                out["allowed"] = parse_allowed(f["allowed"], f"{at}.allowed")
            if any("<!-- crazy-diamond" in str(v) for v in f.values()):
                raise TriageError(f"{at}: leave the hidden mark to this command")
            findings.append(out)
        entries.append({"comment": as_line(entry["comment"], f"{where}.comment"), "findings": findings,
                        "thread": as_line(entry["thread"], f"{where}.thread") if entry.get("thread") else None})
    ids = [e["comment"] for e in entries]
    if len(set(ids)) != len(ids):
        raise TriageError("replies: each comment gets one reply, so name it once")
    return entries


def parse_allowed(raw, where):
    """What the worker gave for a permission. A field it left out is no error: the reply is then not posted by itself."""
    as_object(raw, where, (), ("sorted", "why_not_act", "quote", "read", "follow_up"))
    out = dict(raw)
    if "sorted" in raw and raw["sorted"] not in ("act", reply_permission.WAIT):
        raise TriageError(f"{where}.sorted: must be act or {reply_permission.WAIT}, got {raw['sorted']!r}")
    if raw.get("sorted") == "act":
        raise TriageError(f"{where}.sorted: fix an act finding and report it as fixed; the permission changes nothing")
    for key, check in (("why_not_act", as_line), ("quote", as_text), ("read", as_line)):
        if key in raw:
            out[key] = check(raw[key], f"{where}.{key}")
    if raw.get("follow_up") is not None:
        as_count(raw["follow_up"], f"{where}.follow_up")
    return out


def check_question(number, finding, where):
    """Raises TriageError unless the owner can be asked about this finding."""
    for key in ("question", "declined"):
        finding[key] = as_line(finding.get(key), f"{where}.{key}")
    line = reply_questions.prompt(number, finding)
    if len(line) > MAX_ASK or not line.endswith(("?", "？")):
        raise TriageError(f"{where}.question: must end with ? and be at most {MAX_ASK} characters with its id: {line!r}")
    finding["changes"] = [as_line(c, f"{where}.changes") for c in as_list(
        finding.get("changes") or [reply_questions.DEFAULT_CHANGE], f"{where}.changes", 1, MAX_CHANGES)]
    bad = [c for c in finding["changes"] if "|" in c or len(c) > MAX_OPTION_LABEL or c in reply_questions.RESERVED]
    if bad or len(set(finding["changes"])) != len(finding["changes"]):
        raise TriageError(f"{where}.changes: each must differ, hold no |, and have at most {MAX_OPTION_LABEL} "
                          f"characters: {finding['changes']}")


def merged(number, pr, old, entry, edited):
    """The findings of a record after a worker's entry. An answer of the owner stays with the finding it was about, and so
    does that they were asked. When the entry leaves out a finding they were asked about, one of its findings may be the
    same, so they count as asked too, and so does a new one beside a finding they were asked about. The proof stays only
    when the reply is posted, because it says how that came about."""
    before = {f["id"]: f for f in (old["findings"] if old else [])}
    named = [f["id"] for f in entry["findings"] if "id" in f]
    unknown = [i for i in named if i not in before]
    if unknown or len(set(named)) != len(named):
        raise TriageError(f"{entry['comment']}: findings have the id(s) {', '.join(before) or 'none yet'}, each once")
    left_out = {i: f for i, f in before.items() if i not in named}
    any_asked = any(map(reply_ledger.with_owner, before.values()))
    lost = [i for i, f in left_out.items() if reply_ledger.owner_spoke(f) or f["kind"] == "needs_owner"
            or (f["kind"] == ALLOWED and any_asked)]
    if lost and not edited:
        raise TriageError(f"{entry['comment']}: name the finding(s) {', '.join(lost)} by id, because the owner was asked "
                          "about them; replies.py list prints them")
    unnamed = any(map(reply_ledger.with_owner, left_out.values()))
    maybe_asked = any_asked and not (old and reply_ledger.is_posted(old))
    out = []
    for given in entry["findings"]:
        prev = before.get(given.get("id"), {})
        finding = {**given, "id": given.get("id") or f"R{pr['next']}"}
        if not prev:
            pr["next"] += 1
        if finding["kind"] == "needs_owner":
            finding = {**{k: prev[k] for k in ("question", "changes", "declined") if k in prev}, **finding}
            check_question(number, finding, f"{entry['comment']} {finding['id']}")
        if finding["kind"] == ALLOWED and "allowed" in prev:
            finding.setdefault("allowed", prev["allowed"])
        if finding["kind"] == ALLOWED and "proof" in prev and reply_ledger.is_posted(old):
            finding["proof"] = prev["proof"]
        if "heard" in prev:
            finding["heard"] = prev["heard"]
        if prev.get("asked") or unnamed or (maybe_asked and not prev):  # it may be the one they were asked about
            finding["asked"] = True
        decided = reply_ledger.decision(prev)
        if decided and finding["kind"] in (ALLOWED, "fixed" if decided == FIX else WONT_FIX):
            finding["owner"] = prev["owner"]
        out.append(finding)
    return out
