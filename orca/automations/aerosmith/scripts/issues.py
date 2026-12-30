#!/usr/bin/env python3
"""Which issues of a repository aerosmith takes, and why not the others. It reads GitHub and changes nothing.

    issues.py list --repository OWNER/REPO [--author NAME]...
    issues.py read <number> --repository OWNER/REPO [--author NAME]...
    issues.py list --home DIR
    issues.py read <number> --home DIR

--author is a GitHub login, a bot's login with "[bot]", or "@me" (the default), the user gh is logged in as. --home takes
the repository and the authors from the config of that bot, and leaves out the PRs that the bot itself has for an issue,
which are no reason to wait. `list` prints a line per open issue of these authors, and only counts those of anybody else.
`read` prints one issue with the comments whose text can be trusted. scripts/issue_trust.py judges, and no text it does
not trust is printed.

Exit codes: 0 the list is printed, or the issue may be taken; 1 the issue is not one to take; 2 usage or config; 3 GitHub
gave no complete answer: why is on stderr, and stdout is empty. Python standard library only.
"""
from __future__ import annotations

import argparse
import re
import sys

import aerosmith  # before orca/lib, which it puts on sys.path
import github
import issue_trust
import state_files
import work_ledger
from pr_authors import parse_authors

_ACTIONS = {issue_trust.TAKE: "拾う", issue_trust.WAIT: "待つ", issue_trust.IGNORE: "拾わない"}
_REASONS = {
    issue_trust.UNLISTED: "作者が一覧にない",
    issue_trust.MARKED: "Automation が立てた issue",
    issue_trust.CLOSED: "閉じている",
    issue_trust.ASSIGNED: "担当者が付いている",
    issue_trust.PULL_OPEN: "開いた PR がある",
    issue_trust.EDITED: "一覧にない人が本文か題名を変えた",
    issue_trust.EDITS_UNREAD: "本文か題名を変えた人を全部は読めない",
}


# ---------------------------------------------------------------- reads

class Repository:
    """The lists of an issue are a query each, because GitHub answers one for the lists of many issues only in part."""

    def __init__(self, name):
        self.full_name = name
        self.owner, self.name = name.split("/")

    def open_issues(self):
        """The number and the author of every open issue, newest first."""
        fields = f"number author {issue_trust.ACTOR}"
        return _all_pages(lambda after: self._ask(
            "issues(first: 100, after: $after, states: [OPEN], orderBy: {field: CREATED_AT, direction: DESC})"
            f" {{ pageInfo {{ hasNextPage endCursor }} nodes {{ {fields} }} }}",
            "$after: String", after=after)["issues"])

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

    def reopened(self, number):
        return [e["createdAt"] for e in self._issue_list(
            number, "timelineItems(first: 100, after: $after, itemTypes: [REOPENED_EVENT])",
            "... on ReopenedEvent { createdAt }")]

    def comment_heads(self, number):
        """Who wrote each comment, and when."""
        return self._issue_list(number, "comments(first: 100, after: $after)", f"author {issue_trust.ACTOR} createdAt")

    def comments(self, number):
        return self._issue_list(number, "comments(first: 25, after: $after)", issue_trust.COMMENT_FIELDS)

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


def _all_pages(read_page):
    nodes, after = [], None
    while True:
        page = read_page(after)
        if page is None or page["nodes"] is None or None in page["nodes"]:
            raise github.GhError("a list has parts that GitHub did not give")
        nodes += page["nodes"]
        if page["pageInfo"]["hasNextPage"] is False:
            return nodes
        if page["pageInfo"]["endCursor"] in (None, after):
            raise github.GhError("a list has a next page that GitHub did not name")
        after = page["pageInfo"]["endCursor"]


# ---------------------------------------------------------------- the verdict

def judged(repository, number, names, own=frozenset()):
    """(the issue, its issue_trust.Verdict). own are the numbers of the bot's own PRs for it, as own_pulls gives them."""
    def of_others(pulls):
        return [p for p in pulls if github.pr_number(p["url"]) not in own
                or p["repository"]["nameWithOwner"].lower() != repository.full_name.lower()]

    issue = repository.issue(number, issue_trust.ISSUE_FIELDS)
    return issue, issue_trust.judge(issue, of_others(repository.closers(number)), of_others(repository.mentions(number)),
                                    names)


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


def reasons_text(verdict):
    return "、".join(_REASONS[r] + (f": {' '.join(verdict.pulls)}" if r == issue_trust.PULL_OPEN else "")
                    for r in verdict.reasons)


# ---------------------------------------------------------------- commands

def list_issues(repository, names, own):
    found = repository.open_issues()
    listed = [i["number"] for i in found if issue_trust.is_listed(i["author"], names)]
    lines, counts = [], dict.fromkeys(_ACTIONS, 0)
    for number in listed:
        issue, verdict = judged(repository, number, names, own(number))
        counts[verdict.action] += 1
        lines.append(_line(issue, verdict, names))
    total = "、".join(f"{_ACTIONS[action]} {count} 件" for action, count in counts.items())
    print("\n".join([*lines, f"{total}。ほかに、作者が一覧にない issue が {len(found) - len(listed)} 件"]))
    return 0


def read_issue(repository, number, names, own):
    # The author alone comes first, so that the text of somebody who is not listed is not even asked for.
    if not issue_trust.is_listed(repository.issue(number, f"author {issue_trust.ACTOR}")["author"], names):
        print(_head(number, issue_trust.Verdict(issue_trust.IGNORE, (issue_trust.UNLISTED,))))
        return 1
    issue, verdict = judged(repository, number, names, own(number))
    if issue_trust.issue_problem(issue, names):
        print(_head(number, verdict))
        return 1
    comments = repository.comments(number)
    shown = [c for c in comments if issue_trust.comment_problem(c, names) is None]
    parts = [_line(issue, verdict, names), issue["body"]]
    parts += [f"コメント | {issue_trust.actor_name(c['author'])} | {c['createdAt']}\n{c['body']}" for c in shown]
    parts.append(f"読んでいないコメント: {len(comments) - len(shown)} 件"
                 "（一覧にない人が書いたか、変えたもの。または、変えた人を全部は読めないもの）")
    print("\n\n".join(parts))
    return 0 if verdict.action == issue_trust.TAKE else 1


def _head(number, verdict):
    why = reasons_text(verdict)
    return f"#{number} {_ACTIONS[verdict.action]}" + (f"（{why}）" if why else "")


def _line(issue, verdict, names):
    head, problem = _head(issue["number"], verdict), issue_trust.issue_problem(issue, names)
    if problem == issue_trust.UNLISTED:
        return head
    return f"{head} | {issue_trust.actor_name(issue['author'])} | {'（題名は出さない）' if problem else issue['title']}"


# ---------------------------------------------------------------- command line

def _repository(text):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", text):
        raise argparse.ArgumentTypeError(f"OWNER/REPO の形で書く: {text!r}")
    return Repository(text)


def _number(text):
    if not re.fullmatch(r"[1-9][0-9]*", text):
        raise argparse.ArgumentTypeError(f"issue の番号ではない: {text!r}")
    return int(text)


def main(argv):
    parser = argparse.ArgumentParser(description="aerosmith が拾う issue と、ほかを拾わない理由を出す。GitHub は読むだけ。")
    common = argparse.ArgumentParser(add_help=False)
    where = common.add_mutually_exclusive_group(required=True)
    where.add_argument("--repository", type=_repository, metavar="OWNER/REPO")
    where.add_argument("--home", metavar="DIR", help="source: github を設定した bot のホーム。リポジトリと作者は設定から取る")
    common.add_argument("--author", action="append", metavar="NAME",
                        help='信じる作者。login、"[bot]" の付いた login、"@me"（既定）のどれか。何度でも書ける')
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", parents=[common], help="開いている issue を、拾うかどうかと理由の一覧にする")
    commands.add_parser("read", parents=[common], help="1件の issue を、信じられるコメントと出す").add_argument(
        "number", type=_number)
    args = parser.parse_args(argv)
    problems = []
    authors, ledger = parse_authors(args.author, problems), work_ledger.empty_ledger()
    if args.home:
        if args.author:
            parser.error("--author は --home と一緒に書けない。作者は設定の issues.authors に書く")
        try:
            cfg = aerosmith.load_config(args.home)
        except aerosmith.ConfigError as e:
            parser.error(str(e))
        if cfg.source != aerosmith.GITHUB:
            parser.error("--home の bot の設定が source: github ではない")
        args.repository, authors = Repository(cfg.repository), cfg.issue_authors
        ledger = work_ledger.read_ledger(state_files.State(cfg.state_dir)) or ledger
    if problems:
        parser.error('--author は、login、"[bot]" の付いた login、"@me" のどれか: ' + " ".join(map(repr, args.author)))
    try:
        viewer = github.gh_user()
        names = issue_trust.trusted(authors, viewer)

        def own(number):
            return own_pulls(args.repository, ledger, work_ledger.issue_id(args.repository.full_name, number), viewer)

        if args.command == "list":
            return list_issues(args.repository, names, own)
        return read_issue(args.repository, args.number, names, own)
    except github.GhError as e:
        print(f"GitHub から全部は読めなかったので、判定していない: {e}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
