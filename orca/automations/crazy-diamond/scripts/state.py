#!/usr/bin/env python3
"""The state of crazy-diamond, for the Automation agent. One worker per PR.

    state.py [--home DIR] claim                                   pending.json -> processing.json, printed; exit 1
                                                                  while there is a processing.json, which the
                                                                  precheck takes away when its agent is dead
    state.py [--home DIR] route <event key>                       says where a claimed event goes: to the owner, the
                                                                  PR's running worker, or the PR's queued record,
                                                                  where it is then. "wait": the PR's worker is only
                                                                  just starting, so nobody can be told yet. The event
                                                                  stays open: route it again
    state.py [--home DIR] ack-event <event key> [--item <N> --question <text>]
                                                                  the owner or the running worker that route named has
                                                                  been told about the event; without it, the event of a
                                                                  run that died goes to the next one. Exit 1 when the
                                                                  worker's record is gone by now: route it again.
                                                                  A limit_reached or worker_lost event needs the item
                                                                  and the --ask text of its question, of which
                                                                  `remind` reminds the owner until they answer
    state.py [--home DIR] next [--agent ID]                        starts the oldest queued PR that may start, if a
                                                                  slot is free and machine_gate.py says that a worker
                                                                  may start; waits up to 90 seconds while another one
                                                                  has only just started; outlook.py says which PR may,
                                                                  and chosen.json, when there is one, which of them does
    state.py [--home DIR] started <pr key> --run R --dispatch D [--item N]
                                                                  records a running worker's dispatch and item;
                                                                  exit 1 when run R is no longer the PR's worker,
                                                                  which must then change nothing
    state.py [--home DIR] done <pr key> [--run R] [--head-sha <sha>]
                                                                  records worker outcome, deletes record, frees slot;
                                                                  with --run, only when R is still the PR's worker,
                                                                  and without --head-sha the worker ended without
                                                                  a report, so the next precheck queues its PR again
    state.py [--home DIR] done <pr key> --run R --head-sha <sha> --moved
                                                                  the worker stopped because someone else pushed to
                                                                  the PR's head branch: the next precheck queues the
                                                                  PR again with the changes still there ("retry":
                                                                  true); the third in a row deletes the record, for
                                                                  the owner to hear of ("retry": false)
    state.py [--home DIR] asked <pr key> --item <N> --head-sha <sha>
                                                                  the owner was asked on this item, about this head of
                                                                  the PR, something that neither needs-you nor
                                                                  replies.py ask printed: until `answered`, a new
                                                                  commit, or the end of the PR, jobs.py says that the
                                                                  PR waits for the owner
    state.py [--home DIR] answered <item>                         no question on the item that the agent wrote waits for
                                                                  the owner any more, also when they answered in words
                                                                  of their own: ends what `asked` noted, and `remind`
                                                                  leaves those questions
    state.py [--home DIR] reset-rounds <pr key> [--bucket <bucket>]
                                                                  resets all round counts or one bucket for the PR
    state.py [--home DIR] record-triage --repo <OWNER/REPO> --pr <N> --target-sha <sha>
                                        --artifact <filename> --disposition <d> --actor <a>
                                        --reason <text> [--detail <text>] [--commit-sha <sha>]
                                        [--grounds-file <json>] [--item <N>]
                                        (--fingerprint <hex> | --file <path> --summary <text> [--skill <name>])
                                                                  appends one verifier triage entry, with the
                                                                  severity the artifact gives the finding;
                                                                  a worker's wontfix needs --grounds-file, the
                                                                  "grounds" of a record of record-round, and
                                                                  follow_up needs --item, the open Orca item that
                                                                  names the finding and holds its work
    state.py [--home DIR] list-triage [--repo <OWNER/REPO>] [--pr <N>]
                                                                  lists valid verifier triage entries
    state.py [--home DIR] record-round --repo <OWNER/REPO> --pr <N> --target-sha <sha> --input-file <json>
                                       [--dry-run]                records all a worker decided about one
                                                                  verifier artifact: {"questions": [...],
                                                                  "records": [...], "not_landed": [...]}; --dry-run
                                                                  only checks it and prints the questions
    state.py [--home DIR] left-suggestions --repo <OWNER/REPO> --pr <N>
                                                                  prints the suggestions that nobody decided on a
                                                                  merged PR: {"sha", "artifact", "suggestions":
                                                                  [...]}, each with the open "question" that has it;
                                                                  exit 1 when the PR is not merged or gh cannot tell
    state.py [--home DIR] record-merged --repo <OWNER/REPO> --pr <N> --input-file <json> [--dry-run]
                                                                  records all a worker decided about them,
                                                                  {"questions": [...], "records": [...]}, opens the
                                                                  issues, and prints "issues" and "not_opened", which
                                                                  a later precheck opens; exit 1 as above; --dry-run
                                                                  only checks it and prints the questions and issues
    state.py [--home DIR] needs-you --repo <OWNER/REPO> --pr <N> --comment-file <path>
                                                                  writes the open questions of the PR to the path and
                                                                  prints the arguments of their orca bot item set;
                                                                  exit 1 when none is open
    state.py [--home DIR] answer-question --repo <OWNER/REPO> --pr <N> --question <id> [--option <letter>]
                                          [--answer <text>]
                                          [--disposition <wontfix|false_positive|follow_up>] [--item <N>]
                                          [--actor <worker|owner>]
                                                                  records the owner's answer, and with --disposition
                                                                  that decision for every finding of the question;
                                                                  follow_up sends them to another PR and needs
                                                                  --item, as in record-triage;
                                                                  --actor worker --answer <text> closes a question
                                                                  whose subject is gone
    state.py [--home DIR] list-questions [--repo <OWNER/REPO>] [--pr <N>]
                                                                  lists the questions with their answer and state
    state.py [--home DIR] publish-triage --repo <OWNER/REPO> --pr <N>
                                                                  publishes the report on the PR's newest verified
                                                                  commit when it has past findings, or findings
                                                                  that wait for no worker; safe to run again. With
                                                                  report_to: notion, a process it does not wait for
                                                                  writes the page
    state.py [--home DIR] hold <OWNER/REPO> <target> --for <n>m|h|d
                                                                  no worker starts on matching PRs until then;
                                                                  target is a PR number or a head branch glob;
                                                                  exit 3 when a worker already runs on one
    state.py [--home DIR] release <OWNER/REPO> <target>           deletes that hold
    state.py [--home DIR] wait-checks --repo <OWNER/REPO> --pr <N>
                                                                  waits up to 9 minutes for the PR's CI, without the
                                                                  statuses Automations write, and prints {"result",
                                                                  "checks"}: exit 0 passed, or none when the PR has
                                                                  no check after a minute; 1 failed, with those
                                                                  checks; 8 running, so run it again; 12 when gh
                                                                  cannot tell
    state.py [--home DIR] finish <generated_at>                   deletes the processing.json that claim printed with
                                                                  this generated_at; exit 1 when it is another
                                                                  claim's, or an event in it is still open
    state.py [--home DIR] ack-stop <since> <item>                 the owner has been told about the stop.json with
                                                                  this since, on the Orca item with this number; exit
                                                                  1 when it is about another stop by now
    state.py [--home DIR] unreported-stop                         exit 0 when stop.json is not reported yet
    state.py [--home DIR] ack-columns <since> <item>              the owner has been told about the columns.json with
                                                                  this since, on that item; exit 1 when it is about
                                                                  other problems by now
    state.py [--home DIR] unreported-columns                      exit 0 when columns.json is not reported yet
    state.py [--home DIR] reminder-due                            exit 0 when the owner was told a day ago or more of
                                                                  stop.json, columns.json, or a question without an
                                                                  answer
    state.py [--home DIR] remind                                  then tells them again, on the same item
    state.py [--home DIR] recheck-columns                         the owner says that the columns in Notion are right:
                                                                  the next precheck with a report to write has them
                                                                  looked at, and the owner is told again of what is
                                                                  still wrong
    state.py [--home DIR] show
"""
import datetime
import json
import os
import re
import sys

import asked_prs
import ci_wait
import cli_args
import crazy_diamond
import github
import machine_gate
import merged_suggestions
import orca_items
import outlook
import owner_questions
import pr_holds
import reminders
import reply_leftovers
import round_counts
import state_files
import state_writer
import verifier_commands
import verifier_questions
import verifier_triage
import worker_queue
import worker_runs
import worker_turn

USAGE = __doc__.split("\n\n", 1)[1]
DURATION_UNITS = {"m": "minutes", "h": "hours", "d": "days"}


def claim(state):
    with state_writer.locked(state) as writer:
        if not os.path.exists(state.pending):
            print("nothing pending", file=sys.stderr)
            return 1
        if os.path.exists(state.processing):
            print("processing.json holds the events of another claim; nothing was claimed", file=sys.stderr)
            return 1
        writer.claim_pending()
        with open(state.processing, encoding="utf-8") as f:
            claimed = f.read()
    sys.stdout.write(claimed)
    return 0


def read_holds(state):
    return (state_files.read_json(state.holds) or {}).get("holds") or {}


def read_rounds(state):
    return (state_files.read_json(state.rounds) or {}).get("prs") or {}


def claimed_event(state, key):
    """(processing.json, its event with this key), or (None, None), which it prints."""
    processing = state_files.read_json(state.processing) or {}
    ev = next((e for e in processing.get("events", []) if e["key"] == key), None)
    if ev is None:
        print(f"{key} is not an event in processing.json", file=sys.stderr)
        return None, None
    return processing, ev


def mark_routed(processing, key):
    """Ends every copy of the event: a claim can hold it twice, from two prechecks."""
    for ev in processing["events"]:
        if ev["key"] == key:
            ev["routed"] = True


def route(state, writer, key):
    """Prints where one claimed event goes. One that the agent has to tell someone about stays open until ack_event, so
    that the precheck gives it to the next run when this one dies first."""
    processing, ev = claimed_event(state, key)
    if ev is None:
        return 1
    answer = destination(state, writer, {k: v for k, v in ev.items() if k != "routed"})
    if answer["to"] in ("queue", "none"):
        mark_routed(processing, key)
    writer.write_processing(processing)  # in any case: its age says that the agent works
    return cli_args.emit(answer)


def destination(state, writer, ev):
    """Where one event goes. One that starts a worker is in the PR's record from here on."""
    if ev["kind"] == "hold_expired":
        return {"to": "owner" if expired_hold(state, ev) else "none", "event": ev}  # none: released, renewed, or told
    if ev["kind"] == reply_leftovers.KIND:
        untold = reply_leftovers.untold(state_files.read_json(state.reply_notices, {}), ev)
        return {"to": "owner", "event": untold} if untold else {"to": "none", "event": ev}
    if ev["action"] == crazy_diamond.NOTIFY:
        return {"to": "owner", "event": ev}
    workers = state_files.read_json(state.workers, {}) or {}
    pr = ev["pr"]
    record = workers.get(pr["key"])
    if record and record["state"] == worker_queue.RUNNING and record["dispatch"] is None:
        # Its worker gets the events `next` printed, and nobody can hand it another one before it has a dispatch.
        return {"to": "queue" if worker_queue.has_event(record, ev) else "wait", "key": pr["key"]}
    record = worker_queue.add_event(workers, ev, state_files.now_iso())
    writer.write_workers(workers)
    owner_questions.of(state).prune(writer)
    if record["state"] == worker_queue.RUNNING:
        return {"to": "worker", "dispatch": record["dispatch"], "item": record["item"], "event": ev}
    return {"to": "queue", "key": pr["key"]}


def expired_hold(state, ev):
    """The id of the hold in holds.json that this hold_expired event is about, or None."""
    hid = pr_holds.hold_id(ev["hold"]["repo"], ev["hold"]["target"])
    return hid if (read_holds(state).get(hid) or {}).get("until") == ev["hold"]["until"] else None


def asked_question(state, key, args):
    """The question that the owner was asked about this claimed event, or None for an event that asks none. Raises
    SystemExit when the arguments or the item do not have it."""
    usage = f"{key} needs --item <N> --question <the --ask text>, the question you asked about it"
    claimed = state_files.read_json(state.processing) or {"events": []}
    ev = next((e for e in claimed["events"] if e["key"] == key), None)
    if ev is None:
        return None  # ack_event says so
    try:
        if ev["kind"] not in owner_questions.KINDS:
            cli_args.parse_flag_values(args, (), "only a limit_reached or worker_lost event takes --item and --question")
            return None
        opts = cli_args.parse_required_flags(args, ("--item", "--question"), (), usage)
        item = cli_args.parse_number_flag(opts, "--item")
    except ValueError as e:
        raise SystemExit(cli_args.usage_exit(str(e))) from None
    try:
        return owner_questions.find(state, ev, item, opts["--question"])
    except (reminders.NotAsked, orca_items.OrcaError) as e:
        print(f"nothing was acknowledged: {e}", file=sys.stderr)
        raise SystemExit(1) from None


def ack_event(state, writer, key, question=None):
    """Ends one claimed event that the owner or the PR's running worker has been told about."""
    processing, ev = claimed_event(state, key)
    if ev is None:
        return 1
    if ev["kind"] == "hold_expired":
        hid = expired_hold(state, ev)
        if hid:
            writer.write_holds({"holds": {k: hold for k, hold in read_holds(state).items() if k != hid}})
    elif ev["kind"] == reply_leftovers.KIND:
        notices = state_files.read_json(state.reply_notices, {})
        reply_leftovers.tell(notices, ev)
        writer.write_reply_notices(notices)
    elif ev["action"] != crazy_diamond.NOTIFY:
        record = (state_files.read_json(state.workers, {}) or {}).get(ev["pr"]["key"])
        if record is None or not worker_queue.has_event(record, ev):
            print(f"{key} is with no worker of {ev['pr']['key']} any more; nothing was acknowledged, route it again",
                  file=sys.stderr)
            return 1
    if question:
        owner_questions.of(state).keep(writer, key, question)
    mark_routed(processing, key)
    writer.write_processing(processing)
    print(f"acknowledged: {key}")
    return 0


def read_quota_before_lock(cfg, home, agent):
    try:
        crazy_diamond.read_quota(cfg, home, agent)
    except crazy_diamond.ConfigError as e:
        print(e, file=sys.stderr)
        raise SystemExit(10) from None


def ready_prs(queue, chosen):
    """The PRs of Outlook.queue() that may start, oldest first. chosen: chosen.json, or None when there is none."""
    return [k for k, blocker in queue if blocker is None and (chosen is None or k in chosen["prs"])]


def wait_for_turn(cfg, state):
    """When a PR may start. dark-factory gives it to no other run for 15 minutes."""
    board = outlook.load(cfg, state, state_files.utcnow())
    if ready_prs(board.queue(), state_files.read_json(state.chosen)) and board.running() < cfg.max_parallel_workers:
        worker_turn.wait_for_turn(cfg.state_dir)


def next_worker(cfg, state, writer, home, agent=None):
    """Marks the oldest queued PR that may start running and prints its record, with the head and base the precheck
    last read; exit 1 when none is queued, no slot is free, no queued PR may start, or machine_gate.py says to wait. While
    there is a chosen.json, only the PRs in it may start, and each leaves it when it starts."""
    now = state_files.utcnow()
    board = outlook.load(cfg, state, now)
    workers, heads, queue = board.workers, board.heads, board.queue()
    writer.write_workers(workers)
    if not queue:
        print("no PR is queued", file=sys.stderr)
        return 1
    chosen = state_files.read_json(state.chosen)
    ready = ready_prs(queue, chosen)
    if not ready or board.running() >= cfg.max_parallel_workers:
        waits = {**board.waiting(), **{k: "ready: waits until dark-factory chooses it" for k, blocker in queue
                                       if blocker is None and k not in ready}}
        print("\n".join([f"{len(queue)} queued, none can start:"] + [f"  {k}: {why}" for k, why in waits.items()]),
              file=sys.stderr)
        return 1
    key = ready[0]
    event_kinds = tuple(e["kind"] for e in workers[key]["events"])
    try:
        worker_launch = crazy_diamond.resolve_worker_launch(cfg, home, event_kinds, agent=agent)
    except crazy_diamond.ConfigError as e:
        print(e, file=sys.stderr)
        raise SystemExit(10) from None
    gate = machine_gate.ask_for_worker(machine_gate.START, cfg.state_dir, idle=not board.running())
    if not gate.start:
        print(f"{len(queue)} queued, none can start: {gate}", file=sys.stderr)
        return 1
    head = heads.get(key) or {}
    first_ev_sha = ((workers[key].get("events") or [{}])[0].get("pr") or {}).get("head_sha")
    start_head_sha = head.get("head_sha") or first_ev_sha
    workers[key].update(state=worker_queue.RUNNING, run=worker_runs.new_run(), started_at=now.isoformat(),
                        start_head_sha=start_head_sha)
    if chosen is not None:
        # Before workers.json: after a crash in between, the PR waits to be chosen again.
        writer.write_chosen(dict(chosen, prs=[k for k in chosen["prs"] if k != key]))
    writer.write_workers(workers)
    return cli_args.emit(dict(workers[key], key=key,
                              **{k: head[k] for k in ("head_sha", "base_ref", "base_sha") if k in head},
                              **worker_launch))


def started(state, writer, key, run, dispatch, item):
    workers = state_files.read_json(state.workers, {}) or {}
    record = workers.get(key) or {}
    if record.get("run") != run:
        print(f"run {run} is not the worker of {key} (state.py next starts one); change nothing", file=sys.stderr)
        return 1
    if record["dispatch"] not in (None, dispatch):
        print(f"run {run} of {key} is dispatch {record['dispatch']}; change nothing", file=sys.stderr)
        return 1
    record.update(dispatch=dispatch, item=item or record["item"])
    writer.write_workers(workers)
    return cli_args.emit({"key": key, "item": record["item"], "dispatch": dispatch})


def done(cfg, state, writer, key, run=None, end_head_sha=None, moved=False):
    workers = state_files.read_json(state.workers, {}) or {}
    record = workers.get(key)
    if record is None:
        print(f"{key} has no worker record", file=sys.stderr)
        return 1
    if run is not None and record.get("run") != run:
        print(f"run {run} is no longer the worker of {key}; its record stays as it is", file=sys.stderr)
        return 1
    if moved and any(map(worker_queue.is_merged_event, record["events"])):
        print(f"{key} is merged, so nobody's push stops its worker; nothing was changed, run it without --moved", file=sys.stderr)
        return 1
    if run is not None and end_head_sha is None:
        workers[key] = worker_runs.without_report(record, state_files.utcnow())
        writer.write_workers(workers)
        return cli_args.emit({"key": key, "item": record.get("item"), "lost": True})
    result = {"key": key, "item": record.get("item")}
    if moved:
        now = state_files.utcnow()
        stops = [*record.get("moved", []),
                 {"dispatch": record["dispatch"], "at": now.isoformat(), "head_sha": end_head_sha}]
        result["retry"] = len(stops) < outlook.MAX_MOVED_STOPS
        if result["retry"]:
            workers[key] = dict(worker_queue.without_run(record, worker_queue.MOVED, now), moved=stops)
        else:
            result.update(moved=stops, kinds=sorted({e["kind"] for e in record["events"]}))
    if not result.get("retry"):
        del workers[key]
    buckets = round_counts.record_buckets(cfg.round_limits, record)
    start_head_sha = record.get("start_head_sha") or (
        ((record.get("events") or [{}])[0].get("pr") or {}).get("head_sha")
    )
    rounds_prs = read_rounds(state)
    rounds_prs[key] = round_counts.record_worker_completion(
        rounds_prs.get(key), start_head_sha, end_head_sha, buckets
    )
    writer.write_rounds({"prs": rounds_prs})
    writer.write_workers(workers)
    return cli_args.emit(result)


def reset_rounds(state, writer, pr_key, bucket=None):
    rounds_prs = read_rounds(state)
    updated = round_counts.reset_round_entry(rounds_prs.get(pr_key), bucket)
    rounds_prs[pr_key] = updated
    writer.write_rounds({"prs": rounds_prs})
    owner_questions.of(state).prune(writer)
    return cli_args.emit({"key": pr_key, "bucket": bucket or "all", "rounds": updated["rounds"]})


def hold_args(args):
    """(repo, target) from <OWNER/REPO> <target>, or None."""
    if not re.fullmatch(crazy_diamond.REPO_RE, args[0]):
        return None
    target = pr_holds.parse_target(args[1])
    return (args[0], target) if target else None


def hold(state, writer, repo, target, duration):
    now = state_files.utcnow()
    until = (now + duration).isoformat()
    hid = pr_holds.hold_id(repo, target)
    holds = read_holds(state)
    holds[hid] = {"repo": repo, "target": target, "until": until, "held_at": now.isoformat()}
    writer.write_holds({"holds": holds})
    workers = state_files.read_json(state.workers, {}) or {}
    running = [{"key": k, "item": r.get("item")} for k, r in sorted(workers.items())
               if r["state"] == worker_queue.RUNNING and pr_holds.hold_matches(holds[hid], *k.rsplit("#", 1),
                                                                                       r["head_ref"])]
    if running:
        print(f"held, but a worker already runs on {', '.join(r['key'] for r in running)}; "
              "wait for it to finish, then run hold again", file=sys.stderr)
        print(json.dumps({"held": hid, "until": until, "running": running}, ensure_ascii=False))
        return 3
    return cli_args.emit({"held": hid, "until": until})


def release(state, writer, repo, target):
    hid = pr_holds.hold_id(repo, target)
    holds = read_holds(state)
    existed = holds.pop(hid, None) is not None
    if existed:
        writer.write_holds({"holds": holds})
    return cli_args.emit({"released": hid, "existed": existed})


def finish(state, writer, generated_at):
    """An agent that touches processing.json no more for an hour counts as dead, and its events go to the next one. When
    it ends after all, processing.json is not its own."""
    processing = state_files.read_json(state.processing)
    if processing and processing.get("generated_at") != generated_at:
        print("processing.json holds the events of another claim; nothing was deleted", file=sys.stderr)
        return 1
    still_open = [e["key"] for e in (processing or {}).get("events", []) if not e.get("routed")]
    if still_open:
        print(f"nobody has these events yet: {', '.join(still_open)}; nothing was deleted, route them again", file=sys.stderr)
        return 1
    writer.write_processing(None)
    return 0


def ack_stop(state, writer, since, item):
    stop = state_files.read_json(state.stop)
    if not stop:
        print("no stop to acknowledge")
        return 0
    if stop.get("since") != since:
        print(f"stop.json is about another stop, since {stop.get('since')}: {stop.get('message')}; nothing was "
              "acknowledged", file=sys.stderr)
        return 1
    writer.write_stop(dict(stop, reported=True, told=reminders.told_on(item)))
    print(f"acknowledged: {stop.get('message')}")
    return 0


def ack_columns(state, writer, since, item):
    columns = state_files.read_json(state.columns)
    if not columns:
        print("no wrong columns to acknowledge")
        return 0
    if columns["since"] != since:
        print(f"columns.json is about other problems, since {columns['since']}: {' '.join(columns['problems'])}; nothing was "
              "acknowledged", file=sys.stderr)
        return 1
    writer.write_columns(dict(columns, reported=True, told=reminders.told_on(item)))
    print(f"acknowledged: {' '.join(columns['problems'])}")
    return 0


def wait_checks(args):
    usage = "usage: state.py wait-checks --repo <OWNER/REPO> --pr <N>"
    try:
        opts = cli_args.parse_required_flags(args, ("--repo", "--pr"), (), usage)
        repo, number = cli_args.parse_repo_flag(opts["--repo"]), cli_args.parse_number_flag(opts, "--pr")
    except ValueError as e:
        return cli_args.usage_exit(str(e))
    try:
        result, checks = ci_wait.wait(lambda: ci_wait.read_checks(repo, number))
    except github.GhError as e:
        print(e.message, file=sys.stderr)
        return 12
    cli_args.emit(ci_wait.report(result, checks))
    return ci_wait.EXIT_CODES[result]


def show(home, state):
    readers = {
        "verifier_triage": verifier_triage.read_log,
        "verifier_questions": lambda _: verifier_questions.fold(*verifier_commands.read_logs(state)),
    }
    data = {}
    for name in state_files.FILES:
        path = getattr(state, name)
        data[name] = readers.get(name, state_files.read_json)(path) if os.path.exists(path) else None
    try:
        data["waiting"] = outlook.load(crazy_diamond.load_config(home), state, state_files.utcnow()).waiting()
    except crazy_diamond.ConfigError as e:
        data["waiting"] = f"unknown: {e}"
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


def load_config(home):
    try:
        return crazy_diamond.load_config(home)
    except crazy_diamond.ConfigError as e:
        print(e, file=sys.stderr)
        raise SystemExit(10) from None


def main(argv):
    try:
        return run_command(argv)
    except state_writer.LockBusy as e:
        print(f"nothing was changed: {e}", file=sys.stderr)
        return 1


def run_command(argv):
    home, rest = cli_args.home_arg(argv)
    if not rest:
        return cli_args.usage_exit(USAGE)
    cmd, args = rest[0], rest[1:]
    if cmd == "next":
        agent, args = cli_args.agent_arg(args)
        if not args:
            cfg = load_config(home)
            state = state_files.State(cfg.state_dir)
            read_quota_before_lock(cfg, home, agent)
            wait_for_turn(cfg, state)
            with outlook.recording(home, state) as writer:
                return next_worker(cfg, state, writer, home, agent=agent)
    if cmd == "hold":
        target = hold_args(args) if len(args) == 4 and args[2] == "--for" else None
        duration = re.fullmatch(r"([0-9]+)([mhd])", args[3]) if target else None
        if not duration or int(duration.group(1)) < 1:
            return cli_args.usage_exit("usage: state.py hold <OWNER/REPO> <PR number or branch glob> "
                                       "--for <n>m|<n>h|<n>d (n >= 1)")
        cfg = load_config(home)
        if target[0] not in cfg.repositories:
            return cli_args.usage_exit(f"{target[0]} is not in repositories: {', '.join(cfg.repositories)}")
        state = state_files.State(cfg.state_dir)
        delta = datetime.timedelta(**{DURATION_UNITS[duration.group(2)]: int(duration.group(1))})
        with outlook.recording(home, state) as writer:
            return hold(state, writer, target[0], target[1], delta)
    if cmd == "wait-checks":
        return wait_checks(args)
    if cmd in ("left-suggestions", "record-merged"):
        cfg = load_config(home)
        state = state_files.State(cfg.state_dir)
        if cmd == "left-suggestions":
            return merged_suggestions.left_suggestions(cfg, state, args)
        return merged_suggestions.record_merged(home, cfg, state, args)
    state = state_files.State(crazy_diamond.resolve_state_dir(home))
    if cmd == "claim" and not args:
        return claim(state)
    if cmd == "route" and len(args) == 1:
        with outlook.recording(home, state) as writer:
            return route(state, writer, args[0])
    if cmd == "ack-event" and args:
        question = asked_question(state, args[0], args[1:])
        with outlook.recording(home, state) as writer:
            return ack_event(state, writer, args[0], question)
    if cmd == "started" and args:
        usage = "usage: state.py started <pr key> --run <run> --dispatch <id> [--item <N>]"
        try:
            opts = cli_args.parse_required_flags(args[1:], ("--run", "--dispatch"), ("--item",), usage)
            item = cli_args.parse_number_flag(opts, "--item") if "--item" in opts else None
        except ValueError as e:
            return cli_args.usage_exit(str(e))
        with state_writer.locked(state) as writer:
            return started(state, writer, args[0], opts["--run"], opts["--dispatch"], item)
    if cmd == "done":
        usage = "usage: state.py done <pr key> [--run <run>] [--head-sha <sha>] [--moved, with both of them]"
        try:
            if not args:
                raise ValueError(usage)
            moved = "--moved" in args[1:]
            opts = cli_args.parse_flag_values([a for a in args[1:] if a != "--moved"], ("--run", "--head-sha"), usage)
            if not all(value.strip() for value in opts.values()) or (moved and len(opts) < 2):
                raise ValueError(usage)
            head_sha = cli_args.parse_sha_flag(opts, "--head-sha") if "--head-sha" in opts else None
        except ValueError as e:
            return cli_args.usage_exit(str(e))
        cfg = load_config(home)
        state = state_files.State(cfg.state_dir)
        with outlook.recording(home, state) as writer:
            return done(cfg, state, writer, args[0], opts.get("--run"), head_sha, moved)
    if cmd == "asked":
        usage = "usage: state.py asked <OWNER/REPO#N> --item <N> --head-sha <sha>"
        try:
            if not args or not re.fullmatch(rf"{crazy_diamond.REPO_RE}#[0-9]+", args[0]):
                raise ValueError(usage)
            opts = cli_args.parse_required_flags(args[1:], ("--item", "--head-sha"), (), usage)
            item, head_sha = cli_args.parse_number_flag(opts, "--item"), cli_args.parse_sha_flag(opts, "--head-sha")
        except ValueError as e:
            return cli_args.usage_exit(str(e))
        with state_writer.locked(state) as writer:
            asked_prs.ask(state, writer, args[0], item, head_sha)
        return cli_args.emit({"key": args[0], "item": item, "head_sha": head_sha})
    if cmd == "answered" and len(args) == 1 and re.fullmatch(r"[1-9][0-9]*", args[0]):
        owner_questions.of(state).answered(args[0])  # takes the lock itself
        with state_writer.locked(state) as writer:
            return cli_args.emit({"item": int(args[0]), "answered": asked_prs.answer(state, writer, int(args[0]))})
    if cmd == "reset-rounds":
        if len(args) == 1:
            pr_key, bucket = args[0], None
        elif len(args) == 3 and args[1] == "--bucket":
            pr_key = args[0]
            bucket = round_counts.parse_bucket(args[2])
            if bucket is None:
                return cli_args.usage_exit(
                    "usage: state.py reset-rounds <OWNER/REPO#N> [--bucket <bucket>]; invalid bucket"
                )
        else:
            return cli_args.usage_exit("usage: state.py reset-rounds <OWNER/REPO#N> [--bucket <bucket>]")
        if not re.fullmatch(rf"{crazy_diamond.REPO_RE}#[0-9]+", pr_key):
            return cli_args.usage_exit("usage: state.py reset-rounds <OWNER/REPO#N> [--bucket <bucket>]")
        with outlook.recording(home, state) as writer:
            return reset_rounds(state, writer, pr_key, bucket=bucket)
    if cmd == "release" and len(args) == 2:
        target = hold_args(args)
        if not target:
            return cli_args.usage_exit("usage: state.py release <OWNER/REPO> <PR number or branch glob>")
        with outlook.recording(home, state) as writer:
            return release(state, writer, *target)
    if cmd == "finish" and len(args) == 1:
        with outlook.recording(home, state) as writer:
            return finish(state, writer, args[0])
    if cmd == "ack-stop" and len(args) == 2 and args[1].isdigit():
        with state_writer.locked(state) as writer:
            return ack_stop(state, writer, *args)
    if cmd == "ack-columns" and len(args) == 2 and args[1].isdigit():
        with state_writer.locked(state) as writer:
            return ack_columns(state, writer, *args)
    if cmd in ("reminder-due", "remind") and not args:
        told = owner_questions.of(state)
        return told.send() if cmd == "remind" else 0 if told.due() else 1
    if cmd == "recheck-columns" and not args:
        with state_writer.locked(state) as writer:
            writer.write_columns(None)
        print("the next precheck with a report to write has the columns looked at")
        return 0
    if cmd == "record-triage":
        return verifier_commands.record_triage(home, state, args, *verifier_commands.verifier_config(home))
    if cmd == "record-round":
        return verifier_commands.record_round(home, state, args, *verifier_commands.verifier_config(home))
    if cmd == "needs-you":
        return verifier_commands.needs_you(state, args, verifier_commands.verifier_config(home)[1])
    if cmd == "answer-question":
        return verifier_commands.answer_question(home, state, args, *verifier_commands.verifier_config(home))
    if cmd == "publish-triage":
        return verifier_commands.publish_triage(home, state, args, *verifier_commands.verifier_config(home))
    if cmd == "list-triage":
        return verifier_commands.list_log(cmd, args, lambda: verifier_triage.read_log(state.verifier_triage))
    if cmd == "list-questions":
        return verifier_commands.list_log(cmd, args, lambda: verifier_questions.fold(*verifier_commands.read_logs(state)))
    if cmd == "unreported-stop" and not args:
        stop = state_files.read_json(state.stop)
        return 0 if stop and not stop.get("reported") else 1
    if cmd == "unreported-columns" and not args:
        columns = state_files.read_json(state.columns)
        return 0 if columns and not columns["reported"] else 1
    if cmd == "show" and not args:
        return show(home, state)
    return cli_args.usage_exit(USAGE)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
