"""What moody-blues reads on GitHub, through gh. Python standard library only."""
from __future__ import annotations

import json
import shutil
import subprocess

import model

MAX_PRS = 20
MAX_CONTEXTS = 100
MAX_FILES = 100
CONTEXT_FIELDS = """pageInfo { hasNextPage endCursor } totalCount nodes { __typename
          ... on CheckRun { name conclusion status detailsUrl }
          ... on StatusContext { context state description targetUrl } }"""

AUTH_MARKS = ("gh auth login", "HTTP 401", "Bad credentials")


class GhError(Exception):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind  # auth | api | config
        self.message = message


def classify(code, out, err, repo_aliases=None, missing_ok=False):
    if code == 4 or (code != 0 and any(mark in err for mark in AUTH_MARKS)):
        raise GhError("auth", "gh is not logged in; run `gh auth login`")
    try:
        body = json.loads(out)
    except ValueError:
        body = None
    if isinstance(body, dict):
        errors, data = body.get("errors") or [], body.get("data") or {}
        not_found = [e for e in errors if e.get("type") == "NOT_FOUND"]
        missing = [
            repo_aliases[e["path"][0]]
            for e in not_found
            if repo_aliases and (e.get("path") or [None])[0] in repo_aliases and data.get(e["path"][0]) is None
        ]
        if missing:
            raise GhError("config", f"repository not found or no access: {', '.join(missing)}")
        if (not errors and code == 0) or (missing_ok and data and len(not_found) == len(errors)):
            return data
        if errors:
            raise GhError("api", f"GitHub GraphQL error: {errors[0].get('message', errors[0])}")
    lines = (err or out or "").strip().splitlines()
    raise GhError("api", f"gh exited {code}: {lines[-1] if lines else 'no JSON output'}")


def graphql(query, variables=None, repo_aliases=None, missing_ok=False):
    gh = shutil.which("gh")
    if not gh:
        raise GhError("api", "gh is not on PATH; install the GitHub CLI")
    cmd = [gh, "api", "graphql", "-f", f"query={query}"]
    for key, value in (variables or {}).items():
        cmd += ["-f", f"{key}={value}"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise GhError("api", f"cannot run gh: {e}") from None
    return classify(p.returncode, p.stdout, p.stderr, repo_aliases, missing_ok)


def complete_contexts(pr_nodes):
    """Adds to each PR node the checks after its first page. One call reads the next page of every PR that has one."""
    checks = [(node, model.head_contexts(node)) for node in pr_nodes]
    while unread := [(node, known) for node, known in checks if known and known["pageInfo"]["hasNextPage"]]:
        query = ""
        for i, (node, known) in enumerate(unread):
            owner, name = node["repository"]["nameWithOwner"].split("/", 1)
            query += (
                f'\n  p{i}: repository(owner: "{owner}", name: "{name}") {{ object(oid: "{node["headRefOid"]}") {{'
                f' ... on Commit {{ statusCheckRollup {{'
                f' contexts(first: {MAX_CONTEXTS}, after: "{known["pageInfo"]["endCursor"]}") {{ {CONTEXT_FIELDS} }}'
                " } } } }")
        data = graphql(f"query {{{query}\n}}")
        for i, (node, known) in enumerate(unread):
            rollup = ((data.get(f"p{i}") or {}).get("object") or {}).get("statusCheckRollup")
            if not rollup:
                raise GhError("api", f"GitHub did not give the rest of the checks of {node['url']}")
            known["nodes"] += rollup["contexts"]["nodes"]
            known["pageInfo"] = rollup["contexts"]["pageInfo"]


def gh_api(endpoint, *flags, accept=None, timeout=120):
    """The body of a GET on the REST API, as bytes."""
    gh = shutil.which("gh")
    if not gh:
        raise GhError("api", "gh is not on PATH; install the GitHub CLI")
    cmd = [gh, "api", *flags, *(["-H", f"Accept: {accept}"] if accept else []), endpoint]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise GhError("api", f"cannot run gh: {e}") from None
    if p.returncode == 0:
        return p.stdout
    err = p.stderr.decode("utf-8", "replace")
    if p.returncode == 4 or any(mark in err for mark in AUTH_MARKS):
        raise GhError("auth", "gh is not logged in; run `gh auth login`")
    lines = (err or p.stdout.decode("utf-8", "replace")).strip().splitlines()
    raise GhError("api", f"gh exited {p.returncode}: {lines[-1] if lines else 'no output'}")


def gh_api_json(endpoint, *flags, timeout=120):
    try:
        return json.loads(gh_api(endpoint, *flags, timeout=timeout))
    except ValueError:
        raise GhError("api", f"invalid JSON from gh api for {endpoint}") from None


def fetch_pr_files(repo, number):
    """Fetches the full changed-file list for a PR via paginated REST API."""
    pages = gh_api_json(f"repos/{repo}/pulls/{number}/files", "--paginate", "--slurp")
    if not isinstance(pages, list):
        raise GhError("api", f"unexpected JSON shape from gh api for {repo}#{number} files")
    items = []
    for entry in pages:
        if isinstance(entry, list):
            items.extend(entry)
        elif isinstance(entry, dict):
            items.append(entry)
    return tuple(item["filename"] for item in items if isinstance(item, dict) and isinstance(item.get("filename"), str))
