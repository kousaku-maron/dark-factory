"""When the agent is told to run a hook's skill, or that a hook the owner answered no longer applies: the events of the
answer, after_hook, after_write, and detect hooks. No I/O. Python standard library only.
"""
import drift_events
import harvest
import model

OUTDATED_DRIFT = "the drift went away or changed before the hook ran; nothing was run"
OUTDATED_WRITE = "a status harvest wrote changed before this hook ran; nothing was run"


def hook_due(rid, subject_url, hook):
    return {"key": f"hook_due:{rid}", "kind": "hook_due", "action": "run", "run": rid, "subject": subject_url,
            "hook": {"name": hook.name, "when": hook.when, "skill": hook.skill, "args": hook.args, "then": hook.then}}


def after_write_events(cfg, found, fixes, records, read_at):
    """One hook_due for each after_write hook with the writes of this run whose kind it names: the writes whose
    set_status returned ok. Only this run tells them: a later run cannot tell harvest's write from a person's same
    edit, so a run that dies before pending.json tells nothing for its writes, and none is told twice. The run is
    not in decisions.json until the agent starts it (ledger.py hook-start)."""
    drifts = {d.key: d for d in found["drifts"]}
    written = sorted(k for k, rec in records.items() if not rec.get("not_fixed"))
    events = []
    for hook in (h for h in cfg.hooks.values() if h.when == harvest.AFTER_WRITE):
        keys = [k for k in written if drifts[k].kind in hook.kinds]
        if not keys:
            continue
        ev = hook_due(harvest.hook_run_id(hook.name, read_at), drift_events.subject(found, drifts[keys[0]]), hook)
        ev["writes"] = [dict(drift_events.drift_view(found, drifts[k]),
                             **{"from": fixes[k].status, "to": fixes[k].set_to, "cause": fixes[k].cause}) for k in keys]
        ev["written_at"] = records[keys[0]]["at"]
        events.append(ev)
    return events


def written_tickets(decisions, observed):
    """The ticket ids of the writes that answered runs not yet told carry (hook_events judges them)."""
    told = observed.get("hooks") or {}
    return {w["ticket"]["id"] for rid, run in (decisions.get("hooks") or {}).items()
            if "writes" in run and rid not in told and harvest.hook_phase(run) == harvest.ANSWERED
            for w in run["writes"]}


def writes_hold(found, writes):
    """Whether every written ticket still shows the status harvest wrote. The run reads each one the scope view left
    out (written_tickets), so a ticket that left the view is judged too; a deleted one does not hold."""
    tickets = found["tickets"]
    return all(tickets.get(w["ticket"]["id"]) and not tickets[w["ticket"]["id"]].missing
               and tickets[w["ticket"]["id"]].status == w["to"] for w in writes)


def hook_events(cfg, decisions, observed, found, occurrences):
    """(events, told): what to tell about the hook runs the owner answered (ledger.py answer), and observed.json's
    `hooks`, {run: {"told": "due" | "outdated"}}, kept while the run is in decisions.json.

    A run is judged once, while it is answered and not yet told:
    - an answer run is due while its drift is there in the occurrence it was answered on; else it is outdated.
      On a short read of the scope view, a run whose drift this run did not find waits for a run that reads it all:
      an unread ticket hides drifts of every field (model.detect skips the tickets it did not get).
    - an after_hook run is due once its parent is done with ok (ledger.py refuses it otherwise), with the drift view
      the parent's hook_due event had (the parent's `view`, which ledger.py hook-start copies from processing.json).
      One whose chain began at an after_write run carries that run's `writes` instead, and is due only while every
      written ticket shows the status harvest wrote (writes_hold).
    - a run whose hook left the config is outdated.
    Each event carries the run's `subject`, the link of the case's Orca item.
    A due run the agent started (ledger.py hook-start) is never told again: an agent that dies in the skill leaves
    processing.json, whose events a later run reports again, and hook-start then says resume."""
    runs = decisions.get("hooks") or {}
    told = {r: v for r, v in (observed.get("hooks") or {}).items() if r in runs}
    drifts = {d.key: d for d in found["drifts"]}
    events = []
    for rid, run in sorted(runs.items()):
        if rid in told or harvest.hook_phase(run) != harvest.ANSWERED:
            continue
        hook = cfg.hooks.get(run["hook"])
        parent = runs.get(run.get("parent") or "")
        if "writes" in run:
            ok = writes_hold(found, run["writes"])
        elif parent is not None:
            view = parent.get("view") or {"key": run["drift"]}
            ok = bool((parent.get("result") or {}).get("ok"))
        else:
            if not found["complete"] and run["drift"] not in drifts:
                continue
            d = drifts.get(run["drift"])
            ok = d is not None and occurrences.get(d.key) == run["occurrence"]
            view = drift_events.drift_view(found, d) if ok else None
        if hook is None:
            reason = f"the hook {run['hook']} is no longer in the config; nothing was run"
        elif not ok:
            reason = OUTDATED_WRITE if "writes" in run else OUTDATED_DRIFT
        else:
            ev = hook_due(rid, run["subject"], hook)
            if "writes" in run:
                ev["writes"] = run["writes"]
            else:
                ev["drift"] = view
            ev["answer"] = {"at": run["at"], "note": run.get("note", "")}
            if parent is not None:
                ev["parent"] = {"run": run["parent"], "hook": parent["hook"], "result": parent.get("result")}
            events.append(ev)
            told[rid] = {"told": "due"}
            continue
        ev = {"key": f"hook_outdated:{rid}", "kind": "hook_outdated", "action": harvest.NOTIFY, "run": rid,
              "subject": run["subject"], "hook": {"name": run["hook"]}, "reason": reason}
        if "writes" in run:
            ev["writes"] = run["writes"]
        else:
            ev["drift_key"] = run["drift"]
        events.append(ev)
        told[rid] = {"told": "outdated"}
    return events, dict(sorted(told.items()))


DETECT_REMAINS = "the detect hook ended ok, and the drift is still there"


def detect_hooks(cfg, found, drift):
    """The detect hooks that run for this drift in place of telling the owner: those naming its kind, unless an AI
    link the owner has not confirmed ties one of its items."""
    links = found["links"]
    if any(links.get(k) and links[k].by == model.AI for k in drift.items):
        return []
    return [h for h in cfg.hooks.values() if h.when == harvest.DETECT and drift.kind in h.kinds]


def hook_rechecks(decisions, observed):
    """(ticket ids, run ids): the tickets a hook run that is done may have edited, and the runs not yet read for.
    last_edited_time is to the millisecond, but Notion can fold edits close together into one time (an edit's blocks
    were seen up to 6 s after the page's last_edited_time), so a skill's edit just after a person's may keep the time
    the cache holds. The first run after a hook is done reads the bodies again, whether the hook ended ok or not (a
    failed skill may have edited part way), and takes no cached URLs for them; observed.json's `reread` lists the runs
    read for, so later runs trust the cache again. The tickets of a run are those of its drift view (its ticket,
    its candidates, the tickets its links name) and of its writes."""
    done = set(observed.get("reread") or ())
    ids, runs = set(), set()
    for rid, run in (decisions.get("hooks") or {}).items():
        if harvest.hook_phase(run) != harvest.DONE or rid in done:
            continue
        view = run.get("view") or {}
        found = [(view.get("ticket") or {}).get("id")] + list(view.get("candidates") or ())
        found += [link.get("ticket") for link in (view.get("links") or {}).values()]
        found += [w["ticket"]["id"] for w in run.get("writes") or ()]
        ids |= {harvest.normalize_ticket_id(i) for i in found if i}
        runs.add(rid)
    return ids, runs


def detect_events(cfg, found, new_keys, occurrences, decisions, observed, new_observed, read_at):
    """(events, told): what to tell about the detect hooks, and observed.json's `detect`, {run: "due" | "remains"},
    kept while the drift occurrence it was told for is in seen.json.

    A detect run is one hook on one occurrence of a drift (its key and occurrence), so it runs at most once:
    - a new drift that detect_hooks names is told as hook_due for each of them, in place of the drift event;
    - once the run is done with ok and the drift is still there, the drift is told once with `hook_run`. A run done
      without ok is told to the owner by the agent (skills/harvest/SKILL.md), and never runs again;
    - a drift that goes away and comes back is another occurrence, with its own run."""
    before = observed.get("detect") or {}
    runs = decisions.get("hooks") or {}
    drifts = {d.key: d for d in found["drifts"]}
    events, told = [], {}
    for key, occurrence in sorted(occurrences.items()):
        kind = key.split(":", 1)[0]
        for hook in (h for h in cfg.hooks.values() if h.when == harvest.DETECT and kind in h.kinds):
            rid = harvest.hook_run_id(hook.name, key, occurrence)
            mark, run, d = before.get(rid), runs.get(rid), drifts.get(key)
            if d is not None and hook in detect_hooks(cfg, found, d):
                if mark is None and run is None and key in new_keys:
                    ev = hook_due(rid, drift_events.subject(found, d), hook)
                    ev["drift"] = drift_events.drift_view(found, d)
                    ev["occurrence"] = occurrence
                    ev["told_at"] = read_at
                    events.append(ev)
                    mark = "due"
                elif mark is None and run is not None:
                    mark = "due"  # told by a run that died before observed.json; judged after its recheck
                elif mark == "due" and harvest.hook_phase(run or {}) == harvest.DONE and run["result"].get("ok"):
                    ev = drift_events.event(cfg, found, d, observed.get("ai_tried") or {})
                    ev.update(action=harvest.NOTIFY, reason=DETECT_REMAINS,
                              hook_run={"run": rid, "hook": hook.name, "result": run["result"]})
                    events.append(ev)
                    mark = "remains"
            if mark:
                told[rid] = mark
    return events, told


def adopt_told_detects(cfg, previous, saved_at, told, decisions):
    """`previous` with the drift of each detect run a run that died after pending.json and before seen.json told:
    a detect hook_due still waiting in `told` (pending.json or a stale processing.json), or a detect run the agent
    already recorded in decisions.json. Such a drift is missing from seen.json, and the run that told it is the run
    that last wrote seen.json, whose DropGone left its new drifts out, or a later one (`told_at` >= `saved_at`, both
    its read_at). A drift told before that run is not: seen.json then held it, or that run found it gone, and it came
    back. The drift keeps the occurrence it was told with, so no run tells its hook again under another run id."""
    runs = [(ev["drift"]["key"], ev["occurrence"], ev["told_at"], ev["subject"]) for ev in told
            if ev.get("kind") == "hook_due" and (ev.get("hook") or {}).get("when") == harvest.DETECT]
    runs += [(run["drift"], run["occurrence"], run["told_at"], run["subject"])
             for run in (decisions.get("hooks") or {}).values()
             if getattr(cfg.hooks.get(run["hook"]), "when", "") == harvest.DETECT and "parent" not in run]
    out = dict(previous)
    for key, occurrence, told_at, subject_url in runs:
        kind = key.split(":", 1)[0]
        if key not in out and told_at >= saved_at and kind in cfg.actions:
            out[key] = {"occurrence": occurrence, "action": cfg.actions[kind], "subject": subject_url}
    return out
