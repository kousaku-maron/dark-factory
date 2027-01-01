#!/usr/bin/env python3
"""The state and immutable verification artifacts of moody-blues.

    state.py [--home DIR] next                                     starts the next PR of pending.json if a slot is free
                                                                   and machine_gate.py says that a worker may start;
                                                                   waits up to 90 seconds while another one has only
                                                                   just started
    state.py [--home DIR] started <pr key> --run R --dispatch D [--item N]
                                                                   records a running worker's dispatch and item; exit 1
                                                                   when run R is no longer the PR's worker, which must
                                                                   then change nothing
    state.py [--home DIR] done <pr key> --run R                    deletes the record of a worker that ended
    state.py [--home DIR] ack-stop <since> <item>                  the owner has been told about the stop.json with this
                                                                   since, on the Orca item with this number; exit 1
                                                                   when it is about another stop by now
    state.py [--home DIR] unreported-stop
    state.py [--home DIR] ack-columns <since> <item>               the owner has been told about the columns.json with this
                                                                   since, on that item; exit 1 when it is about other
                                                                   problems by now
    state.py [--home DIR] unreported-columns                       exit 0 when columns.json is not reported yet
    state.py [--home DIR] recheck-columns                          the owner says that the columns in Notion are right: the
                                                                   next precheck with a report to write has them looked
                                                                   at, and the owner is told again of what is still wrong
    state.py [--home DIR] ack-missing-skills <item>
    state.py [--home DIR] reminder-due                             exit 0 when the owner was told of stop.json,
                                                                   columns.json, missing_skills.json, or
                                                                   outlook_unreadable.json a day ago or more
    state.py [--home DIR] remind                                   then tells them again, on the same item
    state.py [--home DIR] ack-outlook-unreadable <item>            the owner has been told about outlook_unreadable.json,
                                                                   on that item; the PRs of pending.json are next
    state.py [--home DIR] blood-trial                              how often the Blood program decided as turns.decide,
                                                                   for each build of it, and where the cases are in
                                                                   which it did not
    state.py [--home DIR] show
    state.py [--home DIR] write-original <OWNER/REPO> <PR_NUMBER> <SHA> <review> [--run R] [--input-file PATH]
                                                                   saves the JSON a review ended with, byte for byte;
                                                                   write-artifact needs it. Exit 1 as write-artifact,
                                                                   and 3 when it is saved already
    state.py [--home DIR] write-artifact [--run R] [--input-file PATH] [--review-mode MODE] [--previous-sha SHA]
                                                                   with a run that is no longer the PR's worker, exit 1
    state.py [--home DIR] list-artifacts [--repo OWNER/REPO] [--pr NUMBER]
    state.py [--home DIR] earlier-findings <OWNER/REPO> <PR_NUMBER>
    state.py [--home DIR] show-artifact <OWNER/REPO> <PR_NUMBER> <SHA>
"""
import json
import os
import sys

import artifact_fields
import artifact_input
import artifact_store
import blood_trial
import cli_args
import machine_gate
import moody_blues
import reminders
import state_files
import state_writer
import verification_artifacts
import worker_runs
import worker_turn
from report_to import GITHUB

USAGE = __doc__.split("\n\n", 1)[1]


def emit(data):
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


def running_count(workers):
    return sum(r["state"] == state_files.RUNNING for r in workers.values())


def to_start(pending, workers, artifacts_dir):
    """The PRs of pending.json that still need a worker, in its order."""
    return [pr for pr in pending["prs"]
            if (workers.get(pr["key"]) or {}).get("state") != state_files.RUNNING and not os.path.lexists(
                artifact_store.artifact_path(artifacts_dir, pr["repo"], pr["number"], pr["head_sha"]))]


def wait_for_turn(state, artifacts_dir):
    """When a PR may start. dark-factory gives it to no other run for 15 minutes."""
    pending, workers = state_files.read_json(state.pending), state_files.read_json(state.workers) or {}
    if pending is None or pending.get("missing_skills") or pending.get("outlook_unreadable"):
        return
    if to_start(pending, workers, artifacts_dir) and running_count(workers) < pending["max_parallel_workers"]:
        worker_turn.wait_for_turn(state.dir)


def next_worker(state, writer, artifacts_dir):
    """Marks the first PR of pending.json that still needs one running, and prints what its worker needs; exit 1 when
    there is none, no slot is free, or machine_gate.py says to wait."""
    pending = state_files.read_json(state.pending)
    if pending is None:
        print("nothing pending", file=sys.stderr)
        return 1
    if pending.get("missing_skills"):
        return emit(pending)
    if pending.get("outlook_unreadable"):
        return emit({"outlook_unreadable": pending["outlook_unreadable"]})
    workers = state_files.read_json(state.workers) or {}
    running, prs, why = running_count(workers), to_start(pending, workers, artifacts_dir), None
    if not prs:
        why = "every pending PR has a worker or an artifact"
    elif running >= pending["max_parallel_workers"]:
        why = f"all {running} worker slots are busy; {len(prs)} PRs wait for the next precheck"
    else:
        gate = machine_gate.ask_for_worker(machine_gate.START, state.dir, idle=not running)
        if not gate.start:
            why = f"{gate}; {len(prs)} PRs wait for the next precheck"
    if why:
        writer.write_pending(None)
        print(why, file=sys.stderr)
        return 1
    pr, pending["prs"] = prs[0], prs[1:]
    record = workers.get(pr["key"]) or {}
    failures = record.get("failures", 0) if record.get("head_sha") == pr["head_sha"] else 0
    run = worker_runs.new_run()
    workers[pr["key"]] = {
        "state": state_files.RUNNING, "run": run, "head_sha": pr["head_sha"], "base_sha": pr["base_sha"],
        "url": pr["url"], "item": None, "dispatch": None, "failures": failures, "started_at": state_files.now_iso()}
    writer.write_workers(workers)
    writer.write_pending(pending)
    return emit({**pr, "run": run, **{k: pending[k] for k in ("skills", "worker_model", "worker_start_args")
                                      if k in pending}})


def started(state, writer, key, run, dispatch, item):
    workers = state_files.read_json(state.workers) or {}
    record = workers.get(key) or {}
    if record.get("run") != run:
        print(f"run {run} is not the worker of {key} (state.py next starts one); change nothing", file=sys.stderr)
        return 1
    if record["dispatch"] not in (None, dispatch):
        print(f"run {run} of {key} is dispatch {record['dispatch']}; change nothing", file=sys.stderr)
        return 1
    record.update(dispatch=dispatch, item=item or record["item"])
    writer.write_workers(workers)
    return emit({"key": key, "item": record["item"], "dispatch": dispatch})


def done(state, writer, artifacts_dir, key, run):
    workers = state_files.read_json(state.workers) or {}
    record = workers.get(key) or {}
    if record.get("run") != run:
        print(f"run {run} is no longer the worker of {key}; nothing to delete", file=sys.stderr)
        return 1
    repo, number = key.rsplit("#", 1)
    verified = os.path.lexists(artifact_store.artifact_path(artifacts_dir, repo, int(number), record["head_sha"]))
    if verified:
        del workers[key]
    else:
        workers[key] = state_files.failed_record(record, state_files.utcnow())
    writer.write_workers(workers)
    return emit({"key": key, "item": record["item"], "head_sha": record["head_sha"], "verified": verified})


def parse_flags(args, required, optional, usage):
    """{flag: value} of args, or SystemExit(2)."""
    pairs = dict(zip(args[::2], args[1::2]))
    if (len(args) % 2 or len(pairs) != len(args) // 2 or not all(pairs.values())
            or not set(required) <= set(pairs) <= {*required, *optional}
            or not pairs.get("--item", "1").isdigit()):
        raise SystemExit(cli_args.usage_exit(usage))
    return pairs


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


def ack_missing_skills(state, writer, item):
    missing = state_files.read_json(state.missing_skills)
    if not missing:
        print("no missing skills to acknowledge")
        return 0
    writer.write_missing_skills(dict(missing, reported=True, told=reminders.told_on(item)))
    writer.write_pending(None)
    print(f"acknowledged missing skills for {missing.get('agent')}: {', '.join(missing.get('skills') or [])}")
    return 0


def ack_outlook_unreadable(state, writer, item):
    record, pending = state_files.read_json(state.outlook_unreadable), state_files.read_json(state.pending) or {}
    if record:
        writer.write_outlook_unreadable(dict(record, reported=True, told=reminders.told_on(item)))
    if pending.pop("outlook_unreadable", None):
        writer.write_pending(pending)
    print("acknowledged: outlook_unreadable.json" if record else "crazy-diamond's outlook.json can be read again")
    return 0


def tell_blood_trial(state):
    try:
        print(*blood_trial.report(state), sep="\n")
    except blood_trial.Unreadable as e:
        print(str(e), file=sys.stderr)
        return 1
    return 0


def record_of_run(state, run, repo, pr_number, sha):
    """The workers.json record of the worker that saves something for this head, or None, which it says, when run is not
    the worker of that head."""
    record = (state_files.read_json(state.workers) or {}).get(f"{repo}#{pr_number}") or {}
    if record.get("run") == run and record["head_sha"] == sha:
        return record
    print(f"run {run} is not the worker of this head; nothing was saved", file=sys.stderr)
    return None


def _refuse_constant(name):
    raise ValueError(f"{name} is no JSON")


def write_original(state, originals_dir, args):
    usage = "usage: state.py write-original <OWNER/REPO> <PR_NUMBER> <SHA> <review> [--run R] [--input-file PATH]"
    if len(args) < 4:
        return cli_args.usage_exit(usage)
    opts = parse_flags(args[4:], (), ("--run", "--input-file"), usage)
    repo, pr_raw, sha, review = args[:4]
    if not pr_raw.isdigit() or int(pr_raw) < 1:
        print(f"invalid pr_number: {pr_raw!r}", file=sys.stderr)
        return 1
    try:
        dest = artifact_store.original_path(originals_dir, repo, int(pr_raw), sha, review)
        if "--input-file" in opts:
            with open(opts["--input-file"], "rb") as f:
                data = f.read()
        else:
            data = sys.stdin.buffer.read()
        text = data.decode("utf-8")
        json.loads(text, parse_constant=_refuse_constant)
    except ValueError as e:
        print(f"invalid original JSON: {e}; give the JSON of the review alone, as the review ended with it",
              file=sys.stderr)
        return 1
    except (artifact_fields.ArtifactError, OSError) as e:
        print(str(e), file=sys.stderr)
        return 1
    try:
        with state_writer.locked(state) as writer:
            if "--run" in opts and record_of_run(state, opts["--run"], repo, int(pr_raw), sha) is None:
                return 1
            writer.write_original(dest, text)
    except artifact_fields.ArtifactExistsError as e:
        print(str(e), file=sys.stderr)
        return 3
    except OSError as e:
        print(str(e), file=sys.stderr)
        return 1
    return emit({"original": dest})


def write_artifact(state, artifacts_dir, originals_dir, args, report_to):
    usage = "usage: state.py write-artifact [--run R] [--input-file PATH] [--review-mode MODE] [--previous-sha SHA]"
    run = None
    input_file = None
    review_mode = None
    previous_sha = None
    i = 0
    while i < len(args):
        flag = args[i]
        if flag == "--run":
            if i + 1 >= len(args) or not args[i + 1] or run is not None:
                return cli_args.usage_exit(usage)
            run = args[i + 1]
            i += 2
        elif flag == "--input-file":
            if i + 1 >= len(args) or not args[i + 1] or input_file is not None:
                return cli_args.usage_exit(usage)
            input_file = args[i + 1]
            i += 2
        elif flag == "--review-mode":
            if i + 1 >= len(args) or review_mode is not None:
                return cli_args.usage_exit(usage)
            review_mode = args[i + 1]
            i += 2
        elif flag == "--previous-sha":
            if i + 1 >= len(args) or previous_sha is not None:
                return cli_args.usage_exit(usage)
            previous_sha = args[i + 1]
            i += 2
        else:
            return cli_args.usage_exit(usage)

    try:
        if input_file is not None:
            with open(input_file, encoding="utf-8") as f:
                text = f.read()
        else:
            text = sys.stdin.read()
    except OSError as e:
        print(f"cannot read artifact input: {e}", file=sys.stderr)
        return 1

    try:
        raw = json.loads(text)
    except ValueError as e:
        print(f"invalid artifact JSON: {e}", file=sys.stderr)
        return 1

    if isinstance(raw, dict):
        if review_mode is not None:
            raw["review_mode"] = review_mode
        if previous_sha is not None:
            raw["previous_sha"] = previous_sha

    base_sha = None
    try:
        with state_writer.locked(state) as writer:
            if run is not None and isinstance(raw, dict):
                record = record_of_run(state, run, raw.get("repo"), raw.get("pr_number"), raw.get("target_sha"))
                if record is None:
                    return 1
                base_sha = record["base_sha"]
            artifact = artifact_store.save_artifact(writer, state, artifacts_dir, originals_dir, raw, base_sha=base_sha,
                                                    report_to=report_to)
        on_github = report_to is not None and report_to.to == GITHUB
        return emit(artifact_store.publish_artifact(artifacts_dir, artifact) if on_github else artifact)
    except artifact_fields.ArtifactExistsError as e:
        print(str(e), file=sys.stderr)
        return 3
    except (artifact_fields.ArtifactError, OSError) as e:
        print(str(e), file=sys.stderr)
        return 1


def list_artifacts(artifacts_dir, args):
    repo_filter = None
    pr_filter = None
    i = 0
    while i < len(args):
        if args[i] == "--repo":
            if i + 1 >= len(args) or not args[i + 1]:
                return cli_args.usage_exit("usage: state.py list-artifacts [--repo OWNER/REPO] [--pr NUMBER]")
            repo_filter = args[i + 1]
            if not moody_blues.is_valid_repo(repo_filter):
                return cli_args.usage_exit(f"invalid --repo: {repo_filter!r}")
            i += 2
        elif args[i] == "--pr":
            if i + 1 >= len(args) or not args[i + 1].isdigit() or int(args[i + 1]) < 1:
                return cli_args.usage_exit("usage: state.py list-artifacts [--repo OWNER/REPO] [--pr NUMBER]")
            pr_filter = int(args[i + 1])
            i += 2
        else:
            return cli_args.usage_exit("usage: state.py list-artifacts [--repo OWNER/REPO] [--pr NUMBER]")

    items = []
    for name in verification_artifacts.list_artifact_files(artifacts_dir):
        path = os.path.join(artifacts_dir, name)
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            print(f"warning: ignoring artifact {name}: {e}", file=sys.stderr)
            continue
        if not isinstance(data, dict):
            continue
        if repo_filter is not None and data.get("repo") != repo_filter:
            continue
        if pr_filter is not None and data.get("pr_number") != pr_filter:
            continue
        items.append(data)
    return emit(items)


def earlier_findings(artifacts_dir, args):
    """What the next artifact of the PR has to account for: every finding so far, with the texts and decisions it keeps.
    A null text is one the next artifact must write, and null decisions are ones it may write."""
    if len(args) != 2 or not args[1].isdigit() or int(args[1]) < 1:
        return cli_args.usage_exit("usage: state.py earlier-findings <OWNER/REPO> <PR_NUMBER>")
    if not moody_blues.is_valid_repo(args[0]):
        return cli_args.usage_exit(f"invalid repo: {args[0]!r}")
    artifacts = verification_artifacts.list_pr_artifacts(artifacts_dir, args[0], int(args[1]))
    said = verification_artifacts.said_about(artifacts)
    items = []
    for found in verification_artifacts.earlier_findings(artifacts):
        status = verification_artifacts.last_status(said[found.fingerprint])
        items.append({
            "id": f"F{found.number}",
            "found_in": {key: found.found_in[key] for key in ("target_sha", "created_at")},
            **{key: found.finding.get(key) for key in ("skill", "severity", "file", "line", "summary", "failure_path")},
            **artifact_input.known_texts(said[found.fingerprint]),
            "decisions": artifact_input.known_decisions_of(said[found.fingerprint]),
            "last_status": status and {"target_sha": status[0]["target_sha"],
                                       **{key: status[1].get(key) for key in ("status", "checked_by", "status_note")}},
        })
    return emit(items)


def show_artifact(artifacts_dir, args):
    if len(args) != 3:
        return cli_args.usage_exit("usage: state.py show-artifact <OWNER/REPO> <PR_NUMBER> <SHA>")
    repo, pr_raw, sha = args
    if not pr_raw.isdigit() or int(pr_raw) < 1:
        print(f"invalid pr_number: {pr_raw!r}", file=sys.stderr)
        return 1
    pr_number = int(pr_raw)
    try:
        dest = artifact_store.artifact_path(artifacts_dir, repo, pr_number, sha)
    except artifact_fields.ArtifactError as e:
        print(str(e), file=sys.stderr)
        return 1
    try:
        with open(dest, encoding="utf-8") as f:
            sys.stdout.write(f.read())
    except FileNotFoundError:
        print(f"artifact not found: {os.path.basename(dest)}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"cannot read artifact: {e}", file=sys.stderr)
        return 1
    return 0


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
    state = state_files.State.from_dir(moody_blues.resolve_state_dir(home))
    artifacts_dir = moody_blues.resolve_artifacts_dir(home)
    originals_dir = os.path.join(home, moody_blues.ORIGINALS_DIR)

    if cmd == "next" and not args:
        wait_for_turn(state, artifacts_dir)
        with state_writer.locked(state) as writer:
            return next_worker(state, writer, artifacts_dir)
    if cmd == "started" and args:
        opts = parse_flags(args[1:], ("--run", "--dispatch"), ("--item",),
                           "usage: state.py started <pr key> --run <run> --dispatch <id> [--item <N>]")
        with state_writer.locked(state) as writer:
            return started(state, writer, args[0], opts["--run"], opts["--dispatch"], int(opts.get("--item", 0)))
    if cmd == "done" and args:
        opts = parse_flags(args[1:], ("--run",), (), "usage: state.py done <pr key> --run <run>")
        with state_writer.locked(state) as writer:
            return done(state, writer, artifacts_dir, args[0], opts["--run"])
    if cmd == "ack-stop" and len(args) == 2 and args[1].isdigit():
        with state_writer.locked(state) as writer:
            return ack_stop(state, writer, *args)
    if cmd == "unreported-stop" and not args:
        stop = state_files.read_json(state.stop)
        return 0 if stop and not stop.get("reported") else 1
    if cmd == "ack-columns" and len(args) == 2 and args[1].isdigit():
        with state_writer.locked(state) as writer:
            return ack_columns(state, writer, *args)
    if cmd == "unreported-columns" and not args:
        columns = state_files.read_json(state.columns)
        return 0 if columns and not columns["reported"] else 1
    if cmd == "recheck-columns" and not args:
        with state_writer.locked(state) as writer:
            writer.write_columns(None)
        print("the next precheck with a report to write has the columns looked at")
        return 0
    if cmd == "ack-missing-skills" and len(args) == 1 and args[0].isdigit():
        with state_writer.locked(state) as writer:
            return ack_missing_skills(state, writer, args[0])
    if cmd in ("reminder-due", "remind") and not args:
        told = reminders.Reminders(state, state_writer.locked, ("stop", "columns", "missing_skills", "outlook_unreadable"))
        return told.send() if cmd == "remind" else 0 if told.due() else 1
    if cmd == "ack-outlook-unreadable" and len(args) == 1 and args[0].isdigit():
        with state_writer.locked(state) as writer:
            return ack_outlook_unreadable(state, writer, args[0])
    if cmd == "blood-trial" and not args:
        return tell_blood_trial(state)
    if cmd == "show" and not args:
        return emit(
            {
                **{name: state_files.read_json(getattr(state, name)) for name in state_files.FILES},
                "artifacts": verification_artifacts.list_artifact_files(artifacts_dir),
            }
        )
    if cmd == "write-original":
        return write_original(state, originals_dir, args)
    if cmd == "write-artifact":
        return write_artifact(state, artifacts_dir, originals_dir, args, moody_blues.resolve_report_to(home))
    if cmd == "list-artifacts":
        return list_artifacts(artifacts_dir, args)
    if cmd == "earlier-findings":
        return earlier_findings(artifacts_dir, args)
    if cmd == "show-artifact":
        return show_artifact(artifacts_dir, args)
    return cli_args.usage_exit(USAGE)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
