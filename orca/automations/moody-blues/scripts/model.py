"""The pure part of moody-blues: a PR as GitHub's answer describes it, its CI status, and whether the config wants it.
No I/O. Python standard library only.
"""
from __future__ import annotations

import dataclasses
import fnmatch
import re

from commit_status import without_marks

GREEN_CONCLUSIONS = {"SUCCESS", "NEUTRAL", "SKIPPED"}
PENDING_STATES = {"PENDING", "EXPECTED"}


@dataclasses.dataclass(frozen=True)
class PR:
    key: str  # owner/repo#12
    repo: str
    number: int
    url: str
    title: str
    is_draft: bool
    head_ref: str
    head_sha: str
    base_ref: str
    base_sha: str
    labels: tuple
    ci: str  # green | pending | failed | none
    files: tuple
    files_total: int
    is_fork: bool  # the head branch is in another repository
    checks: tuple = ()  # the contexts of the head as GitHub gave them, with the marks of Automations

    def to_dict(self, review_mode="full", previous_sha=None):
        return {
            "key": self.key,
            "repo": self.repo,
            "number": self.number,
            "url": self.url,
            "title": self.title,
            "head_ref": self.head_ref,
            "base_ref": self.base_ref,
            "head_sha": self.head_sha,
            "base_sha": self.base_sha,
            "is_draft": self.is_draft,
            "ci": self.ci,
            "review_mode": review_mode,
            "previous_sha": previous_sha,
        }


def _glob_to_regex(pattern):
    parts = ["^"]
    i, n = 0, len(pattern)
    while i < n:
        if pattern.startswith("**/", i):
            parts.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("/**", i) and i + 3 == n:
            parts.append("/.*")
            i += 3
        elif pattern.startswith("**", i):
            parts.append(".*")
            i += 2
        elif pattern[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            parts.append("[^/]")
            i += 1
        elif pattern[i] == "[":
            j = i + 1
            if j < n and pattern[j] == "!":
                j += 1
            if j < n and pattern[j] == "]":
                j += 1
            while j < n and pattern[j] != "]":
                j += 1
            if j >= n:
                parts.append(re.escape("["))
                i += 1
            else:
                stuff = pattern[i + 1:j]
                if stuff.startswith("!"):
                    stuff = "^" + stuff[1:]
                elif stuff.startswith("^"):
                    stuff = "\\" + stuff
                stuff = stuff.replace("\\", "\\\\")
                parts.append(f"[{stuff}]")
                i = j + 1
        else:
            parts.append(re.escape(pattern[i]))
            i += 1
    parts.append("$")
    return "".join(parts)


def path_matches_glob(path, pattern):
    """Matches a POSIX file path against a glob supporting **/, /**, **, *, ?, and [...]."""
    return re.match(_glob_to_regex(pattern), path) is not None


def matches_path_globs(cfg, files):
    """Returns True when no path_globs are configured, or any file matches a configured glob."""
    if not cfg.path_globs:
        return True
    return any(path_matches_glob(path, glob) for path in files for glob in cfg.path_globs)


def nodes(value):
    return [n for n in ((value or {}).get("nodes") or []) if n]


def head_contexts(node):
    """The `contexts` connection of a PR node's latest commit, or None when it has no checks."""
    commits = nodes(node.get("commits"))
    rollup = (commits[-1].get("commit") or {}).get("statusCheckRollup") if commits else None
    return (rollup or {}).get("contexts")


def ci_status(node):
    """Returns 'green', 'pending', 'failed', or 'none' for a PR node's latest commit checks, without the statuses that
    Automations wrote. GitHub's own rollup state counts those too, so it is not read."""
    contexts = without_marks(nodes(head_contexts(node)))
    if not contexts:
        return "none"
    has_pending = False
    has_failed = False
    for ctx in contexts:
        typename = ctx.get("__typename")
        if typename == "CheckRun":
            if ctx.get("status") != "COMPLETED":
                has_pending = True
            elif ctx.get("conclusion") not in GREEN_CONCLUSIONS:
                has_failed = True
        elif typename == "StatusContext":
            state = ctx.get("state")
            if state in PENDING_STATES:
                has_pending = True
            elif state != "SUCCESS":
                has_failed = True
    if has_pending:
        return "pending"
    return "failed" if has_failed else "green"


def parse_pr(node):
    repo = node["repository"]["nameWithOwner"]
    files_obj = node.get("files") or {}
    file_paths = tuple(n.get("path", "") for n in nodes(files_obj) if n.get("path"))
    total_raw = files_obj.get("totalCount")
    files_total = int(total_raw) if isinstance(total_raw, int) and not isinstance(total_raw, bool) else len(file_paths)
    return PR(
        key=f"{repo}#{node['number']}",
        repo=repo,
        number=int(node["number"]),
        url=node.get("url", ""),
        title=node.get("title", ""),
        is_draft=bool(node.get("isDraft")),
        head_ref=node.get("headRefName", ""),
        head_sha=node.get("headRefOid", ""),
        base_ref=node.get("baseRefName", ""),
        base_sha=((node.get("baseRef") or {}).get("target") or {}).get("oid") or "",
        labels=tuple(n.get("name", "") for n in nodes(node.get("labels"))),
        ci=ci_status(node),
        files=file_paths,
        files_total=files_total,
        is_fork=bool(node.get("isCrossRepository")),
        checks=tuple(nodes(head_contexts(node))),
    )


def is_excluded(cfg, pr):
    return (
        any(lab in cfg.exclude_labels for lab in pr.labels)
        or any(fnmatch.fnmatchcase(pr.head_ref, glob) for glob in cfg.exclude_branches)
        or (cfg.exclude_drafts and pr.is_draft)
    )
