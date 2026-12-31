"""A bot home whose ledger holds issues that aerosmith took from GitHub."""
import os

from test_aerosmith import HERE, REPO, issue, key
from test_lost_workers import LostWorker  # puts scripts/ on sys.path

import work_ledger

PRECHECK = os.path.join(HERE, "precheck_from_github.py")
ONE = key(1)
LONG_AGO = "2026-12-01T00:00:00+00:00"


def github_config(workers=1, **changes):
    return dict({"source": "github", "repository": REPO, "max_parallel_workers": str(workers),
                 "issues": {"authors": ['"@me"', '"github-actions[bot]"']}}, **changes)


def branch(number, n):
    return f"aerosmith/issue-{number}-{n}"


class GitHubHome(LostWorker):
    """Issue 1 is in the ledger, and a bot opened it. One worker runs at once."""

    def setUp(self):
        super(LostWorker, self).setUp()
        self.at_once(1)
        self.workers = {}
        self.write_gh({"branches": ["main"]})
        self.save("state", dict(self.ledger(), source="github"))
        self.take_in(1)

    def at_once(self, workers):
        self.write_config(github_config(workers))

    def env(self):
        return dict(super().env(), ORCA_BOTS_ROOT=os.path.join(self.home, "bots"))

    def precheck(self):
        return self.run_script(PRECHECK)

    def take_in(self, number, title="Tests fail on main", by_bot=True):
        """Puts the issue, open, in the fake GitHub, and in the ledger as a ticket, that ticket's one task, and its goal."""
        ledger, tid = self.ledger(), key(number)
        work_ledger.add_issue(ledger, tid, issue(number), title, by_bot, LONG_AGO)
        self.save("state", ledger)
        author = ["Bot", "github-actions"] if by_bot else ["User", "owner"]
        self.edit_issue(number, state="OPEN", author=author)

    def edit_issue(self, number, **changes):
        issues = self.gh.get("issues", {})
        issues[issue(number)] = dict(issues.get(issue(number), {}), **changes)
        self.write_gh(dict(self.gh, issues=issues))

    def edit(self, part, name, **changes):
        ledger = self.ledger()
        ledger[part][name].update(changes)
        self.save("state", ledger)

    def push(self, name):
        self.write_gh(dict(self.gh, branches=[*self.gh["branches"], name]))

    def open_pr(self, url, name, **changes):
        """The worker pushes the branch and opens a draft PR from it."""
        self.push(name)
        self.edit_pr(url, **dict({"state": "OPEN", "isDraft": True, "headRefName": name, "body": "Part of #1\n"}, **changes))

    def bundle(self, bid=f"{ONE}-b1"):
        return self.ledger()["bundles"][bid]

    def work(self, dispatch="w1"):
        """The issue's first bundle has a worker at work; returns what `next` printed."""
        self.tick()
        return self.begin(dispatch)
