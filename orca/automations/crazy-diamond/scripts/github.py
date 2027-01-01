"""What crazy-diamond asks GitHub through gh: a GraphQL call, and which reply settings a comment author falls under.
What replies.py reads and writes is in reply_github.py, and the search for the PRs in pr_search.py. Python standard
library only.
"""
from __future__ import annotations

import json
import shutil
import subprocess

import pr_checks
from crazy_diamond import HUMAN, norm_login
from model import nodes

REST_TIMEOUT_SECONDS = 60
AUTH_MARKS = ("gh auth login", "HTTP 401", "Bad credentials")  # read on stderr only: stdout carries review bodies


class GhError(Exception):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind  # auth | api | config
        self.message = message


def classify(code, out, err, repo_aliases=None, missing_ok=False):
    """The `data` of a `gh api graphql` run, or raises GhError. repo_aliases maps an alias to the
    OWNER/REPO it checks; missing_ok returns data whose only errors are NOT_FOUND."""
    if code == 4 or (code != 0 and any(mark in err for mark in AUTH_MARKS)):
        raise GhError("auth", "gh is not logged in; run `gh auth login`")
    try:
        body = json.loads(out)
    except ValueError:
        body = None
    if isinstance(body, dict):
        errors, data = body.get("errors") or [], body.get("data") or {}
        not_found = [e for e in errors if e.get("type") == "NOT_FOUND"]
        missing = [repo_aliases[e["path"][0]] for e in not_found
                   if repo_aliases and (e.get("path") or [None])[0] in repo_aliases and data.get(e["path"][0]) is None]
        if missing:
            raise GhError("config", f"repository not found or no access: {', '.join(missing)}")
        if (not errors and code == 0) or (missing_ok and data and len(not_found) == len(errors)):
            return data
        if errors:
            raise GhError("api", f"GitHub GraphQL error: {errors[0].get('message', errors[0])}")
    lines = (err or out or "").strip().splitlines()
    raise GhError("api", f"gh exited {code}: {lines[-1] if lines else 'no JSON output'}")


def graphql(query, variables=None, repo_aliases=None, missing_ok=False, timeout=120):
    gh = shutil.which("gh")
    if not gh:
        raise GhError("api", "gh is not on PATH; install the GitHub CLI")
    cmd = [gh, "api", "graphql", "-f", f"query={query}"]
    for key, value in (variables or {}).items():
        cmd += ["-f", f"{key}={value}"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise GhError("api", f"cannot run gh: {e}") from None
    return classify(p.returncode, p.stdout, p.stderr, repo_aliases, missing_ok)


def rest(*args, timeout=REST_TIMEOUT_SECONDS):
    """The JSON values that `gh api` prints for these arguments, one per page, or raises GhError."""
    gh = shutil.which("gh")
    if not gh:
        raise GhError("api", "gh is not on PATH; install the GitHub CLI")
    try:
        p = subprocess.run([gh, "api", *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise GhError("api", f"cannot run gh: {e}") from None
    if p.returncode != 0:
        lines = (p.stderr or p.stdout or "").strip().splitlines()
        raise GhError("api", f"gh exited {p.returncode}: {lines[-1] if lines else 'no output'}")
    values, text, at = [], p.stdout, 0  # gh --paginate may print one JSON value per page
    try:
        while text[at:].strip():
            at += len(text[at:]) - len(text[at:].lstrip())
            value, at = json.JSONDecoder().raw_decode(text, at)
            values.append(value)
    except ValueError:
        raise GhError("api", "gh printed no JSON") from None
    return values


def complete_contexts(pr_nodes):
    try:
        pr_checks.complete_contexts(pr_nodes, graphql)
    except pr_checks.ChecksUnread as e:
        raise GhError("api", str(e)) from None


def reply_policies(replies, comments):
    """{comment id: {reply kind: value}} for comments with id, author, and class. Checks the org/team overrides a human
    author may belong to in one GraphQL call; a GitHub Bot is in no team."""
    logins = {c["id"]: norm_login(c["author"]) for c in comments}
    asks = sorted({(logins[c["id"]], team) for c in comments if c["class"] == HUMAN
                   for team in replies.teams_to_check(logins[c["id"]])})
    member = set()
    if asks:
        fields = "".join(f"\n  t{i}: organization(login: {json.dumps(team.split('/')[0])}) "
                         f"{{ team(slug: {json.dumps(team.split('/')[1])}) {{ members(query: {json.dumps(login)}, "
                         f"first: 100, membership: ALL) {{ nodes {{ login }} }} }} }}"
                         for i, (login, team) in enumerate(asks))
        try:
            data = graphql(f"query {{{fields}\n}}", missing_ok=True)
        except GhError as e:
            if e.kind != "api":
                raise
            raise GhError("config", f"replies.overrides: cannot read team members "
                                    f"(gh needs the read:org scope): {e.message}") from None
        for i, (login, team) in enumerate(asks):
            found = (data.get(f"t{i}") or {}).get("team")
            if found is None:
                raise GhError("config", f"replies.overrides.{team}: team not found or no access "
                                        "(gh needs the read:org scope)")
            if any(norm_login(m.get("login")) == login for m in nodes(found["members"])):
                member.add((login, team))
    return {c["id"]: replies.policy(c["class"], logins[c["id"]], {team for who, team in member if who == logins[c["id"]]})
            for c in comments}
