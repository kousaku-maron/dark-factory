"""What the verification artifacts of moody-blues say about a PR, and which of their findings are left to handle.
Python standard library only.
"""
from __future__ import annotations

import dataclasses
import json
import os
import sys

import crazy_diamond  # noqa: F401  (puts orca/lib on sys.path)
from verification_artifacts import (
    SCHEMA_VERSION as VERIFIER_SCHEMA_VERSION, artifact_findings, finding_fingerprint, finding_label, finding_numbers,
    finding_texts, list_pr_artifacts, parse_iso_timestamp, said_about,
)
from verifier_log import BLOCKING, SUGGESTION, safe_path_part
from verifier_triage import FIXED, has_fix, newest_decisions, suppressed_verifier_fingerprints


@dataclasses.dataclass(frozen=True)
class VerifiedPr:
    """What the saved verifier artifacts say about one PR: its title, and the number and label of each finding."""
    title: str = ""
    numbers: dict = dataclasses.field(default_factory=dict)  # fingerprint -> number, as the verification-report has it
    labels: dict = dataclasses.field(default_factory=dict)   # (target_sha, fingerprint) and fingerprint -> label
    artifacts: tuple = ()                                    # newest first

    def label_of(self, fingerprint, target_sha):
        return self.labels.get((target_sha.lower(), fingerprint)) or self.labels.get(fingerprint)


def read_verified_pr(artifacts_dir, repo, pr_number):
    if not artifacts_dir:
        return VerifiedPr()
    try:
        artifacts = list_pr_artifacts(artifacts_dir, repo, pr_number)
    except OSError as e:
        print(f"warning: cannot read the verifier artifacts: {e}", file=sys.stderr)
        return VerifiedPr()
    titles = [a["pr_title"] for a in artifacts if isinstance(a.get("pr_title"), str) and a["pr_title"].strip()]
    numbers, said = finding_numbers(artifacts), said_about(artifacts)
    labels = {}
    for artifact in reversed(artifacts):  # the newest artifact gives the label of a bare fingerprint
        for finding in artifact_findings(artifact):
            fingerprint = finding_fingerprint(finding)
            label = {**finding_label(finding), "number": numbers[fingerprint],
                     "title": finding_texts(said[fingerprint])["title"]}
            if label["file"] or label["summary"]:
                labels[artifact["target_sha"].lower(), fingerprint] = labels[fingerprint] = label
    return VerifiedPr(titles[0] if titles else "", numbers, labels, tuple(artifacts))


def question_context(artifacts_dir, question, numbers):
    """What the reports say about a question from the verifier artifact it is about, as verification_text wants it.
    numbers are those of VerifiedPr."""
    found = (load_verifier_artifact(artifacts_dir, question["repo"], question["pr_number"], question["target_sha"])
             if artifacts_dir else None)
    data = found[1] if found else {}
    spec = data.get("spec") or {}
    return {
        "decisions": {d["id"]: d for d in spec.get("decisions") or []},
        "purpose": spec.get("purpose") or "",
        "production_impact": data.get("production_impact") or "",
        "findings": {fp: {**finding_label(f), "number": numbers.get(fp)}
                     for f in artifact_findings(data) for fp in [finding_fingerprint(f)]},
    }


def finding_detail(item):
    """One finding of a verifier artifact as a verifier event carries it."""
    line, failure_path = item.get("line"), item.get("failure_path")
    return {
        "fingerprint": finding_fingerprint(item),
        "file": item.get("file") if isinstance(item.get("file"), str) else "",
        "line": line if isinstance(line, int) and not isinstance(line, bool) else None,
        "summary": item.get("summary") if isinstance(item.get("summary"), str) else "",
        "failure_path": failure_path.strip() if isinstance(failure_path, str) else "",
    }


def artifact_name(repo, number, sha):
    owner, _, name = repo.partition("/")
    return f"{owner}__{name}__{number}__{sha}.json"


def load_verifier_artifact(artifacts_dir, repo, number, sha):
    """Reads the verifier artifact of that commit. Returns its (file name, JSON object), or None."""
    if "/" not in repo:
        return None
    owner, repo_name = repo.split("/", 1)
    if (not safe_path_part(owner) or not safe_path_part(repo_name)
            or not safe_path_part(sha)
            or isinstance(number, bool) or not isinstance(number, int) or number < 1):
        print(f"warning: skipping verifier artifact lookup with unsafe PR identifier: {repo}#{number}@{sha}",
              file=sys.stderr)
        return None
    filename = artifact_name(repo, number, sha)
    candidate = os.path.join(artifacts_dir, filename)
    if not os.path.lexists(candidate):
        return None
    base_real = os.path.realpath(artifacts_dir)
    cand_real = os.path.realpath(candidate)
    if os.path.commonpath([base_real, cand_real]) != base_real or os.path.dirname(cand_real) != base_real:
        print(f"warning: ignoring verifier artifact outside artifacts dir: {filename}", file=sys.stderr)
        return None
    if not os.path.isfile(cand_real):
        print(f"warning: ignoring non-file verifier artifact: {filename}", file=sys.stderr)
        return None
    try:
        with open(cand_real, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, UnicodeDecodeError, ValueError) as e:
        print(f"warning: ignoring invalid verifier artifact {filename}: {e}", file=sys.stderr)
        return None
    if not isinstance(data, dict):
        print(f"warning: ignoring verifier artifact {filename}: root must be an object", file=sys.stderr)
        return None
    schema_version = data.get("schema_version")
    if isinstance(schema_version, bool) or not isinstance(schema_version, int) or schema_version != VERIFIER_SCHEMA_VERSION:
        print(f"warning: ignoring verifier artifact {filename}: unsupported schema_version {schema_version!r}",
              file=sys.stderr)
        return None
    pr_number = data.get("pr_number")
    if (data.get("repo") != repo
            or isinstance(pr_number, bool) or not isinstance(pr_number, int) or pr_number != number
            or data.get("target_sha") != sha):
        print(f"warning: ignoring verifier artifact {filename}: repo/pr_number/target_sha mismatch",
              file=sys.stderr)
        return None
    verdict = data.get("verdict")
    if verdict not in ("pass", "fail"):
        print(f"warning: ignoring verifier artifact {filename}: unknown verdict {verdict!r}", file=sys.stderr)
        return None
    findings = data.get("findings")
    if not isinstance(findings, list):
        print(f"warning: ignoring verifier artifact {filename}: findings must be a list", file=sys.stderr)
        return None
    return filename, data


def read_verifier_artifact(artifacts_dir, repo, number, sha):
    """Reads the verifier artifact of that commit. Returns its (file name, verdict, blocking findings,
    suggestions), or None. A finding in it as both is only in blocking."""
    found = load_verifier_artifact(artifacts_dir, repo, number, sha)
    if found is None:
        return None
    filename, data = found
    verdict, findings = data["verdict"], data["findings"]
    details = [(item.get("severity"), finding_detail(item)) for item in findings if isinstance(item, dict)]
    blocking = [d for severity, d in details if verdict == "fail" and severity == BLOCKING and d["failure_path"]]
    proven = {d["fingerprint"] for d in blocking}
    suggestions = [d for severity, d in details if severity == SUGGESTION and d["fingerprint"] not in proven]
    return filename, verdict, blocking, suggestions


def finding_severity(artifacts_dir, repo, number, sha, fingerprint):
    """The severity the verifier artifact of that commit gives the finding, or None when it cannot tell."""
    found = read_verifier_artifact(artifacts_dir, repo, number, sha) if artifacts_dir else None
    if found is None:
        return None
    _, _, blocking, suggestions = found
    wanted = fingerprint.strip().lower()
    for severity, findings in ((BLOCKING, blocking), (SUGGESTION, suggestions)):
        if any(f["fingerprint"] == wanted for f in findings):
            return severity
    return None


def closed_by_worker(questions, repo, number):
    """{fingerprint: the question} of the findings nobody decided on since a worker closed the question about them.
    questions are what verifier_questions.fold returns."""
    return {fp: q for q in questions if (q["repo"], q["pr_number"]) == (repo, number)
            and q["answer"] and q["answer"]["actor"] == "worker" for fp in q["undecided"]}


def _found_again(artifacts_dir, repo, number, sha, fixed, closed):
    """{fingerprint: fixed_before or asked_before} of the findings that the verification of that commit raises although it
    saw the fix, or is from after a worker closed the question. fixed is {fingerprint: the record that says it is fixed},
    and closed is that of closed_by_worker. Without an artifacts_dir there is no verification, and so nothing."""
    artifacts = list_pr_artifacts(artifacts_dir, repo, number) if artifacts_dir and (fixed or closed) else []
    artifact = next((a for a in artifacts if a["target_sha"] == sha), None)
    again = {}
    for fp in map(finding_fingerprint, artifact_findings(artifact)) if artifact else ():
        if fp in fixed and has_fix(artifact, fixed[fp], artifacts):
            again[fp] = {"fixed_before": {key: fixed[fp][key] for key in ("recorded_at", "commit_sha", "reason")}}
        elif fp in closed:
            question, answer = closed[fp], closed[fp]["answer"]
            if parse_iso_timestamp(artifact["created_at"]) >= parse_iso_timestamp(answer["recorded_at"]):
                again[fp] = {"asked_before": {"recorded_at": question["recorded_at"], "question": question["id"],
                                              "answer": answer["text"]}}
    return again


def left_to_handle(artifacts_dir, repo, number, sha, blocking, suggestions, triage_entries, questions):
    """The findings of that commit left after triage, (blocking, suggestions): blocking ones the owner did not decline or
    send to another PR, and suggestions with no decision yet, or found again after a fix or after a worker closed the
    question about them. Each one found again has fixed_before, what the record of the fix says, or asked_before, the
    question and why the worker closed it. questions are what verifier_questions.fold returns."""
    suppressed = suppressed_verifier_fingerprints(triage_entries)
    decided = {fp: e for (e_repo, e_number, fp), e in newest_decisions(triage_entries).items()
               if (e_repo, e_number) == (repo, number)}
    again = _found_again(artifacts_dir, repo, number, sha, {
        f["fingerprint"]: decided[f["fingerprint"]] for f in [*blocking, *suggestions]
        if f["fingerprint"] in decided and decided[f["fingerprint"]]["disposition"] == FIXED},
        closed_by_worker(questions, repo, number))

    def with_before(finding):
        return {**finding, **again.get(finding["fingerprint"], {})}

    return ([with_before(f) for f in blocking if (repo, number, f["fingerprint"]) not in suppressed],
            [with_before(f) for f in suggestions if f["fingerprint"] not in decided or f["fingerprint"] in again])


def load_verifier_artifacts(cfg, prs, triage_entries, questions):
    """Returns {pr.key: verifier event detail} for PRs whose head has findings left to handle."""
    if not cfg.verifier_artifacts_dir:
        return {}
    if not os.path.lexists(cfg.verifier_artifacts_dir):
        return {}
    if not os.path.isdir(cfg.verifier_artifacts_dir):
        print(f"warning: verifier_artifacts_dir is not a directory: {cfg.verifier_artifacts_dir_rel}",
              file=sys.stderr)
        return {}
    details = {}
    for pr in prs:
        found = read_verifier_artifact(cfg.verifier_artifacts_dir, pr.repo, pr.number, pr.head_sha)
        if found is None:
            continue
        filename, verdict, blocking, suggestions = found
        blocking, suggestions = left_to_handle(cfg.verifier_artifacts_dir, pr.repo, pr.number, pr.head_sha, blocking,
                                               suggestions, triage_entries, questions)
        if blocking or suggestions:
            details[pr.key] = {
                "sha": pr.head_sha,
                "artifact": os.path.join(cfg.verifier_artifacts_dir_rel, filename),
                "verdict": verdict,
                "blocking": blocking,
                "suggestions": suggestions,
            }
    return details
