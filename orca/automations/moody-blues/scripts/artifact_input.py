"""Turns what a worker gives write-artifact into the artifact to save: what it inherits from the previous one, how its
findings relate to the earlier ones of the PR, and what it must not leave out. Python standard library only.
"""
from __future__ import annotations

import datetime
import os

from artifact_fields import (
    TEXT_LIMITS,
    ArtifactError,
    is_one_line,
    normalize_checked,
    normalize_spec,
    normalize_unchecked,
    require_list,
    require_object,
    require_text,
    short_line,
    short_line_or_null,
    validate_pr_number,
    validate_repo,
    validate_sha,
)
from moody_blues import REVIEWS, VALID_SKILLS
from reviews import SEVERITIES, ReviewError, load as load_review
from state_files import utcnow
from verification_artifacts import (
    CHECKED_BY,
    FINDING_TEXTS,
    PAST_STATUSES,
    SCHEMA_VERSION,
    SHA_RE,
    earlier_findings,
    finding_decisions,
    finding_fingerprint,
    finding_label,
    finding_numbers,
    finding_texts,
    list_pr_artifacts,
    parse_iso_timestamp,
    said_about,
)

REVIEW_MODES = ("full", "incremental")
VERDICTS = ("pass", "fail")
_MISSING = object()

_ARTIFACT_KEYS = {
    "schema_version",
    "repo",
    "pr_number",
    "pr_title",
    "target_sha",
    "created_at",
    "review_mode",
    "previous_sha",
    "skills_run",
    "verdict",
    "spec",
    "production_impact",
    "before_release",
    "checked",
    "unchecked",
    "findings",
    "past_findings",
}

_FINDING_KEYS = {
    "skill",
    "severity",
    "original_severity",
    "file",
    "line",
    "summary",
    "title",
    "situation",
    "impact",
    "cause",
    "proposed_fix",
    "failure_path",
    "decision_ids",
}
_PAST_FINDING_KEYS = {"id", "status", "checked_by", "status_note", *FINDING_TEXTS, "decision_ids"}


def validate_review_metadata(review_mode, previous_sha, target_sha=None):
    if review_mode is _MISSING and previous_sha is _MISSING:
        return {}
    if review_mode is _MISSING:
        if previous_sha is None:
            return {"previous_sha": None}
        raise ArtifactError("previous_sha: cannot be set without review_mode")
    if review_mode == "full":
        if previous_sha is not _MISSING and previous_sha is not None:
            raise ArtifactError(f"previous_sha: must be null for review_mode 'full', got {previous_sha!r}")
        return {"review_mode": "full", "previous_sha": None}
    if review_mode == "incremental":
        if not isinstance(previous_sha, str) or not SHA_RE.fullmatch(previous_sha):
            raise ArtifactError(
                f"previous_sha: must be 7-64 hex characters for review_mode 'incremental', got {previous_sha!r}"
            )
        prev_lower = previous_sha.lower()
        if target_sha is not None and prev_lower == target_sha.lower():
            raise ArtifactError("previous_sha: must differ from target_sha for review_mode 'incremental'")
        return {"review_mode": "incremental", "previous_sha": prev_lower}
    raise ArtifactError(f"review_mode: must be one of {', '.join(REVIEW_MODES)}, got {review_mode!r}")


# The fields an incremental artifact may leave out, for what its previous artifact says, with their normalizers.
_INHERITED_BY_EVERY_RUN = {"spec": normalize_spec, "production_impact": short_line}
# What a run did itself, so only a run without skills (a clean base merge) takes these over.
_INHERITED_WITHOUT_SKILLS = {
    "before_release": short_line_or_null,
    "checked": normalize_checked,
    "unchecked": normalize_unchecked,
}
_REPORT_FIELDS = {**_INHERITED_BY_EVERY_RUN, **_INHERITED_WITHOUT_SKILLS}


def _inherited_fields(keys, previous_sha, saved):
    """The normalized fields of the previous artifact, or an error naming each one this artifact has to write."""
    previous = next((a for a in saved if a["target_sha"].lower() == previous_sha), None)
    absent = [key for key in keys if previous is None or key not in previous]
    values, refused = {}, {}
    for key in keys:
        if key in absent:
            continue
        problems = []
        try:
            values[key] = _REPORT_FIELDS[key](previous[key], key, problems)
        except ArtifactError as e:
            problems.append(str(e))
        if problems:
            refused[key] = "; ".join(problems)
    if not absent and not refused:
        return values
    why = []
    if previous is None:
        why.append("is not saved")
    elif absent:
        why.append(f"has no {', '.join(absent)}")
    if refused:
        why.append(f"was saved in an older shape ({'; '.join(refused.values())})")
    names = ", ".join(key for key in keys if key in absent or key in refused)
    raise ArtifactError(
        f"{names}: required; the previous artifact {previous_sha} {' and '.join(why)}, so write {names} in this artifact"
    )


def _report_fields(raw, review_meta, skills_run, saved, problems):
    inheritable = ()
    if review_meta.get("review_mode") == "incremental":
        inheritable = _INHERITED_BY_EVERY_RUN if skills_run else _REPORT_FIELDS
    missing = [key for key in inheritable if key not in raw]
    values = _inherited_fields(missing, review_meta["previous_sha"], saved) if missing else {}
    for key, normalize in _REPORT_FIELDS.items():
        if key in values:
            continue
        if key not in raw:
            raise ArtifactError(f"{key}: required")
        values[key] = normalize(raw[key], key, problems)
    return values


def _refuse_repeated_findings(findings):
    first = {}
    for idx, finding in enumerate(findings):
        earlier = first.setdefault(finding_fingerprint(finding), idx)
        if earlier != idx:
            raise ArtifactError(f"findings[{earlier}] and findings[{idx}]: the same skill, file, and summary, so they "
                                "are one finding; merge them, or say in each summary what differs")


def known_texts(said):
    """The texts the reports show for an earlier finding. None is one no artifact has, which the next one writes once.
    said is what said_about has for the finding."""
    texts = finding_texts(said)
    if texts["title"] is None:
        summary = finding_label(said[-1][1])["summary"]
        if summary and is_one_line(summary) and len(summary) <= TEXT_LIMITS["findings[].title"][0]:
            texts["title"] = summary
    return texts


def known_decisions_of(said):
    """{id: topic} of the decisions the finding comes from, or None when no artifact says."""
    decisions = finding_decisions(said)
    return None if decisions is None else {d["id"]: d["topic"] for d in decisions}


def _refuse_other_words(item, key, saved, where, problems):
    """A finding stays as it was raised. What became of it goes in status_note, and a new problem is a new finding."""
    if key in item and item[key] != saved:
        problems.append(f"{where}.{key}: leave it out; the finding keeps what was saved when it was raised")


def _normalize_decision_ids(raw, where, known_decisions):
    for n, decision_id in enumerate(require_list(raw, where)):
        if not isinstance(decision_id, str) or decision_id not in known_decisions:
            raise ArtifactError(f"{where}[{n}]: must be the id of a spec decision, got {decision_id!r}")
    return raw


def _normalize_severity(finding, skill, failure_path, severity_before, where, problems):
    """The severity to save. severity_before is the one the finding had when it was last raised, or None."""
    proven = bool(failure_path.strip())
    if skill not in REVIEWS:
        if "original_severity" in finding:
            raise ArtifactError(f"{where}.original_severity: leave it out; a finding of {skill} has a severity")
        severity = finding.get("severity")
        if not isinstance(severity, str) or severity not in SEVERITIES:
            raise ArtifactError(f"{where}.severity: must be one of {', '.join(SEVERITIES)}, got {severity!r}")
        return severity if proven else "suggestion"
    if "severity" in finding:
        raise ArtifactError(f"{where}.severity: leave it out; it follows from the original_severity of a {skill} finding")
    severity = _severity_of_review(finding, skill, severity_before, where)
    if severity == "blocking" and not proven:
        problems.append(f"{where}.failure_path: required, because this finding is saved as blocking; write the conditions "
                        "and the code path that lead to the failure, and leave original_severity as the review gave it")
    return severity


def _severity_of_review(finding, skill, severity_before, where):
    try:
        review = load_review(skill)
    except ReviewError as e:
        raise ArtifactError(str(e)) from None
    if "original_severity" not in finding:
        raise ArtifactError(f"{where}.original_severity: required; null when the review gave none")
    given = finding["original_severity"]
    if given is None:
        return severity_before if severity_before in SEVERITIES else review.without_severity
    if not isinstance(given, str) or given not in review.severities:
        allowed = " or ".join((*review.severities, "null"))
        raise ArtifactError(f"{where}.original_severity: must be {allowed}, exactly as the review gave it, got {given!r}")
    return review.severities[given]


def _normalize_status(item, where, skills_run, problems):
    status, checked_by = item.get("status"), item.get("checked_by")
    if not skills_run:
        if status not in (None, "not_checked") or checked_by is not None or item.get("status_note") is not None:
            raise ArtifactError(f"{where}: this run checked nothing (skills_run is empty), so leave out status, "
                                "checked_by, and status_note")
        return {"status": "not_checked", "checked_by": None, "status_note": None}
    if status not in PAST_STATUSES:
        raise ArtifactError(f"{where}.status: must be one of {', '.join(PAST_STATUSES)}, got {status!r}")
    if status == "not_checked" and checked_by is not None:
        raise ArtifactError(f"{where}.checked_by: must be null when status is not_checked, got {checked_by!r}")
    if status != "not_checked" and checked_by not in CHECKED_BY:
        raise ArtifactError(f"{where}.checked_by: must be one of {', '.join(CHECKED_BY)}, got {checked_by!r}")
    return {"status": status, "checked_by": checked_by,
            "status_note": short_line(item.get("status_note"), f"{where}.status_note", problems)}


def _normalize_past_findings(raw, saved, said, findings, known_decisions, skills_run, problems):
    """An entry for every finding of saved that findings does not raise again, by number."""
    raised = {finding_fingerprint(f) for f in findings}
    earlier = {f"F{e.number}": e for e in earlier_findings(saved)}
    given = {}
    for idx, item in enumerate(require_list(raw, "past_findings")):
        where = f"past_findings[{idx}]"
        require_object(item, where, _PAST_FINDING_KEYS)
        finding_id = item.get("id")
        if not isinstance(finding_id, str) or finding_id not in earlier:
            raise ArtifactError(f"{where}.id: must be the number of an earlier finding ({', '.join(earlier) or 'none'}), "
                                f"got {finding_id!r}")
        if earlier[finding_id].fingerprint in raised:
            raise ArtifactError(f"{where}: {finding_id} is in findings, so leave it out here")
        if finding_id in given:
            raise ArtifactError(f"{where}.id: duplicate id {finding_id!r}")
        given[finding_id] = (where, item)
    past = {i: e for i, e in earlier.items() if e.fingerprint not in raised}
    missing = [i for i in past if i not in given]
    if missing and skills_run:
        names = "".join(f"\n  {i} {' '.join(finding_label(past[i].finding)['summary'].split())}" for i in missing)
        problems.append("past_findings: say what became of every earlier finding that is not in findings; "
                        f"missing:{names}")
        past = {i: e for i, e in past.items() if i in given}

    entries = []
    for finding_id, found in past.items():
        where, item = given.get(finding_id, (f"past_findings ({finding_id})", {}))
        written = {}
        for key, saved_text in known_texts(said[found.fingerprint]).items():
            if saved_text is not None:
                _refuse_other_words(item, key, saved_text, where, problems)
            elif key in item:
                written[key] = short_line(item[key], f"{where}.{key}", problems)
            else:
                problems.append(f"{where}.{key}: required, because no earlier artifact has one")
        named = known_decisions_of(said[found.fingerprint])
        if named is not None:
            _refuse_other_words(item, "decision_ids", list(named), where, problems)
        elif "decision_ids" in item:
            written["decision_ids"] = _normalize_decision_ids(
                item["decision_ids"], f"{where}.decision_ids", known_decisions)
        entries.append({"id": finding_id, "fingerprint": found.fingerprint,
                        **_normalize_status(item, where, skills_run, problems), **written})
    return entries


def _created_at(raw, saved):
    """The time of the new artifact. It is after every saved one, because findings are numbered in that order."""
    newest = parse_iso_timestamp(saved[0]["created_at"]) if saved else None
    if "created_at" not in raw:
        at = utcnow()
        if newest:
            at = max(at, newest + datetime.timedelta(seconds=1))  # a saved time can be ahead of this clock
        return at.strftime("%Y-%m-%dT%H:%M:%SZ")
    created_at = raw["created_at"]
    at = parse_iso_timestamp(created_at)
    if at is None:
        raise ArtifactError(f"created_at: must be an ISO 8601 time such as 2026-12-21T10:00:00Z, got {created_at!r}")
    if newest and at <= newest:
        raise ArtifactError(f"created_at: must be after the PR's newest artifact ({saved[0]['created_at']}), "
                            f"got {created_at!r}; leave it out")
    return created_at


def normalize_artifact(raw, artifacts_dir, base_sha=None):
    """Checks the input of write-artifact and returns the artifact to save, or raises ArtifactError.

    The artifacts of the PR in artifacts_dir give what the input inherits, and the numbers of its findings.
    base_sha is the head of the PR's base branch that the verification compared with, or None when nobody recorded it.
    """
    if not isinstance(raw, dict):
        raise ArtifactError("artifact must be a JSON object")
    unknown = sorted(k for k in raw if k not in _ARTIFACT_KEYS)
    if unknown:
        raise ArtifactError(f"artifact has unknown keys: {', '.join(unknown)}")

    if "schema_version" not in raw:
        schema_version = SCHEMA_VERSION
    else:
        schema_version = raw["schema_version"]
        if isinstance(schema_version, bool) or schema_version != SCHEMA_VERSION:
            raise ArtifactError(f"schema_version: must be {SCHEMA_VERSION}, got {schema_version!r}")

    repo = validate_repo(raw.get("repo"))
    pr_number = validate_pr_number(raw.get("pr_number"))
    target_sha = validate_sha(raw.get("target_sha"))
    pr_title = require_text(raw.get("pr_title"), "pr_title").strip()
    if not is_one_line(pr_title):
        raise ArtifactError("pr_title: must be one line")

    saved = list_pr_artifacts(artifacts_dir, repo, pr_number)
    created_at = _created_at(raw, saved)

    review_meta = validate_review_metadata(
        raw.get("review_mode", _MISSING),
        raw.get("previous_sha", _MISSING),
        target_sha=target_sha,
    )

    skills_run = raw.get("skills_run")
    if not isinstance(skills_run, list):
        raise ArtifactError("skills_run: must be a non-empty list of valid skills")
    seen_skills = set()
    normalized_skills = []
    for skill in skills_run:
        if not isinstance(skill, str) or skill not in VALID_SKILLS:
            raise ArtifactError(f"skills_run: invalid skill {skill!r}; allowed: {', '.join(VALID_SKILLS)}")
        if skill in seen_skills:
            raise ArtifactError(f"skills_run: duplicate skill {skill!r}")
        seen_skills.add(skill)
        normalized_skills.append(skill)

    if "verdict" in raw and raw["verdict"] not in VERDICTS:
        raise ArtifactError(f"verdict: must be one of {', '.join(VERDICTS)}, got {raw['verdict']!r}")

    problems = []
    report = _report_fields(raw, review_meta, normalized_skills, saved, problems)
    if normalized_skills and not report["checked"]:
        raise ArtifactError("checked: must be a non-empty list when skills_run is not empty")
    known_decisions = {decision["id"]: decision["topic"] for decision in report["spec"]["decisions"]}
    said = said_about(saved)
    raised_as = {e.fingerprint: e.finding.get("severity") for e in earlier_findings(saved)}

    normalized_findings = []
    for idx, finding in enumerate(require_list(raw.get("findings"), "findings")):
        where = f"findings[{idx}]"
        require_object(finding, where, _FINDING_KEYS)

        skill = finding.get("skill")
        if not isinstance(skill, str) or skill not in VALID_SKILLS:
            raise ArtifactError(f"{where}.skill: must be one of {', '.join(VALID_SKILLS)}, got {skill!r}")

        file_path = require_text(finding.get("file"), f"{where}.file")
        if not is_one_line(file_path):
            raise ArtifactError(f"{where}.file: must be one line")
        if skill in REVIEWS and os.path.isabs(file_path):  # a review prompt may ask for the path on this computer
            raise ArtifactError(f"{where}.file: must be the path from the root of the repository, got {file_path!r}")

        line = finding.get("line")
        if line is not None and (isinstance(line, bool) or not isinstance(line, int) or line < 1):
            raise ArtifactError(f"{where}.line: must be a positive integer or null, got {line!r}")

        # A finding an older artifact already has keeps its summary at any length: new words would make it a new finding.
        # The title is what the reports show instead.
        summary, earlier = finding.get("summary"), said.get(finding_fingerprint(finding))
        if earlier:
            summary = " ".join(require_text(summary, f"{where}.summary").split())
            title = known_texts(earlier)["title"]
        else:
            summary = title = short_line(summary, f"{where}.summary", problems)
        if earlier and title is not None:
            _refuse_other_words(finding, "title", title, where, problems)
        elif "title" in finding:
            title = short_line(finding["title"], f"{where}.title", problems)
        elif title is None:
            problems.append(f"{where}.title: required, because the summary of the earlier finding is over its limit or not "
                            "one line")
        situation = short_line(finding.get("situation"), f"{where}.situation", problems)
        impact = short_line(finding.get("impact"), f"{where}.impact", problems)
        cause = short_line(finding.get("cause"), f"{where}.cause", problems)
        proposed_fix = short_line(finding.get("proposed_fix"), f"{where}.proposed_fix", problems)

        failure_path_raw = finding.get("failure_path")
        if failure_path_raw is None:
            failure_path = ""
        elif isinstance(failure_path_raw, str):
            failure_path = failure_path_raw
        else:
            raise ArtifactError(f"{where}.failure_path: must be a string or null")

        decision_ids = _normalize_decision_ids(finding.get("decision_ids"), f"{where}.decision_ids", known_decisions)
        severity_before = raised_as.get(finding_fingerprint(finding))

        normalized_findings.append({
            "skill": skill,
            "severity": _normalize_severity(finding, skill, failure_path, severity_before, where, problems),
            "file": file_path,
            "line": line,
            "summary": summary,
            "title": title,
            "situation": situation,
            "impact": impact,
            "cause": cause,
            "proposed_fix": proposed_fix,
            "failure_path": failure_path,
            "decision_ids": decision_ids,
        })

    past = _normalize_past_findings(raw.get("past_findings", []), saved, said, normalized_findings, known_decisions,
                                    normalized_skills, problems)
    if problems:
        raise ArtifactError("\n".join(problems))
    _refuse_repeated_findings(normalized_findings)

    is_clean_merge_skip = review_meta.get("review_mode") == "incremental" and not normalized_findings
    if not normalized_skills and not is_clean_merge_skip:
        raise ArtifactError("skills_run: must be a non-empty list of valid skills")

    verdict = "fail" if any(f["severity"] == "blocking" for f in normalized_findings) else "pass"

    artifact = {
        "schema_version": schema_version,
        "repo": repo,
        "pr_number": pr_number,
        "pr_title": pr_title,
        "target_sha": target_sha,
        "base_sha": base_sha,
        "created_at": created_at,
        "skills_run": normalized_skills,
        "verdict": verdict,
        **report,
        "findings": normalized_findings,
        "past_findings": past,
    }
    artifact.update(review_meta)
    numbers = finding_numbers([*saved, artifact])
    artifact["findings"] = [{"id": f"F{numbers[finding_fingerprint(f)]}", **f} for f in normalized_findings]
    return artifact
