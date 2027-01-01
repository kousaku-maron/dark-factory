"""What a run finds, for precheck.py and jobs.py: compares GitHub with the tracker, fixes what the config lets it fix, and
says what the agent has to be told and what seen.json and observed.json hold next. Python standard library only.
"""
import contextlib
import dataclasses
import os
import sys
import time
import uuid

import drift_events
import findings
import harvest
import hook_runs
import reading
import state_writer
import status_fixes
import tracker_reads
import url_appends

BUSY_PROCESSING_SECONDS = 60 * 60
BUSY_PENDING_SECONDS = 15 * 60
LIVE, DRY_RUN, SHADOW = "live", "dry-run", "shadow"  # run modes
STATS = ("github_calls", "github_points", "tracker_calls")  # of pending.json and last-run.json, as Reader counts them


@dataclasses.dataclass(frozen=True)
class Result:
    """What detect found, with nothing of it saved yet."""
    seen: dict           # seen.json as it was, or None before the baseline
    previous: dict       # the drifts in it, as this run judges them
    back: set            # the keys of those that went away and came back
    found: dict          # findings.plan
    drifts: list
    new: list            # the drifts not seen before
    events: list
    fixes: dict
    appends: dict
    new_seen: dict
    new_observed: dict
    read_at: str
    now: str
    stats: dict
    last_run: dict


def age(path):
    try:
        return time.time() - os.path.getmtime(path)
    except FileNotFoundError:
        return None


def at_hand(state):
    """The batch an agent works on in processing.json, or is about to claim in pending.json; None without such an agent.
    The agent of a processing.json that nobody touched for an hour is dead."""
    for path, limit in ((state.processing, BUSY_PROCESSING_SECONDS), (state.pending, BUSY_PENDING_SECONDS)):
        waits = age(path)
        if waits is not None:
            return harvest.read_json(path, {}) if waits < limit else None
    return None


def events_in(path):
    return (harvest.read_json(path) or {}).get("events", [])


def waiting(state):
    """(busy, events): whether at_hand finds an agent, and the events that no agent works on, to be told again: those of
    a dead one, those of pending.json, and those that jobs.py found and has not handed out."""
    dead = age(state.processing)
    dead = events_in(state.processing) if dead is not None and dead >= BUSY_PROCESSING_SECONDS else []
    return at_hand(state) is not None, dead + events_in(state.pending) + events_in(state.untold)


def check_mode(state, seen, mode):
    """A shadow trial and a live run never share a state dir."""
    if mode == DRY_RUN or seen is None or bool(seen.get("shadow")) == (mode == SHADOW):
        return
    if mode == SHADOW:
        raise reading.Stop("config", f"{state.dir} holds the state of live runs; give --shadow its own state_dir")
    raise reading.Stop("config", f"{state.dir} holds the state of --shadow runs; give live runs their own state_dir")


def items_of(events):
    """{item key: whether a drift of these events needs it in scope}, which only the kinds about an item with no ticket do."""
    out = {}
    for ev in events:
        for item in ev.get("items") or []:
            out[item["key"]] = out.get(item["key"], False) or ev["kind"] in harvest.AI_KINDS
    return out


def tickets_of(events):
    """(gone, claimed): the tickets these events name and the view may leave out, which a run reads so that their drift
    lasts: the ids of each ticket_gone, and {item key: the ids} of each link_conflict, of which findings.claimed_still
    takes those to read. A run that reads any other ticket for a waiting event could move its item to that ticket."""
    gone, claimed = set(), {}
    for ev in events:
        if ev["kind"] == "ticket_gone":
            gone.add(ev["ticket"]["id"])
        elif ev["kind"] == "link_conflict":
            for item in ev["items"]:
                claimed.setdefault(item["key"], set()).update(ev["candidates"])
    return gone, claimed


def detect(home, cfg, state, mode, seen, told, waiting=()):
    """The Result of one run, or raises Stop. Writes to the tracker, and the pending writes of observed.json, only when mode
    is LIVE. told holds the events that earlier runs told. waiting holds the events that the caller drops when this run
    does not find their drift, so their items are read also when they are too old for the searches, and the tickets
    of tickets_of also when they are outside the view."""
    started = time.time()
    reader = reading.Reader(home, cfg)
    tracker_reads.check_account(cfg, reader.adapter("accounts").get("accounts") or [])
    reader.id_pattern = tracker_reads.check_schema(cfg, reader.adapter("schema"))
    decisions = harvest.read_json(state.decisions) or {}
    observed = harvest.read_json(state.observed) or {}
    today = harvest.today()
    now = harvest.now_iso()
    read_at = status_fixes.stamp()  # before the tracker is read: the next run reads the version history from here

    found = findings.plan(reader, cfg, decisions, observed, today, items_of(waiting), tickets_of(waiting))
    read_by = status_fixes.stamp()  # after the tracker is read, and before its version history is
    drifts = found["drifts"]
    new_observed = found["observed"]
    history = status_fixes.History(reader, read_at)
    owner = status_fixes.Owner(reader)
    observed, uncertain = status_fixes.settle(observed, found, owner, history, read_by)
    observed, back = status_fixes.came_back((seen or {}).get("drifts") or {}, observed, decisions, found)
    reverted = status_fixes.undone(observed, found) | uncertain | back
    observed = dict(observed, writes={k: v for k, v in (observed.get("writes") or {}).items() if k not in reverted})
    previous = {k: v for k, v in ((seen or {}).get("drifts") or {}).items() if k not in reverted}
    previous = hook_runs.adopt_told_detects(cfg, previous, (seen or {}).get("saved_at", ""), told, decisions)
    new = [d for d in drifts if d.key not in previous
           or told_more(d.kind, previous[d.key].get("action"), cfg.actions[d.kind])]
    new_keys = {d.key for d in new}
    fixes = status_fixes.plan_fixes(cfg, found, new_keys, observed, decisions, previous, owner, history, read_by) \
        if seen is not None and mode != SHADOW else {}
    records = status_fixes.apply_fixes(reader, fixes, read_at, status_fixes.journal_to(state)) \
        if mode == LIVE else {}
    new = [d for d in drifts if d.key in new_keys or (d.key in fixes and fixes[d.key].reasked)]
    new_keys = {d.key for d in new}
    appends = found["appends"] if seen is not None and mode != SHADOW else {}
    appended = url_appends.apply_appends(reader, appends, new_observed) if mode == LIVE else set()
    if appended:
        # a drift this run's append settled tells no one and runs no detect hook, and stays out of seen.json, so a
        # later run that still finds the URL missing tells it as new
        drifts = found["drifts"] = [d for d in drifts if not (d.kind == "pr_link_missing"
                                                              and (d.ticket, d.items[0].lower()) in appended)]
        new = [d for d in new if d in drifts]
        new_keys = {d.key for d in new}
    events, asked = [], set()
    for d in drifts:
        fix = fixes.get(d.key)
        if fix and (fix.done or fix.deferred or fix.mode == harvest.IGNORE or (fix.write and not fix.not_fixed)):
            continue  # written, an ignored setter's, or to decide again next run: nothing for the owner now
        if hook_runs.detect_hooks(cfg, found, d):
            continue  # its detect hooks run in place of telling the owner (detect_events)
        if seen is not None and ((d.key in new_keys and cfg.actions[d.kind] != harvest.IGNORE)
                                 or (fix and (fix.not_fixed or fix.outdated))):
            ev = drift_events.event(cfg, found, d, observed.get("ai_tried") or {}, fix)
            if ev["action"] == harvest.AI_ONLY and "ai_try" not in ev:
                continue  # the agent looked for this item's ticket already, and the owner does not want to know
            events.append(ev)
            if fix and ev["action"] == harvest.ASK:
                fix.asked, fix.since = True, read_by
                asked.add(d.key)
    new_observed["statuses"] = status_fixes.next_statuses(found, observed.get("statuses") or {}, records, read_at)
    new_observed["known_merges"] = status_fixes.next_known_merges(cfg, found, observed, fixes, asked)
    new_observed["outdated"] = status_fixes.told_outdated(fixes, observed, decisions)
    new_seen = {"baseline_at": (seen or {}).get("baseline_at") or now, "saved_at": read_at,
                "drifts": {d.key: dict({"occurrence": occurrence(previous, new_keys, d.key),
                                          "action": cfg.actions[d.kind], "subject": drift_events.subject(found, d)},
                                         **({"fix": fixes[d.key].context()} if d.key in fixes else {}))
                           for d in drifts if not (d.key in fixes and fixes[d.key].deferred)}}
    if not found["complete"]:  # an unread ticket hides findings this run cannot judge; keep them so none wakes again
        previous = status_fixes.mark_gone(previous, found, fixes, read_at)
        new_seen["drifts"] = dict(previous, **new_seen["drifts"])
    # a write is kept while its drift is, including one an incomplete run could not read
    kept = set(new_seen["drifts"]) | {d.key for d in drifts}
    new_observed["writes"] = {k: v for k, v in sorted(dict(observed.get("writes") or {}, **records).items())
                              if k in kept}
    # settle left the pending writes whose ticket this run did not read: a later run may, unless the whole view was
    # read and the ticket is not in it
    if observed["pending"] and not found["complete"]:
        new_observed["pending"] = observed["pending"]
    if seen is not None and mode != SHADOW:
        tracker_reads.get_tickets(reader, found["tickets"], hook_runs.written_tickets(decisions, observed))
        occurrences = {k: v["occurrence"] for k, v in new_seen["drifts"].items()}
        hooks, new_observed["hooks"] = hook_runs.hook_events(cfg, decisions, observed, found, occurrences)
        detected, new_observed["detect"] = hook_runs.detect_events(cfg, found, new_keys, occurrences, decisions,
                                                                   observed, new_observed, read_at)
        hooks += detected
    else:
        hooks, new_observed["hooks"], new_observed["detect"] = [], {}, {}
    hooks += hook_runs.after_write_events(cfg, found, fixes, records, read_at)
    if mode == SHADOW:
        new_seen["shadow"] = True
    stats = {name: getattr(reader, name) for name in STATS}
    last_run = dict(stats, at=now, seconds=round(time.time() - started, 1), items=len(found["items"]),
                    tickets=len(found["tickets"]), drifts=len(drifts), events=len(events) + len(hooks),
                    notes=reader.notes, writes=records)
    return Result(seen, previous, back, found, drifts, new, events + hooks, fixes, appends, new_seen, new_observed, read_at,
                  now, stats, last_run)


def told_more(kind, before, now):
    """Whether a drift that was there under the action `before` is new under `now`, which tells more of it: one that was
    ignored and is reported now, or one that only the AI was told of and the owner hears of now."""
    order = harvest.actions_of(kind)
    return before in order and order.index(now) < order.index(before)


def occurrence(previous, new_keys, key):
    """The drift's occurrence in seen.json: the one it has, or a new one for a new drift. A drift reported again after
    actions ignore is a new occurrence, so an answer the owner gave before it was ignored does not answer the new ask."""
    if key in new_keys:
        return uuid.uuid4().hex
    return (previous.get(key) or {}).get("occurrence") or uuid.uuid4().hex


def told_again(stale, fresh):
    """The stale events and the fresh ones, with one per key, the newest."""
    keys = {e["key"] for e in fresh}
    return [e for e in {e["key"]: e for e in stale}.values() if e["key"] not in keys] + fresh


def save(state, writer, result, events=(), tell=None):
    """Saves what a run found. tell writes the events, when there are any, and a run that dies in between repeats events
    and never loses them. seen.json goes before observed.json: a run that dies between those two leaves the drift it
    reported in seen with the statuses of the run before, so the next run neither reports it again nor decides its cause
    from a status that already shows the drift. ai_tried is read here, since an agent may have claimed events while this run
    read GitHub and the tracker (state.py claim)."""
    if events:
        # before the events, seen.json drops the drifts this run found gone and still leaves out the new ones: a
        # run that dies after them then tells a drift that comes back, and one that dies before them tells
        # the new ones again. One that came back stays with its mark, so the next run takes it for new too. Its
        # saved_at is this run's, since it holds this run's view of the drifts gone (adopt_told_detects)
        kept = {k: v for k, v in result.previous.items() if k in result.new_seen["drifts"]}
        writer.write_seen(dict(result.seen, saved_at=result.read_at,
                               drifts=dict(kept, **{k: result.seen["drifts"][k] for k in result.back})))
        tell(events)
    writer.write_seen(result.new_seen)
    ai_tried = (harvest.read_json(state.observed) or {}).get("ai_tried") or {}
    writer.write_observed(dict(result.new_observed, ai_tried={
        k: v for k, v in ai_tried.items() if k in result.new_observed["items"]}))


def save_baseline(state, writer, result):
    if not result.found["complete"]:
        print("baseline not recorded: the scope view was not read in full; the next run tries again")
        return
    save(state, writer, result)
    counts = {}
    for d in result.drifts:
        counts[d.kind] = counts.get(d.kind, 0) + 1
    detail = ", ".join(f"{k} {n}" for k, n in sorted(counts.items())) or "none"
    print(f"baseline: recorded {len(result.drifts)} drifts as reported ({detail}); only new ones wake the agent")


def stop_entry(state, stop):
    """stop.json for this Stop. A stop for the same reason as the one there is that stop, and keeps its since, and when
    jobs.py handed it to an agent."""
    previous = harvest.read_json(state.stop) or {}
    same = previous.get("code") == stop.code and previous.get("message") == stop.message
    taken = {"taken_at": previous["taken_at"]} if same and "taken_at" in previous else {}
    return {"code": stop.code, "kind": stop.kind, "message": stop.message,
            "since": previous["since"] if same else harvest.now_iso(),
            "reported": bool(previous.get("reported")) if same else False, **taken}


def record_stop(state, stop):
    with state_writer.locked(state) as writer:
        writer.write_stop(stop_entry(state, stop))


def recorded(home, config, mode, run):
    """What run(cfg, state) returns, while this process holds precheck.lock. Its Stop is raised again, once it is in
    stop.json for a live run. stop.json goes away with the next live run that has none."""
    state = harvest.State(os.path.join(home, harvest.DEFAULT_STATE_DIR))
    with contextlib.ExitStack() as run_lock:
        try:
            try:
                cfg = harvest.load_config(home, config)
            except harvest.ConfigError as e:
                raise reading.Stop("config", str(e)) from None
            state = harvest.State(cfg.state_dir)
            if mode != DRY_RUN:
                try:
                    run_lock.enter_context(state_writer.one_precheck(state))
                except state_writer.LockBusy:
                    raise state_writer.LockBusy("another precheck run holds the state lock") from None
            try:
                result = run(cfg, state)
            except (reading.Stop, state_writer.LockBusy):
                raise
            except Exception as e:  # a corrupt state file or a malformed adapter answer: tell the owner
                import traceback  # slow to load, and only an error needs it
                traceback.print_exc()
                raise reading.Stop("internal", f"{type(e).__name__}: {e}") from None
        except reading.Stop as e:
            line = f"stopped ({e.code} {e.kind}): {e.message}"
            print(line)
            print(line, file=sys.stderr)
            if mode == LIVE:
                record_stop(state, e)
            raise
        if mode == LIVE:
            try:
                with state_writer.locked(state) as writer:
                    writer.write_stop(None)
            except state_writer.LockBusy as e:  # the events are saved, and must wake the agent
                print(f"stop.json stays as it is: {e}", file=sys.stderr)
        return result
