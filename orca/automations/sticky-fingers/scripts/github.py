"""What sticky-fingers reads from GitHub through gh, and the one call that merges. Python standard library only."""
from __future__ import annotations

import dataclasses
import json
import shutil
import subprocess

import sticky_fingers  # noqa: F401  (puts orca/lib on sys.path)
import pr_checks

TIMEOUT_SECONDS = 20
AUTH_MARKS = ("gh auth login", "HTTP 401", "Bad credentials")  # read on stderr only: stdout carries what people wrote
# GitHub read the request and will not merge: not mergeable, another head, or not allowed. It says 404 for the last one too.
REFUSED_MARKS = ("HTTP 403", "HTTP 404", "HTTP 405", "HTTP 409", "HTTP 422")
# The same codes, but the same request may work soon. The second one comes when another PR was merged just before.
FOR_NOW_MARKS = ("rate limit", "Base branch was modified")
PAGE = 50
OPEN, MERGED, CLOSED = "OPEN", "MERGED", "CLOSED"
PR_FIELDS = """number url title state isDraft mergeable mergeStateStatus baseRefName headRefName headRefOid
      isCrossRepository author { login } autoMergeRequest { enabledAt }
      timelineItems(last: 1, itemTypes: [REOPENED_EVENT]) { nodes { ... on ReopenedEvent { createdAt } } }"""


class GhError(Exception):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind  # auth | config | api
        self.message = message


class MergeRefused(Exception):
    """GitHub says no to this merge."""


@dataclasses.dataclass(frozen=True)
class Pr:
    repository: str  # as the config writes it
    number: int
    url: str
    title: str
    author: str
    state: str
    is_draft: bool
    mergeable: str
    merge_state: str
    auto_merge: bool
    base: str
    head: str | None  # None for a fork
    sha: str
    reopened: str | None  # when it was opened again last

    @property
    def name(self):
        return f"{self.repository}#{self.number}"


@dataclasses.dataclass(frozen=True)
class Checks:
    """The checks of the head that did not succeed, by name."""
    running: tuple = ()
    failed: tuple = ()
    holds: bool = False  # whether one of them counts: a required one, or any where the repository requires none


def _gh(*args):
    gh = shutil.which("gh")
    if not gh:
        raise GhError("config", "gh is not on PATH; install the GitHub CLI")
    try:
        return subprocess.run([gh, *args], capture_output=True, text=True, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise GhError("api", f"gh gave no answer in {TIMEOUT_SECONDS} seconds") from None
    except OSError as e:
        raise GhError("api", f"gh cannot be run: {e}") from None


def _last_line(r):
    lines = (r.stderr or r.stdout).strip().splitlines()
    return lines[-1] if lines else f"gh exited with {r.returncode} and said nothing"


def _check_login(r):
    if r.returncode == 4 or (r.returncode and any(mark in r.stderr for mark in AUTH_MARKS)):
        raise GhError("auth", "gh is not logged in; run `gh auth login`")


def _graphql(query):
    r = _gh("api", "graphql", "-f", f"query={query}")
    _check_login(r)
    try:
        body = json.loads(r.stdout)
    except ValueError:
        raise GhError("api", _last_line(r)) from None
    errors = body.get("errors") or []
    if not errors and not body.get("data"):
        raise GhError("api", _last_line(r))
    if errors:
        missing = all(e.get("type") == "NOT_FOUND" for e in errors)
        raise GhError("config" if missing else "api", f"GitHub says: {errors[0].get('message', errors[0])}")
    return body["data"]


def _repository(name):
    owner, repo = name.split("/", 1)
    return f"repository(owner: {json.dumps(owner)}, name: {json.dumps(repo)})"


def _pr(repository, node):
    reopened = node["timelineItems"]["nodes"]
    return Pr(repository, node["number"], node["url"], node["title"], (node["author"] or {}).get("login") or "ghost",
              node["state"], node["isDraft"], node["mergeable"], node["mergeStateStatus"], bool(node["autoMergeRequest"]),
              node["baseRefName"], None if node["isCrossRepository"] else node["headRefName"], node["headRefOid"],
              reopened[0]["createdAt"] if reopened else None)


def open_prs(repositories):
    """Every open PR of these repositories."""
    found, after = [], {name: "" for name in repositories}
    while after:
        parts = [f"r{i}: {_repository(name)} {{ pullRequests(states: OPEN, first: {PAGE}{cursor}) {{ "
                 f"pageInfo {{ hasNextPage endCursor }} nodes {{ {PR_FIELDS} }} }} }}"
                 for i, (name, cursor) in enumerate(after.items())]
        data, more = _graphql("query {\n  " + "\n  ".join(parts) + "\n}"), {}
        for i, name in enumerate(after):
            page = data[f"r{i}"]["pullRequests"]
            found += [_pr(name, node) for node in page["nodes"]]
            if page["pageInfo"]["hasNextPage"]:
                more[name] = f", after: {json.dumps(page['pageInfo']['endCursor'])}"
        after = more
    return found


def one_pr(repository, number):
    data = _graphql(f"query {{ {_repository(repository)} {{ pullRequest(number: {number}) {{ {PR_FIELDS} }} }} }}")
    return _pr(repository, data["repository"]["pullRequest"])


def checks_of(pr):
    """The Checks of the PR's head."""
    contexts, after = [], ""
    required = f"isRequired(pullRequestNumber: {pr.number})"
    while True:
        data = _graphql(
            f"query {{ {_repository(pr.repository)} {{ object(oid: {json.dumps(pr.sha)}) {{ ... on Commit {{ "
            f"statusCheckRollup {{ contexts(first: {pr_checks.PAGE}{after}) {{ {pr_checks.CONTEXTS} "
            f"nodes {{ ... on CheckRun {{ {required} }} ... on StatusContext {{ {required} }} }} }} }} }} }} }} }}")
        rollup = (data["repository"]["object"] or {}).get("statusCheckRollup")
        if not rollup:
            break
        contexts += rollup["contexts"]["nodes"]
        page = rollup["contexts"]["pageInfo"]
        if not page["hasNextPage"]:
            break
        after = f", after: {json.dumps(page['endCursor'])}"
    newest = pr_checks.newest_runs(contexts)
    running, failed = [c for c in newest if pr_checks.is_running(c)], pr_checks.unsuccessful(newest)
    none_required = not any(c["isRequired"] for c in newest)
    return Checks(_names(running), _names(failed), any(none_required or c["isRequired"] for c in running + failed))


def _names(contexts):
    return tuple(sorted({c.get("name") or c.get("context") for c in contexts}))


def merge(pr, sha, method):
    """Merges the PR if its head is still sha: GitHub compares the two itself. Raises MergeRefused when GitHub says no, and
    GhError when nobody knows whether it merged."""
    r = _gh("api", "--method", "PUT", f"repos/{pr.repository}/pulls/{pr.number}/merge",
            "-f", f"sha={sha}", "-f", f"merge_method={method}")
    if r.returncode == 0:
        return
    if any(mark in r.stderr for mark in REFUSED_MARKS) and not any(mark in r.stderr for mark in FOR_NOW_MARKS):
        raise MergeRefused(_last_line(r))
    _check_login(r)
    raise GhError("api", _last_line(r))
