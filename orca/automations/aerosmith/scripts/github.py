"""Runs gh, and reads from GitHub what a goal needs: the state of a PR, the branch it landed on, and the PRs that an
issue names. Python standard library only.
"""
import json
import re
import subprocess

import state_files
import work_ledger

ISSUE_URL = re.compile(r"https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/issues/(\d+)")


def issue_keys(texts, repository):
    """{OWNER/REPO#N: URL} of the issues of `repository` named in the texts; keys are lowercased."""
    want = repository.lower()
    out = {}
    for text in texts:
        for m in ISSUE_URL.finditer(text or ""):
            repo = f"{m.group(1)}/{m.group(2)}".lower()
            if repo == want:
                out.setdefault(f"{repo}#{m.group(3)}", f"https://github.com/{m.group(1)}/{m.group(2)}/issues/{m.group(3)}")
    return out


def pr_number(url):
    m = re.search(r"/pull/(\d+)", url or "")
    return int(m.group(1)) if m else None


def pr_state(view):
    """merged, closed, draft, approved, or review, from `gh pr view --json state,isDraft,reviewDecision`."""
    if view.get("state") == "MERGED":
        return "merged"
    if view.get("state") == "CLOSED":
        return "closed"
    if view.get("isDraft"):
        return "draft"
    return "approved" if view.get("reviewDecision") == "APPROVED" else "review"


class GhError(Exception):
    pass


def _finished(args):
    try:
        return subprocess.run(["gh"] + list(args), capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        raise GhError(f"gh {' '.join(args[:2])} took longer than 60 seconds") from None
    except OSError as e:
        raise GhError(f"cannot run gh: {e}") from None


def run_gh(args):
    """What `gh <args>` prints, or raises GhError."""
    p = _finished(args)
    if p.returncode != 0:
        detail = (p.stderr or p.stdout or "").strip().splitlines()
        raise GhError(f"gh {' '.join(args[:2])} exited {p.returncode}: {detail[-1] if detail else 'no output'}")
    return p.stdout


def gh_json(args):
    """The JSON `gh <args>` prints (with --json, or from its api command), or raises GhError."""
    try:
        return json.loads(run_gh(args))
    except ValueError:
        raise GhError(f"gh {' '.join(args[:2])} printed no JSON") from None


def gh_lines(args):
    """The non-empty lines `gh <args>` prints (as with --jq), stripped, or raises GhError."""
    return [line.strip() for line in run_gh(args).splitlines() if line.strip()]


def graphql(query, **variables):
    """The `data` of a GraphQL query whose variables are strings, ints, or None to leave one out. Raises GhError unless
    the answer is complete: for a partial one gh prints the data all the same. The message never quotes that data,
    which can hold anybody's text."""
    args = ["api", "graphql", "-f", f"query={query}"]
    for name, value in variables.items():
        if value is not None:
            args += ["-F" if isinstance(value, int) else "-f", f"{name}={value}"]
    p = _finished(args)
    try:
        answer = json.loads(p.stdout)
    except ValueError:
        answer = {}
    if p.returncode == 0 and answer.get("data") and not answer.get("errors"):
        return answer["data"]
    said = [e.get("message", "") for e in answer.get("errors") or []] or p.stderr.strip().splitlines()[-1:]
    raise GhError(f"gh api graphql exited {p.returncode}: {'; '.join(said) or 'no complete answer'}")


PULLS_IN_ONE_QUERY = 100


def pulls_at(urls, fields):
    """{URL: the fields} of the PRs at these URLs, in one query per PULLS_IN_ONE_QUERY. A URL at which GitHub shows no PR
    is left out, and so is one from before its repository got another name."""
    urls, out = sorted(urls), {}
    for start in range(0, len(urls), PULLS_IN_ONE_QUERY):
        asked = {f"u{n}": url for n, url in enumerate(urls[start:start + PULLS_IN_ONE_QUERY])}
        declared = ", ".join(f"${name}: URI!" for name in asked)
        parts = " ".join(f"{name}: resource(url: ${name}) {{ ... on PullRequest {{ {fields} }} }}" for name in asked)
        answer = graphql(f"query({declared}) {{ {parts} }}", **asked)
        out.update({url: answer[name] for name, url in asked.items() if answer.get(name)})
    return out


def pr_url(repository, number):
    return f"https://github.com/{repository}/pull/{int(number)}"


def has_branch(repository, branch):
    refs = gh_json(["api", f"repos/{repository}/git/matching-refs/heads/{branch}"])
    return any(r.get("ref") == f"refs/heads/{branch}" for r in refs or [])


def landing_branch(repository, base):
    """The branch a PR merged into `base` lives on now: `base` while it exists; once it is gone, the base of the
    merged PR whose head it was, followed down the stack; the repository's default branch when that ends."""
    branch = base
    for _ in range(20):
        if has_branch(repository, branch):
            return branch
        merged = gh_json(["pr", "list", "--repo", repository, "--state", "merged", "--head", branch,
                          "--json", "baseRefName", "--limit", "1"])
        if not merged:
            break
        branch = merged[0]["baseRefName"]
    return gh_json(["repo", "view", repository, "--json", "defaultBranchRef"])["defaultBranchRef"]["name"]


def read_target(repository, number, me):
    """The goal PR as gh reads it now: {url, state, author, own, base, head, landing}. `own` is whether `me` (the
    gh user, the owner) wrote it; `landing` is set once it merged."""
    url = pr_url(repository, number)
    view = gh_json(["pr", "view", url, "--json",
                    "state,isDraft,reviewDecision,author,baseRefName,headRefName"])
    author = (view.get("author") or {}).get("login", "")
    state = pr_state(view)
    return {"url": url, "state": state, "author": author, "own": author.lower() == (me or "").lower(),
            "base": view.get("baseRefName"), "head": view.get("headRefName"),
            "landing": landing_branch(repository, view.get("baseRefName")) if state == "merged" else None,
            "checked_at": state_files.now_iso()}


def gh_user():
    return gh_json(["api", "user"]).get("login", "")


def text_refs(texts, repository):
    """The numbers of the repository's issues and PRs the texts name: #N, OWNER/REPO#N, and their URLs."""
    owner_repo = re.escape(repository)
    patterns = (rf"https?://github\.com/{owner_repo}/(?:pull|issues)/(\d+)",
                rf"(?<![\w/]){owner_repo}#(\d+)", r"(?<![\w/#&])#(\d+)\b")
    out = set()
    for text in texts:
        for pat in patterns:
            out.update(int(n) for n in re.findall(pat, text or "", flags=re.IGNORECASE))
    return out


def view_issue(url, fields):
    """`gh issue view <url> --json <fields>`, or None when the repository has nothing with that number, as after the
    issue was deleted. Raises GhError for any other failure, also when gh cannot see the repository."""
    try:
        return gh_json(["issue", "view", url, "--json", fields])
    except GhError as e:
        number = url.rsplit("/", 1)[1]
        if f"Could not resolve to an issue or pull request with the number of {number}." not in str(e):
            raise
        return None


def is_pr(ledger, repository, number):
    """Whether the repository's number N is a PR (else an issue, or nothing: a deleted issue, or `#333333` that
    was a color); gh's answer is kept in the ledger's refs."""
    key = str(number)
    if key not in ledger["refs"]:
        try:
            ledger["refs"][key] = "pull_request" in gh_json(["api", f"repos/{repository}/issues/{number}"])
        except GhError as e:
            if "HTTP 404" not in str(e) and "HTTP 410" not in str(e):
                raise
            ledger["refs"][key] = False
    return ledger["refs"][key]


def issue_candidates(ledger, repository, number, view):
    """The PRs that may have caused issue N: those its body and comments name, and those that mention it (the
    timeline's cross-references); not those that close it (closing references and the Development links) and
    not aerosmith's own bundles' PRs. `view` is `gh issue view --json body,comments,closedByPullRequestsReferences`."""
    texts = [view.get("body") or ""] + [c.get("body") or "" for c in view.get("comments") or []]
    named = text_refs(texts, repository)
    mentioned = set()
    for line in gh_lines(["api", f"repos/{repository}/issues/{number}/timeline", "--paginate", "--jq",
                          '.[] | select(.event == "cross-referenced") | .source.issue '
                          '| select(.pull_request != null) | "\\(.repository.full_name)#\\(.number)"']):
        repo, _, n = line.rpartition("#")
        if repo.lower() == repository.lower() and n.isdigit():
            mentioned.add(int(n))
            ledger["refs"][n] = True
    closing = {int(r["number"]) for r in view.get("closedByPullRequestsReferences") or [] if r.get("number")}
    own = {pr_number((b.get("pr") or {}).get("url")) for b in ledger["bundles"].values()
           if b["mode"] == work_ledger.NEW_PR}
    found = (named | mentioned) - closing - own - {number}
    return sorted(n for n in found if is_pr(ledger, repository, n))
