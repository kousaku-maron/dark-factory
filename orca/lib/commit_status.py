"""The commit statuses that Automations write on the head of a pull request, called marks here.

    write_commit_status("example-org/example-app", sha, "verification",
                        CommitStatus("pending", "Being verified", marked_url(pr_url, "my-automation")))

    problems, judged = publish("my-automation", "verification", heads, stop_at)

A mark carries the name of its Automation in its target URL, so that a reader of the checks can tell it from CI.
`without_marks`, `automation_of`, and `find_status` take the nodes of a GraphQL `statusCheckRollup.contexts`, with at
least `__typename`, `context`, and `targetUrl`. `write_commit_status` posts through `gh api` and raises
CommitStatusError for an argument it refuses, and when `gh` fails, times out, or is missing. `publish` writes what GitHub
lacks for many pull requests at once.
Python standard library only.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from dataclasses import dataclass

from pr_artifact import REPO_RE, SHA_RE

STATES = ("failure", "error", "pending", "success")  # the worst first
MAX_DESCRIPTION = 140
MARKER = "#automation-status="
REFUSED_RE = re.compile(r"\bHTTP (403|404|422)\b")
# The name of a status in a config: one line without a space at either end. A bool is a mistaken publish_commit_status.
NAME_PATTERN = r"^(?!(?:true|false)$)\S(?:[^\r\n]*\S)?$"


@dataclass(frozen=True)
class CommitStatus:
    state: str  # one of STATES
    description: str
    target_url: str


@dataclass(frozen=True)
class Head:
    """The status that the head of a pull request should have, and the contexts GitHub has there."""
    repo: str
    number: int
    link: str  # what the status opens
    sha: str
    contexts: tuple
    state: str
    description: str


class CommitStatusError(Exception):
    """The status was not written. `refused` is True when GitHub will say the same in the next minute."""

    def __init__(self, message, *, refused=False):
        super().__init__(message)
        self.refused = refused


def marked_url(link, automation):
    return f"{link}{MARKER}{automation}"


def automation_of(context):
    """The name of the Automation that wrote this context, or None for any other check."""
    if context.get("__typename") != "StatusContext":
        return None
    return automation_in(context.get("targetUrl"))


def automation_in(target_url):
    """The name of the Automation in the target URL of a status, or None."""
    _, marker, name = (target_url or "").partition(MARKER)
    return name if marker else None


def without_marks(contexts):
    return [c for c in contexts if automation_of(c) is None]


def find_status(contexts, name):
    """The StatusContext node of that name, or None."""
    return next((c for c in contexts if c.get("__typename") == "StatusContext" and c.get("context") == name), None)


def parse_name(value, problems):
    """The commit_status of a config. What is wrong with it goes to problems."""
    if not isinstance(value, str) or not re.fullmatch(NAME_PATTERN, value):
        problems.append(f"commit_status: must be a name in one line, and not true or false, not {value!r}")
    return value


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
    payload = {"state": status.state, "description": status.description, "target_url": status.target_url,
               "context": name}
    gh_api("--method", "POST", f"/repos/{repo}/statuses/{sha.lower()}", "--input", "-", stdin=json.dumps(payload),
           gh_bin=gh_bin, timeout=timeout)


def gh_api(*args, stdin="", gh_bin="gh", timeout=30):
    """What `gh api` prints. Raises CommitStatusError."""
    endpoint = next(arg for arg in args if arg.startswith("/"))
    try:
        proc = subprocess.run([gh_bin, "api", *args], input=stdin, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise CommitStatusError(f"gh api timed out after {timeout}s for {endpoint}") from None
    except OSError as e:
        raise CommitStatusError(f"cannot run gh api for {endpoint}: {e}") from None
    if proc.returncode != 0:
        output = proc.stderr.strip() or proc.stdout.strip() or "no error output"
        raise CommitStatusError(
            f"gh api exited {proc.returncode} for {endpoint}: {output.splitlines()[-1]}",
            refused=bool(REFUSED_RE.search(output)) and "rate limit" not in output.lower())
    return proc.stdout


def _worst_of_each_sha(heads):
    """One Head for each commit, the worst when pull requests share it, in the order to write them."""
    def worst_first(head):
        return STATES.index(head.state), head.repo, head.number

    worst = {}
    for head in sorted(heads, key=worst_first):
        worst.setdefault((head.repo, head.sha), head)
    return list(worst.values())


def publish(automation, name, heads, stop_at, *, only_lower=False, dry_run=False):
    """Writes the statuses that GitHub lacks until stop_at, a time.monotonic(), and returns (what the owner has to hear,
    whether every status was judged). A write that may work in the next run is only a warning. A problem has the same
    words in every run, so it names no commit. With only_lower, a status is written only over a success it takes back."""
    problems, refused, judged, due = set(), set(), True, []
    for head in _worst_of_each_sha(heads):
        known = find_status(head.contexts, name)
        if known and automation_of(known) != automation:
            problems.add(f'something else writes the commit status "{name}" on {head.repo}, so {automation} leaves it '
                         "alone; set another name in commit_status")
        elif only_lower and not (known and known["state"] == "SUCCESS" and head.state != "success"):
            continue
        elif not known or (known["state"].lower(), known["description"], known["targetUrl"]) != (
                head.state, head.description, marked_url(head.link, automation)):
            due.append(head)
    for head in due:
        key = f"{head.repo}#{head.number}"
        if head.repo in refused:
            continue
        if dry_run:
            print(f'would write the commit status "{name}" of {key}: {head.state}: {head.description}', file=sys.stderr)
            continue
        left = stop_at - time.monotonic()
        if left <= 0:
            print("warning: no time is left for the other commit statuses; the next run writes them", file=sys.stderr)
            judged = False
            break
        try:
            write_commit_status(head.repo, head.sha, name,
                                CommitStatus(head.state, head.description, marked_url(head.link, automation)), timeout=left)
        except CommitStatusError as e:
            print(f"warning: the commit status of {key} was not written: {e}", file=sys.stderr)
            if not e.refused:
                judged = False
                continue
            refused.add(head.repo)
            code = REFUSED_RE.search(str(e))
            problems.add(f'GitHub refuses the commit status "{name}" on {head.repo}{f" ({code.group()})" if code else ""}; '
                         "with 403 or 404, gh has no push access there")
    return sorted(problems), judged
