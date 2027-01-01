"""Fixes a ticket's status (fix_status): why a status drift is there, whether this run writes set_to, the write itself,
and the records in observed.json that keep a later or a dead run from writing twice or over a person's edit. Python
standard library only.
"""
import dataclasses
import datetime

import harvest
import model
import reading
import state_writer


def stamp():
    """Now to the millisecond, so a version history read from it holds every edit after it."""
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")


@dataclasses.dataclass
class Fix:
    """One fixable drift whose ticket state has a set_to: why it is there and what this run does about it."""
    ticket: str
    status: str        # the ticket's status the cause was decided on
    set_to: str
    cause: str
    detail: str        # why the cause is unknown, or ""
    mode: str          # auto | ask, from fix_status; ignore for an ignored setter or a kind actions ignore
    write: bool        # this run writes set_to: auto on a new drift, or the owner answered fix
    since: str         # no one may have changed the status after this time, or it is not written: when harvest judged
                       # the status, or asked the owner about it
    not_fixed: str = ""   # why this run did not write, for the owner: a failed write
    outdated: str = ""    # why the owner's answer of fix no longer holds; the event asks again
    done: bool = False    # an earlier run wrote it: nothing to tell or write
    deferred: bool = False  # the status moved before the write; the next run decides again
    asked: bool = False     # an ask event about it went to the owner, on this run or an earlier one
    reasked: bool = False   # the write found that the status may have changed since `since`: a new case, asked now

    def context(self):
        """What seen.json keeps of it, so ledger.py records an answer only to a drift the owner was asked about,
        with the status and set_to that were asked about, and a later run reports the same cause and writes on the
        answer only when the status did not change since."""
        return dict({"ticket": self.ticket, "cause": self.cause, "status": self.status, "set_to": self.set_to,
                     "since": self.since},
                    **({"cause_detail": self.detail} if self.detail else {}), **({"asked": True} if self.asked else {}))


class Owner:
    """The owner's tracker user, asked of the adapter once a run and only when a cause needs it."""

    def __init__(self, reader):
        self.reader, self.value = reader, None

    def __call__(self):
        if self.value is None:
            try:
                self.value = harvest.user_id(self.reader.adapter("self").get("user_id"))
            except reading.Stop as e:
                self.reader.note(f"cannot tell who the owner is: {e.message}")
                self.value = ""
        return self.value


HISTORY_DAYS = 7  # notion-get-version-changes reads at most this far back in one call


class History:
    """The tracker's version history, read from a status record's time: history(since) is the adapter's `history`
    answer for that time, or {"since": "", "reason"} when it cannot be read. Notion merges each ticket's editors over
    the whole range a call reads, so a ticket's row is right only from its own record's time: one call per distinct
    time, asked only when a cause or a dead run's write needs it. A run's records share a few times (read_at, and the
    time its writes returned), so a run makes one or two calls. A time older than one call reads back is read from
    as far back as it can, which model.changes_since then refuses."""

    def __init__(self, reader, now):
        self.reader, self.answers = reader, {}
        self.floor = model.parse_time(now) - datetime.timedelta(days=HISTORY_DAYS) + datetime.timedelta(minutes=10)

    def __call__(self, since):
        start = model.parse_time(since)
        if not start:
            return {"since": "", "reason": f"no time for the status the last run saw: {since!r}"}
        since = max(start, self.floor).isoformat(timespec="milliseconds")
        if since not in self.answers:
            try:
                got = self.reader.adapter("history", {"since": since})
                answer = dict(got, tickets={harvest.normalize_ticket_id(k): v
                                            for k, v in (got.get("tickets") or {}).items()})
            except reading.Stop as e:
                answer = {"since": "", "reason": e.message}
            if not answer.get("since"):
                self.reader.note(f"cannot read the version history from {since}: {answer.get('reason')}")
            self.answers[since] = answer
        return self.answers[since]


def is_landed_issue(cfg, drift):
    """Whether the drift says that an issue as ticket should be closed, because a PR of it landed."""
    return cfg.issue_tickets and dict(drift.detail).get("ticket_state") == model.LANDED


def last_merges(cfg, found):
    """{ticket: the last merge of a landed PR that says it closes this issue}. A PR merged into the branch of a PR that was
    then closed never landed, so its merge closes nothing."""
    out = {}
    for key, item in found["items"].items():
        for ticket in model.tickets_of(cfg, item, found["links"].get(key)) & set(item.ticket_ids):
            if item.merged_at and found["pr_states"].get(key) == model.LANDED:
                out[ticket] = max(item.merged_at, out.get(ticket, ""))
    return out


def moved_since(cfg, drift, recorded_at, last_merge):
    """The `since` of a drift whose cause is that GitHub moved on: `recorded_at`, the time of the ticket's status record.
    An issue as ticket is also landed again, with no new merge, when a PR that kept it from being so is closed. Someone may
    have reopened it after the merge and before the record, so its `since` is no later than the last merge that closes it."""
    if not is_landed_issue(cfg, drift):
        return recorded_at
    return min(recorded_at, last_merge or recorded_at, key=model.parse_time)


def no_new_merge(ticket, last_merge, known, answer, history):
    """Why GitHub did not move on although this issue as ticket is landed again, or "" when it did. Without a merge after
    the one in observed known_merges, or after the owner answered keep, only a PR that kept it from being so was closed.
    The reason names who closed or reopened the issue since that merge, as far back as one call reads (HISTORY_DAYS)."""
    seen = [known.get(ticket), answer.get("at") if answer.get("answer") == "keep" else None]
    if not last_merge or not any(at and model.parse_time(last_merge) <= model.parse_time(at) for at in seen):
        return ""
    editors = ((history(last_merge).get("tickets") or {}).get(ticket) or {}).get("editors")
    who = f"; {', '.join(editors)} closed or reopened it after its last merge" if editors else ""
    return ("no PR that closes the issue has merged since harvest first saw the issue or asked about it, or since the owner "
            f"kept it open{who}")


def next_known_merges(cfg, found, observed, fixes, asked):
    """observed known_merges: {issue as ticket: the last merge that closes it, as of when harvest first saw the issue or
    last asked the owner about it as landed}, for no_new_merge in a later run. `asked` holds the keys of the drifts this
    run asked about. An issue that waits for an answer and has no record was asked about by a run that died before it
    saved observed.json. An issue keeps its record while it is listed, also when its PRs are not read."""
    if not cfg.issue_tickets:
        return {}
    statuses = observed.get("statuses") or {}
    listed = {tid for tid, t in found["tickets"].items() if t.listed}
    out = {tid: at for tid, at in (observed.get("known_merges") or {}).items() if tid in listed or not found["complete"]}
    landed = [d for d in found["drifts"] if is_landed_issue(cfg, d)]
    asked_now = {d.ticket for d in landed if d.key in asked}
    waiting = {d.ticket for d in landed if d.key in fixes and fixes[d.key].mode == harvest.ASK}
    for tid, last_merge in last_merges(cfg, found).items():
        if tid in asked_now or (tid in listed and tid not in out and (tid not in statuses or tid in waiting)):
            out[tid] = last_merge
    return dict(sorted(out.items()))


def plan_fixes(cfg, found, new_keys, observed, decisions, seen_drifts, owner, history, read_by):
    """{drift key: Fix} for each fixable drift with a set_to, and for each one with no set_to whose cause is an ignored
    setter. A drift seen.json does not hold has its cause decided now from the status the last run saw; one it holds
    keeps the cause seen.json recorded, also when it was there under actions ignore and is reported now, since the last
    run's status already shows it. A drift of a kind actions ignore, and an ignored setter's, has a Fix of mode ignore:
    it never writes and tells no one, on this run and later ones, and has no open ask.
    A drift written once (observed writes) is never written again. An answer whose status or set_to no longer holds
    is not acted on: the drift's event asks again, once per answer (observed outdated), with the status as it is now.
    A status that no PR writes down (model.says_closed) is asked about whatever the cause.
    A Fix's `since` is `read_by`, a time after this run read the tickets, for a drift found now, but moved_since when
    GitHub moved on: that cause says no one changed the status from there on. An issue as ticket that is landed again with
    no_new_merge did not get there by GitHub moving on, so its cause is unknown."""
    statuses = observed.get("statuses") or {}
    written = observed.get("writes") or {}
    told = observed.get("outdated") or {}
    answers = decisions.get("fixes") or {}
    merges, known = last_merges(cfg, found), observed.get("known_merges") or {}
    current = {d.key for d in found["drifts"]}
    gone = {}  # ticket -> what the owner answered fix to, for a drift the last run had and this one does not
    for key, answer in answers.items():
        asked = (seen_drifts.get(key) or {}).get("fix") or {}
        if answer.get("answer") == "fix" and asked.get("ticket") and key not in current and key not in written:
            gone[asked["ticket"]] = answer
    fixes = {}
    for d in found["drifts"]:
        if d.kind not in harvest.FIXABLE:
            continue
        reported = cfg.actions[d.kind] != harvest.IGNORE
        detail = dict(d.detail)
        set_to = detail.get("set_to")
        ticket = found["tickets"][d.ticket]
        ignored = frozenset(s.user for s in cfg.ignored_setters
                            if s.matches(d.kind, detail.get("ticket_state"), ticket.status))
        if not set_to and not ignored:
            continue
        if d.key not in seen_drifts:
            cause, why = model.fix_cause(ticket, statuses.get(d.ticket), owner, history, ignored)
            last_merge = merges.get(d.ticket, "")
            if cause == harvest.GITHUB_MOVED and is_landed_issue(cfg, d):
                why = no_new_merge(d.ticket, last_merge, known, answers.get(d.key) or {}, history)
                cause = harvest.UNKNOWN_CAUSE if why else cause
            status, asked = ticket.status, False
            since = (moved_since(cfg, d, statuses[d.ticket]["at"], last_merge) if cause == harvest.GITHUB_MOVED
                     else read_by)
        else:
            seen = seen_drifts[d.key].get("fix") or {}
            cause, why = seen.get("cause", harvest.UNKNOWN_CAUSE), seen.get("cause_detail", "")
            status, asked = seen.get("status", ticket.status), bool(seen.get("asked")) and reported
            since = seen.get("since", "")
        if not set_to and cause != harvest.IGNORED_SETTER:
            continue
        mode = model.fix_mode(cfg, cause) if reported else harvest.IGNORE
        if mode == harvest.AUTO and not detail.get("written", True):
            mode = harvest.ASK
        fix = Fix(d.ticket, status, set_to, cause, why, mode, write=False, since=since, asked=asked)
        if fix.mode == harvest.IGNORE:
            fixes[d.key] = fix
            continue
        # an answer counts only for the occurrence it was given to: a drift that comes back is asked again
        answer = answers.get(d.key) or {}
        if d.key in new_keys or answer.get("occurrence") != (seen_drifts.get(d.key) or {}).get("occurrence"):
            answer = {}
        if d.key in written:
            fix.done = not written[d.key].get("not_fixed")
        elif answer.get("answer") == "fix":
            if told.get(d.key) == answer.get("at"):
                pass  # the ask that said so replaced the one it answers, whatever the status is now
            elif (answer.get("status"), answer.get("set_to")) == (ticket.status, set_to):
                fix.status, fix.write = ticket.status, True
            else:
                fix.status, fix.outdated = ticket.status, outdated(answer, ticket.status, set_to)
        elif d.key in new_keys and fix.mode == harvest.AUTO:
            fix.write = True
        if d.key in new_keys and d.ticket in gone and not fix.write:
            fix.outdated = outdated(gone[d.ticket], ticket.status, set_to)
        fixes[d.key] = fix
    return fixes


def outdated(answer, status, set_to):
    return (f"the owner answered fix for {answer.get('status')!r} -> {answer.get('set_to')!r}, but the case changed "
            f"before it was written and is now {status!r} -> {set_to!r}; nothing was written")


def told_outdated(fixes, observed, decisions):
    """observed outdated: the answer each drift's outdated event was about, so it is told once per answer."""
    answers = decisions.get("fixes") or {}
    out = {k: v for k, v in (observed.get("outdated") or {}).items() if k in answers}
    out.update({k: answers[k]["at"] for k, f in fixes.items() if f.outdated and k in answers})
    return dict(sorted(out.items()))


def apply_fixes(reader, fixes, now, journal):
    """Writes set_to for each Fix marked write, one write per ticket. This is harvest's only way to a status write, and
    the adapter's set_status makes none without fix.since: it reads the ticket and its version history again and writes
    only while the status is still fix.status, and has been since then. When the status is another, the Fix is deferred
    and nothing is recorded, so the next run decides again. When someone may have changed it and set it back, the Fix
    asks. When two drifts of one ticket are marked write, each is reason enough, so the later since counts. Returns
    {drift key: record}: a write or a failed write, each reported once. Before each write, journal saves each write as
    pending at `now` before it is sent, and drops it once the adapter says it wrote nothing: deferred, or failed with a
    kind in harvest.NOTHING_WRITTEN. Any other failure, such as a timeout, may have landed, so its write stays pending
    and a run that dies before saving leaves it to the ticket to tell (settle). The records of writes that landed are
    at the time the last write returned, so the next run reads the version history from after harvest's own edits, with
    one call for all of them."""
    sent_to, records = {}, {}  # sent_to: {ticket: (why its write failed, set_status's answer)}
    for key, fix in sorted(fixes.items()):
        if fix.write:
            if fix.ticket not in sent_to:
                same = {k: f for k, f in fixes.items() if f.write and f.ticket == fix.ticket}
                sent = {k: {"ticket": f.ticket, "status": f.set_to, "from": f.status, "at": now}
                        for k, f in same.items()}
                journal(sent)
                try:
                    result = reader.adapter("set_status", {"id": fix.ticket, "status": fix.set_to, "from": fix.status,
                                                           "since": max(f.since for f in same.values())})
                    sent_to[fix.ticket] = "", result
                    unwritten = not result.get("ok")
                except reading.Stop as e:
                    sent_to[fix.ticket] = e.message, {}
                    unwritten = e.adapter_kind in harvest.NOTHING_WRITTEN
                if unwritten:
                    journal({}, drop=sent)
            fix.not_fixed, result = sent_to[fix.ticket]
            if result.get("changed"):
                fix.write, fix.cause, fix.detail, fix.mode = False, harvest.UNKNOWN_CAUSE, result["changed"], harvest.ASK
                fix.reasked = True
                continue
            if not fix.not_fixed and not result.get("ok"):
                fix.deferred = True
                reader.note(f"{key}: the status is {result.get('status', '')!r} now, not {fix.status!r}; not written, "
                            "the next run decides again")
                continue
        else:
            continue
        records[key] = dict({"ticket": fix.ticket, "status": fix.set_to, "at": now},
                            **({"not_fixed": fix.not_fixed} if fix.not_fixed else {}))
    returned = stamp()
    return {k: dict(r, at=returned) if not r.get("not_fixed") else r for k, r in records.items()}


def journal_to(state):
    """Saves observed.json's pending writes at once: adds those in `pending`, and drops those in `drop`. The writes and
    statuses records stay as the last run saved them, so a write that never lands leaves them as they were."""
    def journal(pending, drop=()):
        with state_writer.locked(state) as writer:
            observed = harvest.read_json(state.observed) or {}
            kept = {k: v for k, v in dict(observed.get("pending") or {}, **pending).items() if k not in drop}
            writer.write_observed(dict(observed, pending=kept))
    return journal


def own_write(rec, row, me):
    """Whether the status a pending write was to set, which its ticket shows now, is that write: True, False when a
    person set it, or None when nothing tells. `row` is what the version history says about the ticket since the run
    began (model.changes_since), and `me` the owner's user_id. harvest writes as the owner and not by hand, so the write
    never landed when the owner edited nothing, and it did when no one else did and nothing was edited by hand."""
    if row is None or not me:
        return None
    editors = {harvest.user_id(u) for u in row["editors"]}
    if me not in editors:
        return False
    return True if editors == {me} and not row["by_hand"] and row["status"] == rec["status"] else None


def settle(observed, found, owner, history, read_by):
    """(observed, uncertain keys): each pending write a dead run left, settled by the ticket as this run reads it.
    Each one may have landed or not: a write the adapter said it never made is here too when the run ended before
    apply_fixes dropped it.
    - The status it was to set: written when own_write says so. The ticket's status record is then at `read_by`, a time
      after this run read the tickets, so that the write itself is no change after it. When a person set it, the write
      was never made, and the ticket's status record is the status before it, so fix_cause names that person. When
      nothing tells, the status record makes fix_cause say so, and the owner is asked.
    - A third status: someone changed it, before or after the write; taken as written, so undone makes the drift new
      again and its cause is decided anew.
    - The status before it, with no edit to the ticket in the version history since the run began: never made.
      The drift's write record and the ticket's status record stay as the last run saved them, so a drift the dead
      run found new is decided anew from the status before it, not from one that already shows it.
    - The status before it, edited since or with no version history to tell: the write may never have landed, or
      someone set it back. Its drift is uncertain: new again, with a status record that makes fix_cause say so
      instead of naming an editor.
    An unread ticket's stays pending."""
    writes, statuses = dict(observed.get("writes") or {}), dict(observed.get("statuses") or {})
    pending, uncertain = {}, set()
    for key, rec in (observed.get("pending") or {}).items():
        t = found["tickets"].get(rec["ticket"])
        if not t or not t.listed:
            pending[key] = rec
            continue
        landed = {"ticket": rec["ticket"], "status": rec["status"], "at": rec["at"]}
        if t.status not in (rec["from"], rec["status"]):
            writes[key], statuses[rec["ticket"]] = landed, {"status": rec["status"], "at": rec["at"]}
            continue
        row, why = model.changes_since(history(rec["at"]), t.id, rec["at"])
        if t.status == rec["status"]:
            own = own_write(rec, row, owner())
            if own is not False:
                writes[key] = landed
            statuses[rec["ticket"]] = ({"status": rec["status"], "at": read_by} if own
                                       else {"status": rec["from"], "at": rec["at"]})
            if own is None:
                statuses[rec["ticket"]]["uncertain"] = why or "either harvest's write or a person set this status"
            continue
        if row is None or row["editors"]:
            statuses[rec["ticket"]] = {"status": rec["from"], "at": rec["at"],
                                       "uncertain": "the write may not have landed, or someone set it back"}
            uncertain.add(key)
    return dict(observed, writes=writes, statuses=statuses, pending=pending), uncertain


def undone(observed, found):
    """The drift keys whose write landed and whose ticket now has another status: a person changed it back.
    Each is a new drift again, with its write record dropped, so its cause is decided anew (fix_cause)."""
    keys = {d.key for d in found["drifts"]}
    out = set()
    for key, rec in (observed.get("writes") or {}).items():
        t = found["tickets"].get(rec["ticket"])
        if key in keys and not rec.get("not_fixed") and t and t.listed and t.status != rec["status"]:
            out.add(key)
    return out


def mark_gone(previous, found, fixes, read_at):
    """`previous`, the drifts in seen.json, with `gone` ({"at", "moved"}) on each status drift that a run which read the
    view in part saw go away: one whose write found another status (deferred), or one not found although this run read
    its ticket, in the view or with `get`, and it is not `there` with that ticket (findings.plan). `moved` says the ticket's status is not
    the one the drift is about, so the drift did go away; without it, an unread ticket may only hide the drift, by the
    items it shares with this one. `at` is when a run last saw it so. The mark stays until a run finds the drift
    (came_back) or reads the whole view."""
    now = {d.key for d in found["drifts"]}
    out = dict(previous)
    for key, drift in previous.items():
        fix = drift.get("fix") or {}
        t = found["tickets"].get(fix.get("ticket"))
        if key in now:
            if key in fixes and fixes[key].deferred:  # moved after this run read the view
                out[key] = dict(drift, gone={"at": stamp(), "moved": True})
        elif t and key not in found["there"]:
            moved = key.startswith("status_mismatch:") and t.status != fix["status"]
            if moved or not (drift.get("gone") or {}).get("moved"):
                out[key] = dict(drift, gone={"at": read_at, "moved": moved})
    return out


def came_back(seen_drifts, observed, decisions, found):
    """(observed, keys): the drifts mark_gone marked that this run finds and takes for new ones: each whose status moved,
    and each with an answer of fix that plan_fixes would write now, which may be to the drift that went away. Any other
    goes on as it was: it may never have gone, and nothing would be written for it. When the ticket's status record shows its status,
    that status may be one a person set back while no run could judge it, so the record makes fix_cause say it cannot
    tell, instead of GitHub moved. Only a write of harvest's after the mark explains such a record."""
    answers, writes = decisions.get("fixes") or {}, observed.get("writes") or {}
    statuses, back = dict(observed.get("statuses") or {}), set()
    for d in found["drifts"]:
        drift = seen_drifts.get(d.key) or {}
        gone, answer = drift.get("gone"), answers.get(d.key) or {}
        waits = (answer.get("answer") == "fix" and answer.get("occurrence") == drift.get("occurrence")
                 and answer["status"] == found["tickets"][d.ticket].status and d.key not in writes)
        if not gone or not (gone["moved"] or waits):
            continue
        back.add(d.key)
        record = statuses.get(d.ticket) or {}
        own = any(w["ticket"] == d.ticket and w["status"] == record.get("status") and not w.get("not_fixed")
                  and w["at"] > gone["at"] for w in writes.values())
        if record.get("status") == found["tickets"][d.ticket].status and not own:
            statuses[d.ticket] = dict(record, uncertain=model.NO_CHANGE_SHOWN)
    return dict(observed, statuses=statuses), back


def next_statuses(found, previous, records, now):
    """The status of each ticket as this run leaves it, for the next run's fix_cause, with the time the next run reads
    the version history from: what it read, at `now`, the time the run began reading; or set_to where it wrote, at
    the time the write returned. An unread ticket keeps its record."""
    out = dict(previous) if not found["complete"] else {}
    for tid, t in found["tickets"].items():
        if t.listed:
            out[tid] = {"status": t.status, "at": now}
    for rec in records.values():
        if not rec.get("not_fixed"):
            out[rec["ticket"]] = {"status": rec["status"], "at": rec["at"]}
    return dict(sorted(out.items()))
