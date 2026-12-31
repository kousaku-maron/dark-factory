"""The suggestions left on a merged PR, with only_suggestions: issue: the event that has a worker sort them, and the two
commands of state.py that the worker sorts them with. Those that are worth it become an issue each (suggestion_issues.py).
Python standard library only.
"""
from __future__ import annotations

import json
import os
import sys

import cli_args
import crazy_diamond
import decline_grounds
import github
import issue_text
import model
import outlook
import record_fields
import state_writer
import suggestion_issues
import verification_text
import verifier_commands
import verifier_findings
import verifier_questions
import verifier_triage
from record_fields import TriageError, as_object, too_long
from verification_artifacts import (
    earlier_findings, finding_label, finding_texts, list_pr_artifacts, parse_iso_timestamp, said_about, standing_findings,
)
from verifier_log import SUGGESTION
from verifier_triage import ALREADY_FIXED, ISSUE

WONTFIX = "wontfix"
# {disposition: (the keys a record needs, those it may have)}. parse_given says best what grounds are missing.
RECORD_KEYS = {
    ISSUE: (("fingerprint", "disposition", "issue"), ("detail",)),
    WONTFIX: (("fingerprint", "disposition", "reason"), ("grounds", "detail")),
    ALREADY_FIXED: (("fingerprint", "disposition", "reason"), ("detail",)),
}
INSTEAD = {
    "false_positive": f"; a wrong finding is a {WONTFIX} with {decline_grounds.NOT_WRONG} grounds",
    verifier_triage.FIXED: f"; no code changes after the merge, so it is {ISSUE}, or {ALREADY_FIXED} when main has the fix",
}
LEFT_USAGE = "usage: state.py left-suggestions --repo <OWNER/REPO> --pr <N>"
RECORD_USAGE = "usage: state.py record-merged --repo <OWNER/REPO> --pr <N> --input-file <json> [--dry-run]"


# ---------------------------------------------------------------- what is left

def wanted(cfg):
    return (cfg.only_suggestions == crazy_diamond.ISSUE and bool(cfg.verifier_artifacts_dir)
            and cfg.actions["verifier"] != crazy_diamond.IGNORE)


def left_over(artifacts, triage):
    """The EarlierFindings of the suggestions that are left at the commit of artifacts[0]. artifacts are those of one PR,
    newest first, and triage its records, oldest first."""
    if not artifacts:
        return []
    standing = set(standing_findings(artifacts[0], artifacts[1:]))
    said, newest = said_about(artifacts), {e["fingerprint"]: e for e in triage}
    return [e for e in earlier_findings(artifacts) if e.fingerprint in standing and e.finding.get("severity") == SUGGESTION
            and not _settled(newest.get(e.fingerprint), said[e.fingerprint], artifacts)]


def _settled(record, said, artifacts):
    """Whether the newest record of a finding settles it. One that says it is fixed does not, once a verification with the
    fix saw it again: that of the commit of the fix or of a later one, or without the former, one made after the record."""
    if record is None:
        return False
    if record["disposition"] != verifier_triage.FIXED:
        return record["disposition"] in (*verifier_triage.SUPPRESSING_DISPOSITIONS, *verifier_triage.AFTER_MERGE)
    fix = next((a for a in artifacts if a["target_sha"].lower().startswith(record["commit_sha"].lower())), None)
    since = parse_iso_timestamp(fix["created_at"] if fix else record["recorded_at"])
    return not any(parse_iso_timestamp(a["created_at"]) >= since and entry.get("status") != "not_checked"
                   for a, entry in said)


def _verified(cfg, repo, number, head_sha):
    """The artifacts of the PR from the one of the merged commit on, newest first. Without one, all of them: a suggestion
    of the last verified commit is not known to be gone."""
    if not cfg.verifier_artifacts_dir:
        return []
    artifacts = list_pr_artifacts(cfg.verifier_artifacts_dir, repo, number)
    at = next((i for i, a in enumerate(artifacts) if a["target_sha"].lower() == head_sha.lower()), 0)
    return artifacts[at:]


def _find_left(cfg, repo, number, head_sha, triage_entries):
    """(the artifacts that count, left_over of them) of the PR that was merged at head_sha."""
    artifacts = _verified(cfg, repo, number, head_sha)
    return artifacts, left_over(artifacts, _of_pr(triage_entries, repo, number))


def _of_pr(items, repo, number):
    return [item for item in items if (item["repo"], item["pr_number"]) == (repo, number)]


def events(cfg, merged_nodes, triage_entries):
    """One event for each merged PR (pr_search.MERGED_FIELDS) with a suggestion left."""
    out = []
    for node in merged_nodes if wanted(cfg) else ():
        pr = model.parse_pr(node)
        if model.is_excluded(cfg, pr):
            continue
        artifacts, left = _find_left(cfg, pr.repo, pr.number, pr.head_sha, triage_entries)
        if left:
            merge_sha = (node.get("mergeCommit") or {}).get("oid")
            out.append({"key": f"{pr.key}:merged", "kind": "verifier", "action": crazy_diamond.OPEN_ISSUES,
                        "pr": pr.to_dict(), "detail": {"sha": artifacts[0]["target_sha"], "merge_sha": merge_sha,
                                                       "suggestions": len(left)}})
    return out


# ---------------------------------------------------------------- the commands

def _merged_head(repo, number):
    """The head of the merged PR. Raises GhError when it is not merged, or GitHub does not say."""
    owner, name = map(json.dumps, repo.split("/", 1))
    pull = github.graphql(f"query {{\n  merged: repository(owner: {owner}, name: {name}) "
                          f"{{ pullRequest(number: {number}) {{ state headRefOid }} }}\n}}")["merged"]["pullRequest"]
    if pull["state"] != "MERGED":
        raise github.GhError("api", f"{repo}#{number} is {pull['state']}, not MERGED")
    return pull["headRefOid"]


def _open_question_of(questions):
    """{fingerprint: id of the open question that has it undecided}"""
    return {fp: q["id"] for q in questions for fp in q["undecided"]}


def _owner_answers(questions):
    """{fingerprint: the owner's answer to the newest question about it that the owner answered}. It holds whatever was
    recorded about the finding since: a finding that is left was not settled by that. questions are oldest first."""
    answers = {}
    for q in questions:
        answer = q["answer"]
        if not answer or answer["actor"] != verifier_questions.OWNER:
            continue
        option = answer["option"]
        said = {"question": q["id"], "ask": q["ask"],
                "option": None if option is None else verification_text.option_label(q, option),
                "spec_after": None if option is None else q["options"][option]["spec_after"], "text": answer["text"]}
        answers.update(dict.fromkeys(verifier_questions.question_findings(q), said))
    return answers


def _source(repo, number, artifact):
    sha = artifact["target_sha"]
    return {"repo": repo, "pr_number": number, "target_sha": sha,
            "artifact": verifier_findings.artifact_name(repo, number, sha)}


def left_suggestions(cfg, state, args):
    try:
        opts = cli_args.parse_required_flags(args, ("--repo", "--pr"), (), LEFT_USAGE)
        repo, number = cli_args.parse_repo_flag(opts["--repo"]), cli_args.parse_number_flag(opts, "--pr")
    except ValueError as e:
        return cli_args.usage_exit(str(e))
    try:
        head_sha = _merged_head(repo, number)
    except github.GhError as e:
        print(e.message, file=sys.stderr)
        return 1
    lines, entries = verifier_commands.read_logs(state)
    artifacts, left = _find_left(cfg, repo, number, head_sha, entries)
    if not artifacts:
        return cli_args.emit({"sha": None, "artifact": None, "suggestions": []})
    said = said_about(artifacts)
    questions = verifier_questions.fold(lines, entries)
    asked = _open_question_of(verifier_questions.open_questions(questions, repo, number))
    answers = _owner_answers(_of_pr(questions, repo, number))
    source = _source(repo, number, artifacts[0])
    suggestions = []
    for e in left:
        label, path = finding_label(e.finding), e.finding.get("failure_path")
        suggestions.append({
            "number": e.number, "fingerprint": e.fingerprint, "file": label["file"] or None, "line": label["line"],
            "summary": label["summary"] or None, "failure_path": path.strip() or None if isinstance(path, str) else None,
            **finding_texts(said[e.fingerprint]), "question": asked.get(e.fingerprint),
            "answer": answers.get(e.fingerprint)})
    return cli_args.emit({"sha": source["target_sha"],
                          "artifact": os.path.join(cfg.verifier_artifacts_dir_rel, source["artifact"]),
                          "suggestions": suggestions})


def _parse_record(raw, where, report_url):
    """One record of the input as plan_lines wants it, or TriageError with all its problems."""
    disposition = raw.get("disposition") if isinstance(raw, dict) else None
    if isinstance(raw, dict) and disposition not in tuple(RECORD_KEYS):
        instead = INSTEAD.get(disposition if isinstance(disposition, str) else None,
                              "; a finding the owner must decide goes in a question")
        raise TriageError(f"{where}.disposition: must be one of {', '.join(RECORD_KEYS)}, got {disposition!r}{instead}")
    as_object(raw, where, *RECORD_KEYS.get(disposition, ((), ())))
    record = {"fingerprint": verifier_questions.as_fingerprint(raw["fingerprint"], f"{where}.fingerprint"),
              "disposition": disposition, "reason": raw.get("reason"), "commit_sha": None, "detail": raw.get("detail")}
    problems = [too_long(raw.get("reason"), f"{where}.reason", "detail")]
    try:
        if disposition == ISSUE:
            record["issue"] = issue_text.compose(raw["issue"], f"{where}.issue", report_url)
            record["reason"] = record["issue"]["title"]
        record["grounds"] = decline_grounds.parse_given(raw.get("grounds"), f"{where}.grounds", disposition,
                                                        verifier_questions.WORKER, raw.get("reason"), after_merge=True)
    except TriageError as e:
        problems.append(str(e))
    if any(problems):
        raise TriageError("\n".join(filter(None, problems)))
    return record


def _plan(raw, cfg, repo, number, artifacts, left, lines, entries, report_url):
    """Checks a worker's whole round about the merged PR, and returns the lines to append to each log, (questions, triage
    entries), or raises TriageError."""
    questions, records = verifier_questions.parse_input(
        raw, lambda record, where: _parse_record(record, where, report_url))
    if not artifacts:
        raise TriageError(f"no valid verifier artifact of {repo}#{number} is saved")
    labels = {e.fingerprint: finding_label(e.finding) for e in left}
    newest = {e["fingerprint"]: e["disposition"] for e in _of_pr(entries, repo, number)}
    used = verifier_questions.used_findings(questions, records)
    not_left = [f"\n  {fp}: {f'already decided ({newest[fp]})' if fp in newest else 'no suggestion of this PR'}"
                for fp in dict.fromkeys(used) if fp not in labels]
    if not_left:
        raise TriageError(f"not left over, so state.py left-suggestions does not list it:{''.join(not_left)}")
    asked = _open_question_of(verifier_questions.open_questions(verifier_questions.fold(lines, entries), repo, number))
    verifier_questions.check_coverage(used, labels, [fp for fp in labels if fp not in asked], "a question or in records")
    return verifier_questions.plan_lines(questions, records, cfg.verifier_artifacts_dir, _source(repo, number, artifacts[0]),
                                         dict.fromkeys(labels, SUGGESTION), lines, entries)


def record_merged(home, cfg, state, args):
    dry_run = "--dry-run" in args
    try:
        opts = cli_args.parse_required_flags([a for a in args if a != "--dry-run"], ("--repo", "--pr", "--input-file"), (),
                                             RECORD_USAGE)
        repo, number = cli_args.parse_repo_flag(opts["--repo"]), cli_args.parse_number_flag(opts, "--pr")
        if repo not in cfg.repositories:
            raise ValueError(f"{repo} is not in repositories: {', '.join(cfg.repositories)}")
        with open(opts["--input-file"], encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError) as e:
        return cli_args.usage_exit(str(e))
    try:
        head_sha = _merged_head(repo, number)
    except github.GhError as e:
        print(f"nothing was recorded: {e.message}", file=sys.stderr)
        return 1
    try:
        with state_writer.locked(state) if dry_run else outlook.recording(home, state) as writer:
            lines, entries = verifier_commands.read_logs(state)
            artifacts, left = _find_left(cfg, repo, number, head_sha, entries)
            report_url = (suggestion_issues.report_url_of(cfg, state, repo, number, artifacts[0]["target_sha"])
                          if artifacts else None)
            asked, recorded = _plan(raw, cfg, repo, number, artifacts, left, lines, entries, report_url)
            written = recorded[-1] if recorded else None
            if not dry_run:
                verifier_commands.save_round(writer, state, cfg.report_to.to, asked, recorded, written)
    except record_fields.TriageError as e:
        return cli_args.usage_exit(f"invalid round, nothing was recorded: {e}")

    issues = [e for e in recorded if e["disposition"] == ISSUE]
    if dry_run:
        return _show(cfg, repo, number, asked, issues, report_url)
    output = {"questions": [q["id"] for q in asked], "records": recorded, "numbers": {e.fingerprint: e.number for e in left},
              **_deliver(cfg, state, f"{repo}#{number}", issues)}
    if not written:
        return cli_args.emit(output)
    return verifier_commands.emit_published(state, output, cfg.report_to.to, (lines + asked, entries + recorded), written,
                                            cfg.verifier_artifacts_dir)


def _show(cfg, repo, number, asked, issues, report_url):
    """What --dry-run prints: the text of the questions, and each issue as GitHub would get it."""
    if asked:
        sys.stdout.write(verifier_questions.render_needs_you(cfg.verifier_artifacts_dir, repo, number, asked))
    else:
        print("the round is valid and asks nothing", file=sys.stderr)
    for entry in issues:
        body = issue_text.post_body(repo, number, entry["fingerprint"], entry["issue"]["body"], report_url)
        print(f"\n# {entry['issue']['title']}\n\n{body}")
    return 0


def _deliver(cfg, state, pr_key, issues):
    """Opens the issues of these records, which are saved by now, so whatever fails is left to the next precheck."""
    busy = None
    if issues:
        try:
            suggestion_issues.deliver(cfg, state, only=pr_key)
        except state_writer.LockBusy as e:
            busy = str(e)
    saved = suggestion_issues.saved_issues(state)
    found = {e["fingerprint"]: saved.get(suggestion_issues.key_of(e), {}) for e in issues}
    return {"issues": {fp: entry["issue"] for fp, entry in found.items() if entry.get("issue")},
            "not_opened": {fp: entry.get("error") or busy or "the precheck opens it" for fp, entry in found.items()
                           if not entry.get("issue")}}
