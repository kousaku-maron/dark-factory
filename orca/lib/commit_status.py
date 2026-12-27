"""The commit statuses that Automations write on the head of a pull request, called marks here.

    write_commit_status("example-org/example-app", sha, "verification",
                        CommitStatus("pending", "Being verified", marked_url(pr_url, "my-automation")))

A mark carries the name of its Automation in its target URL, so that a reader of the checks can tell it from CI.
`without_marks`, `automation_of`, and `find_status` take the nodes of a GraphQL `statusCheckRollup.contexts`, with at
least `__typename`, `context`, and `targetUrl`. `write_commit_status` posts through `gh api` and raises
CommitStatusError for an argument it refuses, and when `gh` fails, times out, or is missing.
Python standard library only.
"""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass

from pr_artifact import REPO_RE, SHA_RE

STATES = ("failure", "error", "pending", "success")  # the worst first
MAX_DESCRIPTION = 140
MARKER = "#automation-status="
REFUSED_RE = re.compile(r"\bHTTP (403|404|422)\b")


@dataclass(frozen=True)
class CommitStatus:
    state: str  # one of STATES
    description: str
    target_url: str


class CommitStatusError(Exception):
    """The status was not written. `refused` is True when GitHub will say the same in the next minute."""

    def __init__(self, message, *, refused=False):
        super().__init__(message)
        self.refused = refused


def marked_url(pr_url, automation):
    return f"{pr_url}{MARKER}{automation}"


def automation_of(context):
    """The name of the Automation that wrote this context, or None for any other check."""
    if context.get("__typename") != "StatusContext":
        return None
    _, marker, name = (context.get("targetUrl") or "").partition(MARKER)
    return name if marker else None


def without_marks(contexts):
    return [c for c in contexts if automation_of(c) is None]


def find_status(contexts, name):
    """The StatusContext node of that name, or None."""
    return next((c for c in contexts if c.get("__typename") == "StatusContext" and c.get("context") == name), None)


def _validate(repo, sha, name, status):
    if not isinstance(repo, str) or not REPO_RE.fullmatch(repo) or {".", ".."} & set(repo.split("/")):
        raise CommitStatusError(f"repo must be OWNER/REPO, got {repo!r}")
    if not isinstance(sha, str) or not SHA_RE.fullmatch(sha):
        raise CommitStatusError(f"sha must be 7-64 hex characters, got {sha!r}")
    if not isinstance(name, str) or not name.strip():
        raise CommitStatusError(f"name must be a non-empty string, got {name!r}")
    if status.state not in STATES:
        raise CommitStatusError(f"state must be one of {', '.join(STATES)}, got {status.state!r}")
    text = status.description
    if not isinstance(text, str) or not text.strip() or text.splitlines() != [text] or len(text) > MAX_DESCRIPTION:
        raise CommitStatusError(f"description must be one line of 1-{MAX_DESCRIPTION} characters, got {text!r}")


def write_commit_status(repo, sha, name, status, *, gh_bin="gh", timeout=30):
    """Writes the CommitStatus on that commit under that name. GitHub shows the newest one of each name."""
    _validate(repo, sha, name, status)
    endpoint = f"/repos/{repo}/statuses/{sha.lower()}"
    payload = {"state": status.state, "description": status.description, "target_url": status.target_url,
               "context": name}
    try:
        proc = subprocess.run([gh_bin, "api", "--method", "POST", endpoint, "--input", "-"], input=json.dumps(payload),
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise CommitStatusError(f"gh api timed out after {timeout}s for {endpoint}") from None
    except OSError as e:
        raise CommitStatusError(f"cannot run gh api for {endpoint}: {e}") from None
    if proc.returncode != 0:
        output = proc.stderr.strip() or proc.stdout.strip() or "no error output"
        raise CommitStatusError(
            f"gh api exited {proc.returncode} for {endpoint}: {output.splitlines()[-1]}",
            refused=bool(REFUSED_RE.search(output)) and "rate limit" not in output.lower())
