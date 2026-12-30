"""What `state.py done` does on GitHub with a bundle's PR: whether it has the right link to each issue it
fixes, and one comment per issue on the line that fixes it."""
from __future__ import annotations
import dataclasses
import re
import urllib.parse

import aerosmith  # noqa: F401  (puts orca/lib on sys.path)
import github
from closing_refs import closing_refs, part_refs

PR_URL = re.compile(r"https?://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/(\d+)")
# What the check of a PR's links found: every link as it should be, some to add or remove, GitHub not read, or
# nothing to check.
OK, MISMATCH, UNREAD, NONE = "ok", "mismatch", "unread", "none"
# What became of an issue's comment.
POSTED, EXISTS, INVALID, FAILED = "posted", "exists", "invalid", "failed"


# ---------------------------------------------------------------- links

@dataclasses.dataclass(frozen=True)
class PullRequest:
    url: str
    repository: str
    number: int
    merged: bool
    named: frozenset       # the issue tasks (OWNER/REPO#N, lowercase) its description names with a closing keyword
    closes: frozenset      # the issue tasks it is linked to, so that landing on the default branch closes them
    closes_on_merge: bool  # merging it into its present base closes them
    part_of: frozenset     # the issue tasks its description says it is a part of
    in_title: frozenset    # those its title names with a closing keyword, which a merge may put in a commit message
    bot_issues: frozenset  # every issue task that a bot opened: no PR may close one

    def has_right_link(self, tid):
        """Whether an issue it fixes needs no other line. `Part of` says who works on a bot's issue, until the merge."""
        return (self.merged or tid in self.part_of) if tid in self.bot_issues else tid in self.closes

    def bot_issues_it_would_close(self):
        return sorted(self.bot_issues & (self.closes | self.named | self.in_title))


def read_pr(url, bot_issues):
    """The PR as gh reads it now, or raises GhError.

    On the default branch GitHub's own links are the truth. On any other base GitHub makes no link from a keyword
    until the PR's base becomes the default branch, and a link it still shows there closes nothing, so the
    description is. GitHub's stacked PRs (`stack`) close their issues when the stack's base is the default branch."""
    m = PR_URL.match(url)
    if not m:
        raise github.GhError(f"{url} is not a PR's URL")
    repository, number = m.group(1), int(m.group(2))
    url = github.pr_url(repository, number)
    view = github.gh_json(["api", f"repos/{repository}/pulls/{number}"])
    base, default = view["base"]["ref"], view["base"]["repo"]["default_branch"]
    named = _tasks(closing_refs(repository, view["body"]))
    closes = named
    if base == default:
        linked = github.gh_json(["pr", "view", url, "--json", "closingIssuesReferences"])
        closes = _tasks(_issue_ref(i["url"]) for i in linked["closingIssuesReferences"])
    stack = view.get("stack")
    return PullRequest(url=url, repository=repository, number=number, merged=view["merged"], named=named,
                       closes=closes, closes_on_merge=(stack["base"]["ref"] if stack else base) == default,
                       part_of=_tasks(part_refs(repository, view["body"])),
                       in_title=_tasks(closing_refs(repository, view["title"])), bot_issues=bot_issues)


def _tasks(refs):
    return frozenset(ref.lower() for ref in refs)


def _issue_ref(url):
    owner, repo, number = github.ISSUE_URL.match(url).groups()
    return f"{owner}/{repo}#{number}"


def _ref_in(pr, issue_url):
    """The issue as the PR's own text names it: #N, or OWNER/REPO#N for another repository's."""
    ref = _issue_ref(issue_url)
    repository, number = ref.split("#")
    return f"#{number}" if repository.lower() == pr.repository.lower() else ref


def links(status, missing=None, extra=(), closes_on_merge=None, **error):
    return dict({"status": status, "missing": missing or {}, "extra": list(extra),
                 "closes_on_merge": closes_on_merge}, **error)


def check(pr, inside, outside):
    """The links to add and remove: `inside` are the issue tasks the PR fixes, `outside` those of the run it does not
    ({task id: issue URL}). closes_on_merge is None when every one is a bot's."""
    missing = {tid: f"{'Part of' if tid in pr.bot_issues else 'Closes'} {_ref_in(pr, url)}"
               for tid, url in inside.items() if not pr.has_right_link(tid)}
    extra = [tid for tid in outside if tid in pr.closes - pr.bot_issues] + pr.bot_issues_it_would_close()
    only_bots = inside.keys() | outside.keys() <= pr.bot_issues
    return links(MISMATCH if missing or extra else OK, missing, extra, None if only_bots else pr.closes_on_merge)


def advice(pr, found):
    """The lines that say how to mend what `check` found."""
    missing, extra = found["missing"], [tid for tid in found["extra"] if tid not in pr.bot_issues]
    of_bots = ", ".join(pr.bot_issues_it_would_close())
    if pr.merged:
        return ([f"{pr.url} has merged without closing {', '.join(missing)}, and a line added now closes nothing. "
                 "Tell the owner to close them by hand."] if missing else []) + \
               ([f"{pr.url} has merged and says it closes {', '.join(extra)}, which it does not fix. Tell the owner "
                 "to check that they are open."] if extra else []) + \
               ([f"{pr.url} has merged and says it closes {of_bots}, which only the bot that opened it can call fixed. "
                 "Tell the owner to check that it is open, unless that bot has seen the fix."] if of_bots else [])
    out = []
    if of_bots:
        out.append(f"{pr.url} closes {of_bots}, which the bot that opened it closes once it sees the fix. Take the "
                   "closing keyword before it out of the title and the description, and remove the link on the PR.")
    waiting = [tid for tid in missing if tid in pr.named - pr.bot_issues]
    to_write = {tid: line for tid, line in missing.items() if tid not in waiting}
    if to_write:
        lines = " ".join(f"'{line}'" for line in to_write.values())
        of_bot = not pr.bot_issues.isdisjoint(to_write)
        says = "have the line for" if of_bot else "close"
        out += [f"{pr.url} does not {says} {', '.join(to_write)}. Put the lines at the "
                "top of its description, where no open code block hides them, and keep the rest:",
                f"  f=$(mktemp) && {{ printf '%s\\n' {lines} ''; gh pr view {pr.url} --json body --jq .body; }} > "
                f"\"$f\" && gh pr edit {pr.url} --body-file \"$f\"",
                "When the PR fixes only a part of one, take it out of handled in the report "
                f"{'as well' if of_bot else 'instead'}."]
    if waiting:
        out.append(f"The description of {pr.url} has the line for {', '.join(waiting)}, but GitHub has not linked it "
                   "yet. Leave the line as it is.")
    if extra:
        out.append(f"{pr.url} closes {', '.join(extra)}, which the report does not list as handled. Remove the "
                   "closing line or the link on the PR, or, when the PR fixes all of it, move it to handled.")
    return out


# ---------------------------------------------------------------- comments on fixes

class InvalidFix(Exception):
    pass


@dataclasses.dataclass(frozen=True)
class Fix:
    commit: str
    path: str
    anchor: str  # L12 or L12-L20
    reason: str


def parse_fix(raw):
    """A Fix from an entry of the report's fixes, or raises InvalidFix."""
    if not isinstance(raw, dict):
        raise InvalidFix("the report's fixes has no entry for it with commit, path, lines, and reason")
    commit, path, lines, reason = (str(raw.get(k) or "").strip() for k in ("commit", "path", "lines", "reason"))
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise InvalidFix(f"commit must be a full 40-digit commit id, not {commit!r}")
    if not path or path.startswith("/") or ".." in path.split("/"):
        raise InvalidFix(f"path must be a file's path from the repository's root, not {path!r}")
    m = re.fullmatch(r"([1-9]\d*)(?:-([1-9]\d*))?", lines)
    if not m or int(m.group(2) or m.group(1)) < int(m.group(1)):
        raise InvalidFix(f"lines must be a line or a range such as 12 or 12-20, not {lines!r}")
    if not reason:
        raise InvalidFix("reason is missing")
    return Fix(commit, path, f"L{m.group(1)}" + (f"-L{m.group(2)}" if m.group(2) else ""), " ".join(reason.split()))


def permalink(pr, fix):
    return f"https://github.com/{pr.repository}/blob/{fix.commit}/{urllib.parse.quote(fix.path)}#{fix.anchor}"


def mark(tid):
    """The line that tells a later `done` that the task has its comment."""
    return f"<!-- aerosmith fix:{tid} -->"


def post_fixes(pr, fixes):
    """Comments on the PR once per task of `fixes` ({task id: (issue URL, entry of the report's fixes)}); returns
    {task id: {"status", "url"?, "error"?}}."""
    try:
        written = set(github.gh_lines(["api", f"repos/{pr.repository}/issues/{pr.number}/comments?per_page=100",
                                       "--paginate", "--jq", ".[].body"]))
    except github.GhError as e:
        return {tid: {"status": FAILED, "error": str(e)} for tid in fixes}
    return {tid: {"status": EXISTS} if mark(tid) in written else _post_fix(pr, tid, issue_url, raw)
            for tid, (issue_url, raw) in fixes.items()}


def _post_fix(pr, tid, issue_url, raw):
    try:
        fix = parse_fix(raw)
        _check_file(pr, fix)
        body = f"{permalink(pr, fix)}\n\nissue {_ref_in(pr, issue_url)}: {fix.reason}\n\n{mark(tid)}"
        posted = github.gh_json(["api", "--method", "POST", f"repos/{pr.repository}/issues/{pr.number}/comments",
                                 "-f", f"body={body}"])
    except InvalidFix as e:
        return {"status": INVALID, "error": str(e)}
    except github.GhError as e:
        return {"status": FAILED, "error": str(e)}
    return {"status": POSTED, "url": posted["html_url"]}


def _check_file(pr, fix):
    try:
        github.gh_json(["api", f"repos/{pr.repository}/contents/{urllib.parse.quote(fix.path)}?ref={fix.commit}"])
    except github.GhError as e:
        if "HTTP 404" not in str(e):
            raise
        raise InvalidFix(f"GitHub has no {fix.path} at commit {fix.commit}") from None
