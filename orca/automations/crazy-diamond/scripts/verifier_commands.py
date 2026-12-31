"""The commands of state.py about verifier findings: recording what was decided about each, asking the owner, and
publishing the report. Python standard library only.
"""
from __future__ import annotations

import json
import os
import sys

import cli_args
import crazy_diamond
import decline_grounds
import follow_up_item
import outlook
import record_fields
import send_reports
import standing_triage
import state_files
import state_writer
import triage_report
import verification_text
import verifier_findings
import verifier_log
import verifier_questions
import verifier_triage
from report_to import GITHUB, NONE, NOTION
from verification_artifacts import finding_fingerprint, list_pr_artifacts

RECORD_TRIAGE_USAGE = (
    "usage: state.py record-triage --repo <OWNER/REPO> --pr <N> --target-sha <sha> "
    "--artifact <filename> --disposition <fixed|wontfix|false_positive|follow_up> "
    "--actor <worker|owner> --reason <text> [--detail <text>] [--commit-sha <sha>] [--grounds-file <json>] [--item <N>] "
    "(--fingerprint <hex> | --file <path> --summary <text> [--skill <name>])"
)
RECORD_ROUND_USAGE = ("usage: state.py record-round --repo <OWNER/REPO> --pr <N> --target-sha <sha> "
                      "--input-file <json> [--dry-run]")
NEEDS_YOU_USAGE = "usage: state.py needs-you --repo <OWNER/REPO> --pr <N> --comment-file <path>"
PUBLISH_TRIAGE_USAGE = "usage: state.py publish-triage --repo <OWNER/REPO> --pr <N>"
ANSWER_QUESTION_USAGE = ("usage: state.py answer-question --repo <OWNER/REPO> --pr <N> --question <id> "
                         "[--option <letter>] [--answer <text>] [--disposition <wontfix|false_positive|follow_up>] "
                         "[--item <N>] [--actor <worker|owner>]; at least one of --option and --answer, and only --answer "
                         "with --actor worker")


def parse_item_flag(opts):
    if ("--item" in opts) != (opts.get("--disposition") == verifier_triage.FOLLOW_UP):
        raise ValueError(f"--disposition {verifier_triage.FOLLOW_UP} and --item <N> only go together: the item is the open "
                         "Orca item that holds the work")
    if "--item" not in opts:
        return None
    if opts.get("--actor", verifier_questions.OWNER) != verifier_questions.OWNER:
        raise ValueError(f"--disposition {verifier_triage.FOLLOW_UP} needs --actor owner: only the owner can send a finding "
                         "to another PR, so ask with a question that has it as an option")
    return cli_args.parse_number_flag(opts, "--item")


def verifier_config(home):
    """(where the reports go, verifier_artifacts_dir), or (None, None) when the config cannot be read, so that nobody can say
    now."""
    try:
        cfg = crazy_diamond.load_config(home)
        return cfg.report_to.to, cfg.verifier_artifacts_dir
    except crazy_diamond.ConfigError as e:
        if os.path.exists(os.path.join(home, crazy_diamond.CONFIG_REL)):
            print(f"warning: the report goes nowhere until this config error is fixed: {e}", file=sys.stderr)
        return None, None


def read_logs(state):
    """(the lines of verifier-questions.jsonl, the triage entries)."""
    return (verifier_questions.read_log(state.verifier_questions),
            verifier_triage.read_log(state.verifier_triage))


def queue_page(report_to, writer, state, written, *, answers=False):
    """triage_report.queue_page, when the reports go to Notion, and also when report_to is None: send_reports.py looks at the
    config that is there when it runs."""
    if report_to in (None, NOTION):
        triage_report.queue_page(writer, state, written, answers=answers)


def emit_published(state, output, report_to, logs, written, verifier_artifacts_dir):
    """Publishes the report of the PR of written when the reports go to GitHub, and prints output with the result. When
    report_to is None, the next precheck that can read the config looks at the report again. Call it outside state.lock."""
    if report_to == NONE:
        return cli_args.emit(output)
    if report_to == GITHUB:
        lines, entries = logs
        error = triage_report.publish_verification_triage(
            entries, verifier_questions.fold(lines, entries), written, verifier_artifacts_dir)
        output["pr_artifact_published"] = error is None
        if error is not None:
            output["pr_artifact_error"] = error
    standing_triage.record_command_published(state, written["repo"], written["pr_number"])
    return cli_args.emit(output)


def record_triage(home, state, args, report_to, verifier_artifacts_dir):
    required = ("--repo", "--pr", "--target-sha", "--artifact", "--disposition", "--actor", "--reason")
    optional = ("--detail", "--commit-sha", "--grounds-file", "--item", "--fingerprint", "--skill", "--file", "--summary")
    try:
        opts = cli_args.parse_required_flags(args, required, optional, RECORD_TRIAGE_USAGE)
        if opts["--disposition"] == verifier_triage.NEEDS_HUMAN:
            raise ValueError(f"--disposition {verifier_triage.NEEDS_HUMAN} needs a question the owner can answer: "
                             f"use record-round with the finding in a question\n{RECORD_ROUND_USAGE}")
        if opts["--disposition"] in verifier_triage.AFTER_MERGE:
            raise ValueError(f"--disposition {opts['--disposition']} is only for a merged PR: use record-merged")
        too_long = record_fields.too_long(opts["--reason"], "--reason", "--detail")
        if too_long:
            raise ValueError(too_long)
        pr_number = cli_args.parse_number_flag(opts, "--pr")
        has_fp = "--fingerprint" in opts
        has_parts = any(flag in opts for flag in ("--skill", "--file", "--summary"))
        if has_fp and has_parts:
            raise ValueError(f"cannot mix --fingerprint with --skill/--file/--summary\n{RECORD_TRIAGE_USAGE}")
        if not has_fp and not has_parts:
            raise ValueError(f"specify --fingerprint or --file and --summary\n{RECORD_TRIAGE_USAGE}")
        if has_parts and ("--file" not in opts or "--summary" not in opts):
            raise ValueError(f"--file and --summary are required when --fingerprint is omitted\n{RECORD_TRIAGE_USAGE}")
        item_number = parse_item_flag(opts)
        grounds = None
        if "--grounds-file" in opts:
            with open(opts["--grounds-file"], encoding="utf-8") as f:
                grounds = json.load(f)
    except (OSError, ValueError) as e:
        return cli_args.usage_exit(str(e))

    if has_fp:
        fingerprint = opts["--fingerprint"]
    else:
        fingerprint = finding_fingerprint({
            "skill": opts.get("--skill") or "",
            "file": opts["--file"],
            "summary": opts["--summary"],
        })

    entry = {
        "schema_version": verifier_log.TRIAGE_SCHEMA_VERSION,
        "recorded_at": state_files.now_iso(),
        "repo": opts["--repo"],
        "pr_number": pr_number,
        "target_sha": opts["--target-sha"],
        "artifact": opts["--artifact"],
        "fingerprint": fingerprint,
        "severity": verifier_findings.finding_severity(
            verifier_artifacts_dir, opts["--repo"], pr_number, opts["--target-sha"], fingerprint),
        "disposition": opts["--disposition"],
        "actor": opts["--actor"],
        "reason": opts["--reason"],
        "commit_sha": opts.get("--commit-sha"),
        "detail": opts.get("--detail"),
    }
    try:
        entry["grounds"] = decline_grounds.parse_given(grounds, "--grounds-file", entry["disposition"], entry["actor"],
                                                       entry["reason"])
        if item_number:
            entry["item"] = follow_up_item.read_open_item(item_number, entry["repo"], pr_number, [fingerprint])
        with outlook.recording(home, state) as writer:
            recorded = verifier_triage.validate_entry(entry)
            # The owner's decision without a commit is an answer, also when they split the findings of a question.
            queue_page(report_to, writer, state, recorded,
                       answers=recorded["actor"] == "owner" and recorded["commit_sha"] is None)
            writer.append_triage([recorded])
            logs = read_logs(state) if report_to == GITHUB else None
    except record_fields.TriageError as e:
        return cli_args.usage_exit(f"invalid triage entry: {e}")

    return emit_published(state, recorded, report_to, logs, recorded, verifier_artifacts_dir)


def save_round(writer, state, report_to, asked, recorded, written):
    """Saves what plan_lines gave. written is the record whose commit gets the report, or None without records."""
    if written:
        queue_page(report_to, writer, state, written)
    # A run that dies in between leaves questions without records, which the next round asks again.
    if asked:
        writer.append_questions(asked)
    if recorded:
        writer.append_triage(recorded)


def record_round(home, state, args, report_to, verifier_artifacts_dir):
    dry_run = "--dry-run" in args
    try:
        opts = cli_args.parse_required_flags([a for a in args if a != "--dry-run"],
                                             ("--repo", "--pr", "--target-sha", "--input-file"), (), RECORD_ROUND_USAGE)
        repo, pr_number = cli_args.parse_repo_flag(opts["--repo"]), cli_args.parse_number_flag(opts, "--pr")
        with open(opts["--input-file"], encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError) as e:
        return cli_args.usage_exit(str(e))
    try:
        with state_writer.locked(state) if dry_run else outlook.recording(home, state) as writer:
            lines, entries = read_logs(state)
            asked, recorded = verifier_questions.plan_round(
                raw, verifier_artifacts_dir, repo, pr_number, opts["--target-sha"], lines, entries)
            # The report goes on the commit of a fix, when there is one.
            written = next((e for e in reversed(recorded) if e["disposition"] == "fixed"), recorded[-1] if recorded else None)
            if not dry_run:
                save_round(writer, state, report_to, asked, recorded, written)
    except record_fields.TriageError as e:
        return cli_args.usage_exit(f"invalid round, nothing was recorded: {e}")

    if dry_run:
        if asked:
            sys.stdout.write(verifier_questions.render_needs_you(verifier_artifacts_dir, repo, pr_number, asked))
        else:
            print("the round is valid and asks nothing", file=sys.stderr)
        return 0
    output = {"questions": [q["id"] for q in asked], "records": recorded,
              "numbers": verifier_findings.read_verified_pr(verifier_artifacts_dir, repo, pr_number).numbers}
    if not written:
        return cli_args.emit(output)
    return emit_published(state, output, report_to, (lines + asked, entries + recorded), written,
                          verifier_artifacts_dir)


def needs_you(state, args, verifier_artifacts_dir):
    try:
        opts = cli_args.parse_required_flags(args, ("--repo", "--pr", "--comment-file"), (), NEEDS_YOU_USAGE)
        repo, pr_number = cli_args.parse_repo_flag(opts["--repo"]), cli_args.parse_number_flag(opts, "--pr")
    except ValueError as e:
        return cli_args.usage_exit(str(e))
    questions = verifier_questions.open_questions(verifier_questions.fold(*read_logs(state)), repo, pr_number)
    if not questions:
        print(f"no question is open on {repo}#{pr_number}", file=sys.stderr)
        return 1
    comment = verifier_questions.render_needs_you(verifier_artifacts_dir, repo, pr_number, questions)
    path = opts["--comment-file"]
    try:
        state_writer.write_text(path, comment)
    except OSError as e:
        return cli_args.usage_exit(f"cannot write --comment-file: {e}")
    orca_args = ["--comment-file", path]
    for question in questions:
        orca_args += ["--ask", verification_text.ask_line(question)]
        for index in range(len(question["options"])):
            orca_args += ["--option", verification_text.option_label(question, index)]
        orca_args += ["--recommended", str(verification_text.recommended_index(question) + 1)]
    return cli_args.emit({"questions": [q["id"] for q in questions], "orca_args": orca_args})


def find_question(logs, repo, pr_number, qid):
    question = next((q for q in verifier_questions.fold(*logs)
                     if (q["repo"], q["pr_number"], q["id"]) == (repo, pr_number, qid)), None)
    if question is None:
        raise record_fields.TriageError(f"{repo}#{pr_number} has no question {qid}")
    return question


def answer_question(home, state, args, report_to, verifier_artifacts_dir):
    try:
        opts = cli_args.parse_required_flags(args, ("--repo", "--pr", "--question"),
                                             ("--option", "--answer", "--disposition", "--item", "--actor"), ANSWER_QUESTION_USAGE)
        repo, pr_number = cli_args.parse_repo_flag(opts["--repo"]), cli_args.parse_number_flag(opts, "--pr")
        letter, text = opts.get("--option"), opts.get("--answer")
        if letter is None and text is None:
            raise ValueError(ANSWER_QUESTION_USAGE)
        if text is not None and not text.strip():
            raise ValueError("--answer must not be empty")
        disposition = opts.get("--disposition")
        if disposition is not None and disposition not in verifier_triage.SUPPRESSING_DISPOSITIONS:
            raise ValueError(f"--disposition must be one of {', '.join(verifier_triage.SUPPRESSING_DISPOSITIONS)}, "
                             f"got {disposition!r}")
        item_number = parse_item_flag(opts)
        actor = opts.get("--actor", verifier_questions.OWNER)
        if actor not in (verifier_questions.OWNER, verifier_questions.WORKER):
            raise ValueError(f"--actor must be worker or owner, got {actor!r}")
        if actor == verifier_questions.WORKER and (text is None or letter is not None or disposition is not None):
            raise ValueError("--actor worker only closes a question whose subject is gone: it needs --answer, and "
                             "--option and --disposition are the owner's")
    except ValueError as e:
        return cli_args.usage_exit(str(e))
    try:
        item = None
        if item_number:
            with state_writer.locked(state):
                asked = find_question(read_logs(state), repo, pr_number, opts["--question"])
            item = follow_up_item.read_open_item(item_number, repo, pr_number, verifier_questions.question_findings(asked))
        with outlook.recording(home, state) as writer:
            lines, entries = read_logs(state)
            question = find_question((lines, entries), repo, pr_number, opts["--question"])
            if actor == verifier_questions.WORKER and question["owner_answered_at"]:
                raise record_fields.TriageError(f"the owner already answered {question['id']}")
            labels = [verification_text.option_label(question, i) for i in range(len(question["options"]))]
            letters = [label[0] for label in labels]
            option = letters.index(letter) if letter in letters else None
            if letter is not None and option is None:
                raise record_fields.TriageError(f"{question['id']} has no option {letter!r}: {'; '.join(labels)}")
            head = {"schema_version": verifier_log.TRIAGE_SCHEMA_VERSION, "recorded_at": state_files.now_iso(),
                    "repo": repo, "pr_number": pr_number}
            answered = {**head, "type": verifier_questions.ANSWERED_LINE, "id": question["id"], "option": option,
                        "text": text.strip() if text else None, "actor": actor}
            answer = "; ".join(([labels[option]] if option is not None else []) + ([text] if text else []))
            recorded = [verifier_triage.validate_entry({
                **head,
                "target_sha": question["target_sha"],
                "artifact": question["artifact"],
                "fingerprint": fingerprint,
                "severity": verifier_findings.finding_severity(verifier_artifacts_dir, repo, pr_number,
                                                               question["target_sha"], fingerprint),
                "disposition": disposition,
                "actor": "owner",
                "reason": " ".join(f"{question['id']}: {answer}".split()),
                "commit_sha": None,
                "item": item,
            }) for fingerprint in (verifier_questions.question_findings(question) if disposition else [])]
            queue_page(report_to, writer, state, question, answers=True)
            writer.append_questions([answered])
            if recorded:
                writer.append_triage(recorded)
    except record_fields.TriageError as e:
        return cli_args.usage_exit(f"invalid answer, nothing was recorded: {e}")
    return emit_published(
        state,
        {"question": question["id"], "option": option, "text": answered["text"], "actor": actor, "records": recorded},
        report_to, (lines + [answered], entries + recorded), question, verifier_artifacts_dir)


def publish_triage(home, state, args, report_to, verifier_artifacts_dir):
    try:
        opts = cli_args.parse_required_flags(args, ("--repo", "--pr"), (), PUBLISH_TRIAGE_USAGE)
        repo, pr_number = cli_args.parse_repo_flag(opts["--repo"]), cli_args.parse_number_flag(opts, "--pr")
    except ValueError as e:
        return cli_args.usage_exit(str(e))
    if report_to is None:
        cli_args.emit({"result": standing_triage.FAILED,
                       "why": "the config cannot be read, so nobody can say where the report goes"})
        return 1
    if report_to == NONE or not verifier_artifacts_dir:
        return cli_args.emit({"result": standing_triage.NOTHING,
                              "why": f"the config has report_to: {NONE}, or lacks verifier_artifacts_dir"})
    artifacts = list_pr_artifacts(verifier_artifacts_dir, repo, pr_number)
    if not artifacts:
        return cli_args.emit({"result": standing_triage.NOTHING, "why": f"no verifier artifact of {repo}#{pr_number} is saved"})
    sha = artifacts[0]["target_sha"]
    if report_to == NOTION:
        result, why = standing_triage.queue(state, verifier_artifacts_dir, repo, pr_number, sha, by_hand=True)
        if result == standing_triage.QUEUED:
            send_reports.start(home)
    else:
        result, why = standing_triage.publish(state, verifier_artifacts_dir, repo, pr_number, sha, seconds=60,
                                              ask_github=True)
    cli_args.emit({"result": result, "target_sha": sha, "why": why})
    return 1 if result in (standing_triage.FAILED, standing_triage.WAITING) else 0


def list_log(cmd, args, read):
    """Prints what read() returns as JSON, only for --repo and --pr when given."""
    try:
        opts = cli_args.parse_flag_values(args, ("--repo", "--pr"), f"usage: state.py {cmd} [--repo <OWNER/REPO>] [--pr <N>]")
        repo = cli_args.parse_repo_flag(opts["--repo"]) if "--repo" in opts else None
        pr_number = cli_args.parse_number_flag(opts, "--pr") if "--pr" in opts else None
    except ValueError as e:
        return cli_args.usage_exit(str(e))
    items = [item for item in read() if repo in (None, item["repo"]) and pr_number in (None, item["pr_number"])]
    print(json.dumps(items, ensure_ascii=False, indent=2))
    return 0
