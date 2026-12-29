"""Where a bot puts its reports about pull requests: nowhere, on the pull request, or on pages in Notion.

    report_to: notion
    notion:
      link_name: "Example"   # the name of Codex's Notion connector
      data_source: "collection://00000000-0000-0000-0000-000000000000"

Python standard library only.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

from repo_visibility import read_visibility

NONE, GITHUB, NOTION = "none", "github", "notion"
VALUES = (NONE, GITHUB, NOTION)
NOTION_KEYS = ("link_name", "data_source")
DATA_SOURCE_RE = re.compile(r"(?:collection://)?([0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})", re.I)


@dataclass(frozen=True)
class ReportTo:
    to: str = NONE
    link_name: str = ""
    data_source_id: str = ""


def parse(data, problems):
    """The ReportTo of a config. What is wrong with it goes to problems."""
    to = data.get("report_to", NONE)
    if to not in VALUES:
        problems.append(f"report_to: must be one of {', '.join(VALUES)}, not {to!r}")
    notion = data.get("notion")
    if notion is None:
        notion = {}
    elif not isinstance(notion, dict):
        problems.append("notion: must be a mapping")
        notion = {}
    problems += [f"notion.{key}: unknown key; allowed keys are {', '.join(NOTION_KEYS)}"
                 for key in notion if key not in NOTION_KEYS]
    for key in NOTION_KEYS:
        if to == NOTION and notion.get(key) is None:
            problems.append(f"notion.{key}: missing; report_to: {NOTION} needs it")
    return ReportTo(to, _link_name(notion.get("link_name"), problems), _data_source_id(notion.get("data_source"), problems))


def public_problem(report_to, repos):
    """What the owner has to change when reports go to GitHub and a repository there is public, or None. A repository whose
    visibility is unknown is no problem here: publish_pr_artifact refuses it each time."""
    if report_to.to != GITHUB:
        return None
    visibility = read_visibility(repos)
    public = [repo for repo in repos if visibility.get(repo) == "PUBLIC"]
    if not public:
        return None
    return (f"report_to: {GITHUB} would show the reports to everybody, because these repositories are public: "
            f"{', '.join(public)}; set report_to to {NOTION} or {NONE}")


def _link_name(value, problems):
    if value is None:
        return ""
    if not isinstance(value, str) or not value.strip() or value.splitlines() != [value]:
        problems.append(f"notion.link_name: must be the name of a Notion connector in Codex, in one line, not {value!r}")
        return ""
    return value.strip()


def _data_source_id(value, problems):
    if value is None:
        return ""
    found = DATA_SOURCE_RE.fullmatch(value.strip()) if isinstance(value, str) else None
    if not found:
        problems.append(f"notion.data_source: must be collection://<UUID>, which Notion gives as the URL of a data source, "
                        f"or its UUID, not {value!r}")
        return ""
    return str(uuid.UUID(found[1]))
