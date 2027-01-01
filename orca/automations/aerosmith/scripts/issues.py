#!/usr/bin/env python3
"""Which issues of a repository aerosmith takes, and why not the others. It reads GitHub and changes nothing.

    issues.py list --repository OWNER/REPO [--author NAME]... [--assignee NAME]
    issues.py read <number> --repository OWNER/REPO [--author NAME]... [--assignee NAME]
    issues.py list --home DIR
    issues.py read <number> --home DIR

--author is a GitHub login, a bot's login with "[bot]", or "@me" (the default), the user gh is logged in as. --assignee is
written the same and names who an issue must be assigned to; without it, it does not matter who is assigned. --home takes
the repository, the authors, and the assignee from the config of that bot, and leaves out the PRs that the bot itself has
for an issue, which are no reason to wait. `list` prints a line per open issue of these authors, and only counts those of
anybody else. With --home it also says which of them the bot only recorded or stopped, and why. `read` prints one issue
with the comments of these authors, and only counts the others. scripts/issue_trust.py judges.

Exit codes: 0 the list is printed, or the issue may be taken; 1 the issue is not one to take; 2 usage or config; 3 GitHub
gave no complete answer: why is on stderr, and stdout is empty. Python standard library only.
"""
from __future__ import annotations

import argparse
import collections
import re
import sys
import typing

import aerosmith  # before orca/lib, which it puts on sys.path
import github
import issue_trust
import state_files
import work_ledger
from pr_authors import AUTHOR_PATTERN, parse_authors

_ACTIONS = {issue_trust.TAKE: "拾う", issue_trust.WAIT: "待つ", issue_trust.IGNORE: "拾わない"}
_REASONS = {
    issue_trust.UNLISTED: "作者が一覧にない",
    issue_trust.CLOSED: "閉じている",
    issue_trust.UNASSIGNED: "設定した担当者にアサインされていない",
    issue_trust.PULL_OPEN: "開いた PR がある",
}
LAST_REOPENED = ("lastReopened: timelineItems(last: 1, itemTypes: [REOPENED_EVENT])"
                 " { nodes { ... on ReopenedEvent { createdAt } } }")


# ---------------------------------------------------------------- reads

class Repository:
    """The lists of an issue are a query each, because GitHub answers one for the lists of many issues only in part."""

    def __init__(self, name):
        self.full_name = name
        self.owner, self.name = name.split("/")

    def open_issues(self):
        """The number, the author, and the updatedAt of every open issue, newest first."""
        fields = f"number updatedAt author {issue_trust.ACTOR}"
        return _all_pages(lambda after: self._ask(
            "issues(first: 100, after: $after, states: [OPEN], orderBy: {field: CREATED_AT, direction: DESC})"
            f" {{ pageInfo {{ hasNextPage endCursor }} nodes {{ {fields} }} }}",
            "$after: String", after=after)["issues"])

    def open_pulls(self):
        """Every open pull request of the repository."""
        return _all_pages(lambda after: self._ask(
            "pullRequests(first: 100, after: $after, states: [OPEN], orderBy: {field: CREATED_AT, direction: DESC})"
            f" {{ pageInfo {{ hasNextPage endCursor }} nodes {{ {issue_trust.PULL_FIELDS} }} }}",
            "$after: String", after=after)["pullRequests"])

    def issue(self, number, fields, declared="", **variables):
        issue = self._ask(f"issue(number: $number) {{ {fields} }}", f"$number: Int!{declared}", number=number,
                          **variables)["issue"]
        if issue is None:
            raise github.GhError(f"no answer about issue {number}")
        return issue

    def closers(self, number):
        return self._issue_list(number, "closedByPullRequestsReferences(first: 50, after: $after)",
                                issue_trust.PULL_FIELDS)

    def mentions(self, number):
        events = self._issue_list(
            number, "timelineItems(first: 100, after: $after, itemTypes: [CROSS_REFERENCED_EVENT])",
            "... on CrossReferencedEvent { source { __typename ... on PullRequest { %s } } }" % issue_trust.PULL_FIELDS)
        return [e["source"] for e in events if e["source"]["__typename"] == "PullRequest"]

    def comments(self, number):
        return self._issue_list(number, "comments(first: 25, after: $after)",
                                f"author {issue_trust.ACTOR} createdAt body")

    def pulls_from(self, branch):
        """Every pull request whose branch has this name, in whatever state and from whatever fork."""
        fields = f"{issue_trust.PULL_FIELDS} isDraft reviewDecision"
        return _all_pages(lambda after: self._ask(
            f"pullRequests(headRefName: $branch, first: 50, after: $after)"
            f" {{ pageInfo {{ hasNextPage endCursor }} nodes {{ {fields} }} }}",
            "$branch: String!, $after: String", branch=branch, after=after)["pullRequests"])

    def _issue_list(self, number, connection, fields):
        fields = f"page: {connection} {{ pageInfo {{ hasNextPage endCursor }} nodes {{ {fields} }} }}"
        return _all_pages(lambda after: self.issue(number, fields, ", $after: String", after=after)["page"])

    def _ask(self, fields, declared, **variables):
        query = (f"query($owner: String!, $name: String!, {declared}) {{"
                 f" repository(owner: $owner, name: $name) {{ {fields} }} }}")
        repository = github.graphql(query, owner=self.owner, name=self.name, **variables)["repository"]
        if repository is None:
            raise github.GhError(f"no answer about {self.owner}/{self.name}")
        return repository


def _nodes(page):
    if page is None or page["nodes"] is None or None in page["nodes"]:
        raise github.GhError("a list has parts that GitHub did not give")
    return page["nodes"]


def _all_pages(read_page):
    nodes, after = [], None
    while True:
        page = read_page(after)
        nodes += _nodes(page)
        if page["pageInfo"]["hasNextPage"] is False:
            return nodes
        if page["pageInfo"]["endCursor"] in (None, after):
            raise github.GhError("a list has a next page that GitHub did not name")
        after = page["pageInfo"]["endCursor"]


# ---------------------------------------------------------------- the verdict

class Judged(typing.NamedTuple):
    issue: dict
    verdict: issue_trust.Verdict
    linked: dict  # {URL: updatedAt} of the PRs of others that it is linked to and that hold it up, or could once they change


def judged(repository, number, names, assignee, own=frozenset()):
    """The Judged of an issue, all read now. own are the numbers of the bot's own PRs for it, as own_pulls gives them."""
    def of_others(pulls):
        return [p for p in pulls if github.pr_number(p["url"]) not in own
                or p["repository"]["nameWithOwner"].lower() != repository.full_name.lower()]

    # The issue comes first: what changes after that gives it a later updatedAt than this one.
    issue = repository.issue(number, f"{issue_trust.ISSUE_FIELDS} {LAST_REOPENED}")
    closers, mentions = of_others(repository.closers(number)), of_others(repository.mentions(number))
    linked = {p["url"]: p["updatedAt"] for p in closers + mentions if p["state"] != "MERGED"
              and issue_trust.can_hold_up(p, issue["repository"]["nameWithOwner"], names)}
    return Judged(issue, issue_trust.judge(issue, closers, mentions, names, assignee), linked)


def reopened_at(issue):
    """When the issue that `judged` gave was last opened again, or None."""
    return next((event["createdAt"] for event in _nodes(issue["lastReopened"])), None)


def own_pulls(repository, ledger, tid, viewer):
    """The numbers of the PRs that the bot has for the issue. A worker may have opened one that the ledger does not have
    yet, so the branch of a bundle without a PR is looked up."""
    own = set()
    for b in ledger["bundles"].values():
        if b["goal"] != tid:
            continue
        if b["pr"]:
            own.add(github.pr_number(b["pr"]["url"]))
        elif "branch" in b:
            own |= {github.pr_number(p["url"]) for p in repository.pulls_from(b["branch"])
                    if issue_trust.is_own_pull(p, viewer)}
    return frozenset(own)


def put_aside_text(ledger, tid):
    """Why the bot does not go on with the issue, whatever GitHub says of it, or "" when it does."""
    if not work_ledger.is_put_aside(ledger, tid):
        return ""
    task = ledger["tasks"][tid]
    if task["state"] == work_ledger.SKIPPED:
        return f"記録だけ: ラベル {task['label']}"
    return f"止まっている: {_one_line(task['reason'])}"


def stuck_text(ledger, tid):
    """Why nothing goes on with a stuck issue."""
    task = ledger["tasks"][tid]
    if task["state"] == work_ledger.MERGED:
        return f"一部だけ直した PR がマージされ、issue は開いたまま: {ledger['bundles'][task['bundle']]['pr']['url']}"
    return f"aerosmith が止めた: {_one_line(task['reason'])}"


def _one_line(reason):
    return " ".join(str(reason).split())


def reasons_text(verdict):
    return "、".join(_REASONS[r] + (f": {' '.join(verdict.pulls)}" if r == issue_trust.PULL_OPEN else "")
                    for r in verdict.reasons)


# ---------------------------------------------------------------- commands

def list_issues(repository, names, assignee, own, put_aside):
    found = repository.open_issues()
    listed = [i["number"] for i in found if issue_trust.is_listed(i["author"], names)]
    lines, counts = [], collections.Counter()
    for number in listed:
        issue, verdict, _ = judged(repository, number, names, assignee, own(number))
        aside = put_aside(number)
        counts[issue_trust.IGNORE if aside else verdict.action] += 1
        lines.append(_line(issue, verdict, aside))
    total = "、".join(f"{_ACTIONS[action]} {counts[action]} 件" for action in _ACTIONS
                     if action != issue_trust.IGNORE or counts[action])
    print("\n".join([*lines, f"{total}。ほかに、作者が一覧にない issue が {len(found) - len(listed)} 件"]))
    return 0


def read_issue(repository, number, names, assignee, own):
    # The author alone comes first, so that the text of somebody who is not listed is not even asked for.
    if not issue_trust.is_listed(repository.issue(number, f"author {issue_trust.ACTOR}")["author"], names):
        print(_head(number, issue_trust.Verdict(issue_trust.IGNORE, (issue_trust.UNLISTED,))))
        return 1
    issue, verdict, _ = judged(repository, number, names, assignee, own(number))
    comments = repository.comments(number)
    shown = [c for c in comments if issue_trust.is_listed(c["author"], names)]
    parts = [_line(issue, verdict), issue["body"]]
    parts += [f"コメント | {issue_trust.actor_name(c['author'])} | {c['createdAt']}\n{c['body']}" for c in shown]
    parts.append(f"読んでいないコメント: {len(comments) - len(shown)} 件（作者が一覧にない）")
    print("\n\n".join(parts))
    return 0 if verdict.action == issue_trust.TAKE else 1


def _head(number, verdict, aside=""):
    why = "、".join(filter(None, (aside, reasons_text(verdict))))
    return f"#{number} {_ACTIONS[issue_trust.IGNORE if aside else verdict.action]}" + (f"（{why}）" if why else "")


def _line(issue, verdict, aside=""):
    return f"{_head(issue['number'], verdict, aside)} | {issue_trust.actor_name(issue['author'])} | {issue['title']}"


# ---------------------------------------------------------------- command line

def _repository(text):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", text):
        raise argparse.ArgumentTypeError(f"OWNER/REPO の形で書く: {text!r}")
    return Repository(text)


def _number(text):
    if not re.fullmatch(r"[1-9][0-9]*", text):
        raise argparse.ArgumentTypeError(f"issue の番号ではない: {text!r}")
    return int(text)


def _account(text):
    if not re.fullmatch(AUTHOR_PATTERN, text):
        raise argparse.ArgumentTypeError(f'login、"[bot]" の付いた login、"@me" のどれかで書く: {text!r}')
    return text


def main(argv):
    parser = argparse.ArgumentParser(description="aerosmith が拾う issue と、ほかを拾わない理由を出す。GitHub は読むだけ。")
    common = argparse.ArgumentParser(add_help=False)
    where = common.add_mutually_exclusive_group(required=True)
    where.add_argument("--repository", type=_repository, metavar="OWNER/REPO")
    where.add_argument("--home", metavar="DIR", help="source: github を設定した bot のホーム。リポジトリ、作者、担当者は設定から取る")
    common.add_argument("--author", action="append", metavar="NAME",
                        help='信じる作者。login、"[bot]" の付いた login、"@me"（既定）のどれか。何度でも書ける')
    common.add_argument("--assignee", type=_account, metavar="NAME",
                        help="この人が担当の issue だけを拾う。書き方は --author と同じで、1つだけ書ける。書かなければ、担当者は見ない")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", parents=[common], help="開いている issue を、拾うかどうかと理由の一覧にする")
    commands.add_parser("read", parents=[common], help="1件の issue を、信じる作者のコメントと出す").add_argument(
        "number", type=_number)
    args = parser.parse_args(argv)
    problems = []
    authors, ledger = parse_authors(args.author, problems), work_ledger.empty_ledger(aerosmith.GITHUB)
    if args.home:
        if args.author or args.assignee:
            parser.error("--author と --assignee は --home と一緒に書けない。設定の issues.authors と issues.assignee に書く")
        try:
            cfg = aerosmith.load_config(args.home)
        except aerosmith.ConfigError as e:
            parser.error(str(e))
        if cfg.source != aerosmith.GITHUB:
            parser.error("--home の bot の設定が source: github ではない")
        args.repository, authors, args.assignee = Repository(cfg.repository), cfg.issue_authors, cfg.issue_assignee
        ledger = work_ledger.read_ledger(state_files.State(cfg.state_dir)) or ledger
    if problems:
        parser.error('--author は、login、"[bot]" の付いた login、"@me" のどれか: ' + " ".join(map(repr, args.author)))
    try:
        viewer = github.gh_user()
        names, assignee = issue_trust.trusted(authors, viewer), issue_trust.account(args.assignee or "", viewer)

        def task_id(number):
            return work_ledger.issue_id(args.repository.full_name, number)

        def own(number):
            return own_pulls(args.repository, ledger, task_id(number), viewer)

        if args.command == "list":
            return list_issues(args.repository, names, assignee, own, lambda n: put_aside_text(ledger, task_id(n)))
        return read_issue(args.repository, args.number, names, assignee, own)
    except github.GhError as e:
        print(f"GitHub から全部は読めなかったので、判定していない: {e}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
