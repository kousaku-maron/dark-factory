"""Checks of the fields a worker writes into a verification artifact, each on its own. Python standard library only."""
from __future__ import annotations

import datetime
import re

from moody_blues import is_valid_repo
from verification_artifacts import CHECKED_BY, SHA_RE
from verification_text import SOURCE_KINDS

DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
HTTP_URL_RE = re.compile(r"https?://\S+")

_SPEC_KEYS = {"purpose", "example", "note", "exceptions", "decisions"}
_EXAMPLE_KEYS = {"situation", "steps"}
_EXCEPTION_KEYS = {"when", "what", "money_loss"}
_DECISION_KEYS = {"id", "topic", "summary", "value", "reason", "source"}
_SOURCE_KEYS = {"kind", "ref", "url", "date"}
_CHECKED_KEYS = {"by", "text"}

MAX_EXAMPLE_STEPS = 5
# What the owner reads in the reports: field -> (most characters, where longer text goes).
TEXT_LIMITS = {
    "production_impact": (80, "checked"),
    "before_release": (80, "unchecked"),
    "spec.purpose": (60, "spec.exceptions or spec.decisions"),
    "spec.example.situation": (60, "spec.exceptions"),
    "spec.example.steps[]": (60, "spec.exceptions"),
    "spec.note": (80, "spec.exceptions"),
    "spec.exceptions[].when": (60, "what"),  # of a row with a money_loss, which the report shows with it
    "spec.exceptions[].money_loss": (70, "what"),
    "spec.decisions[].summary": (60, "value and reason"),
    "findings[].summary": (50, "failure_path"),
    "findings[].title": (50, "failure_path"),
    "findings[].situation": (90, "failure_path"),
    "findings[].impact": (70, "failure_path"),
    "findings[].cause": (70, "failure_path"),
    "findings[].proposed_fix": (70, "failure_path"),
    # The report still folds the failure_path of the artifact that raised it.
    "past_findings[].title": (50, None),
    "past_findings[].situation": (90, None),
    "past_findings[].impact": (70, None),
    "past_findings[].cause": (70, None),
    "past_findings[].proposed_fix": (70, None),
    "past_findings[].status_note": (70, "checked"),
}


class ArtifactError(Exception):
    pass


class ArtifactExistsError(ArtifactError):
    pass


def validate_repo(repo):
    if not is_valid_repo(repo):
        raise ArtifactError(f"repo: must be OWNER/REPO without '.' or '..' segments, got {repo!r}")
    return repo


def validate_pr_number(pr_number):
    if isinstance(pr_number, bool) or not isinstance(pr_number, int) or pr_number < 1:
        raise ArtifactError(f"pr_number: must be a positive integer, got {pr_number!r}")
    return pr_number


def validate_sha(target_sha):
    if not isinstance(target_sha, str) or not SHA_RE.fullmatch(target_sha):
        raise ArtifactError(f"target_sha: must be 7-64 hex characters, got {target_sha!r}")
    return target_sha.lower()


def require_text(value, where):
    if not isinstance(value, str) or not value.strip():
        raise ArtifactError(f"{where}: must be a non-empty string")
    return value


def is_one_line(text):
    return len(text.splitlines()) == 1


def short_line(value, where, problems):
    """The text of a TEXT_LIMITS field. What makes it too long goes to problems, so that one error names every field."""
    text = require_text(value, where).strip()
    limit, rest = TEXT_LIMITS[re.sub(r"\[[0-9]+\]", "[]", where)]
    put = f"; put the rest in {rest}" if rest else ""
    if not is_one_line(text):
        problems.append(f"{where}: must be one line{put}")
    elif len(text) > limit:
        problems.append(f"{where}: at most {limit} characters, got {len(text)}{put}")
    return text


def short_line_or_null(value, where, problems):
    return None if value is None else short_line(value, where, problems)


def _require_key(value, key, where):
    if key not in value:
        raise ArtifactError(f"{where}: required; null when there is none")
    return value[key]


def require_list(value, where):
    if not isinstance(value, list):
        raise ArtifactError(f"{where}: must be a list")
    return value


def require_object(value, where, known_keys):
    if not isinstance(value, dict):
        raise ArtifactError(f"{where}: must be an object")
    unknown = sorted(k for k in value if k not in known_keys)
    if unknown:
        raise ArtifactError(f"{where}: unknown keys: {', '.join(unknown)}")
    return value


def _is_iso_date(value):
    if not isinstance(value, str) or not DATE_RE.fullmatch(value):
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _normalize_source(raw, where):
    require_object(raw, where, _SOURCE_KEYS)
    kind = raw.get("kind")
    if kind not in SOURCE_KINDS:
        raise ArtifactError(f"{where}.kind: must be one of {', '.join(SOURCE_KINDS)}, got {kind!r}")
    source = {"kind": kind, "ref": require_text(raw.get("ref"), f"{where}.ref")}
    if "url" in raw:
        if not isinstance(raw["url"], str) or not HTTP_URL_RE.fullmatch(raw["url"]):
            raise ArtifactError(f"{where}.url: must be an http or https URL, got {raw['url']!r}")
        source["url"] = raw["url"]
    if "date" in raw:
        if not _is_iso_date(raw["date"]):
            raise ArtifactError(f"{where}.date: must be a real date as YYYY-MM-DD, got {raw['date']!r}")
        source["date"] = raw["date"]
    return source


def _normalize_example(raw, where, problems):
    if raw is None:
        return None
    require_object(raw, where, _EXAMPLE_KEYS)
    steps = require_list(raw.get("steps"), f"{where}.steps")
    if not 1 <= len(steps) <= MAX_EXAMPLE_STEPS:
        raise ArtifactError(f"{where}.steps: must have 1 to {MAX_EXAMPLE_STEPS} items, got {len(steps)}")
    return {
        "situation": short_line(raw.get("situation"), f"{where}.situation", problems),
        "steps": [short_line(step, f"{where}.steps[{idx}]", problems) for idx, step in enumerate(steps)],
    }


def normalize_spec(raw, where, problems):
    require_object(raw, where, _SPEC_KEYS)
    purpose = short_line(raw.get("purpose"), f"{where}.purpose", problems)
    example = _normalize_example(_require_key(raw, "example", f"{where}.example"), f"{where}.example", problems)
    note = short_line_or_null(_require_key(raw, "note", f"{where}.note"), f"{where}.note", problems)

    exceptions = []
    for idx, item in enumerate(require_list(raw.get("exceptions"), f"{where}.exceptions")):
        at = f"{where}.exceptions[{idx}]"
        require_object(item, at, _EXCEPTION_KEYS)
        money_loss = short_line_or_null(
            _require_key(item, "money_loss", f"{at}.money_loss"), f"{at}.money_loss", problems)
        exceptions.append({
            "when": (require_text(item.get("when"), f"{at}.when") if money_loss is None
                     else short_line(item.get("when"), f"{at}.when", problems)),
            "what": require_text(item.get("what"), f"{at}.what"),
            "money_loss": money_loss,
        })

    decisions, seen_ids = [], set()
    for idx, decision in enumerate(require_list(raw.get("decisions"), f"{where}.decisions")):
        at = f"{where}.decisions[{idx}]"
        require_object(decision, at, _DECISION_KEYS)
        decision_id = require_text(decision.get("id"), f"{at}.id")
        if decision_id in seen_ids:
            raise ArtifactError(f"{at}.id: duplicate id {decision_id!r}")
        seen_ids.add(decision_id)
        decisions.append({
            "id": decision_id,
            "topic": require_text(decision.get("topic"), f"{at}.topic"),
            "summary": short_line(decision.get("summary"), f"{at}.summary", problems),
            "value": require_text(decision.get("value"), f"{at}.value"),
            "reason": require_text(decision.get("reason"), f"{at}.reason"),
            "source": _normalize_source(decision.get("source"), f"{at}.source"),
        })
    return {"purpose": purpose, "example": example, "note": note, "exceptions": exceptions, "decisions": decisions}


def normalize_checked(raw, where, _problems):
    checked = []
    for idx, item in enumerate(require_list(raw, where)):
        at = f"{where}[{idx}]"
        require_object(item, at, _CHECKED_KEYS)
        by = item.get("by")
        if by not in CHECKED_BY:
            raise ArtifactError(f"{at}.by: must be one of {', '.join(CHECKED_BY)}, got {by!r}")
        checked.append({"by": by, "text": require_text(item.get("text"), f"{at}.text")})
    return checked


def normalize_unchecked(raw, where, _problems):
    return [require_text(item, f"{where}[{idx}]") for idx, item in enumerate(require_list(raw, where))]
