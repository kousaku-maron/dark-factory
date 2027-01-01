#!/usr/bin/env python3
"""The harvest tracker adapter for GitHub issues, through gh, as the GitHub account gh is logged in with (the owner).

    github_adapter.py --home DIR [--config FILE] <op>   (JSON in, JSON out)
    <op>: accounts|schema|list|get|body|find_by_url|search|self|history|set_status|append

It reads the config at FILE, by default the home's config/automations/harvest.yaml.

It answers the ops of notion_adapter.py, whose docstring has their shapes, for a config with tracker.adapter github-issues.
Exit 0 with the result; exit 1 with {"error": {"kind", "message"}}. There are two writes, each to one issue of a configured
repository: set_status closes or reopens it, and append adds one comment with APPEND_HEADING and GitHub issue or PR URLs.

- A ticket is an issue: its id is OWNER/REPO#N in lowercase, and its status one of harvest.ISSUE_STATUSES.
- list reads the issues of repositories.<repo>.issues, open or closed within window_days, and no view. More results than one
  GitHub search returns fail it, as an unread issue would look like one that is not there.
- A ticket's urls are the PRs GitHub says will close or closed the issue, and, from body, those in the comments of append. A PR
  that the issue's text or anyone else's comment names is none of them: people name a PR for many reasons.
- find_by_url finds nothing: what ties a PR to an issue is on the PR, which the precheck reads.
- history and set_status read who closed or reopened an issue from its timeline. GitHub has no mark for what was made by hand,
  so every editor counts as one who did it by hand.
- GitHub has no conditional write either: an issue that someone closes or reopens between the last read and the write is
  still overwritten.
"""
import datetime
import json
import re
import sys

import github_reads
import harvest
import model
import reading

WRITABLE = ("open", "completed", "not_planned")  # GitHub closes a duplicate only with the issue it repeats
APPEND_HEADING = "## GitHub"
PAGE = 100
EVENTS = """timelineItems(last: 100, since: %s, itemTypes: [CLOSED_EVENT, REOPENED_EVENT]) { nodes { __typename
      ... on ClosedEvent { createdAt stateReason actor { login } }
      ... on ReopenedEvent { createdAt actor { login } } } }"""
CLOSE = """mutation { closeIssue(input: {issueId: %s, stateReason: %s}) { issue { state } } }"""
REOPEN = """mutation { reopenIssue(input: {issueId: %s}) { issue { state } } }"""
COMMENT = """mutation($id: ID!, $body: String!) { addComment(input: {subjectId: $id, body: $body}) { clientMutationId } }"""


class Refused(Exception):
    """An op that sent nothing to GitHub, because what it was asked for is not harvest's to write."""


class Reader(reading.Reader):
    """The reads of this process, whose stdout is the answer: what the precheck would note fails the op."""

    def note(self, text):
        raise reading.Stop("config", f"{text}; name fewer issues in repositories.<repo>.issues")


def status_of(state, reason):
    """The status of an issue, or of the event that closed it. GitHub gives no reason for an issue closed long ago."""
    return harvest.ISSUE_OPEN if state == "OPEN" else (reason or harvest.ISSUE_COMPLETED).lower()


def ticket(node):
    prs = [f"https://github.com/{pr['repository']['nameWithOwner']}/pull/{pr['number']}"
           for pr in (node.get("closedByPullRequestsReferences") or {}).get("nodes") or [] if pr]
    return {"id": key_of(node), "url": node["url"], "title": node["title"],
            "status": status_of(node["state"], node.get("stateReason")), "urls": prs, "updated_at": node["updatedAt"],
            "in_data_source": True}


def key_of(node):
    return harvest.normalize_ticket_id(harvest.item_key(node["repository"]["nameWithOwner"], node["number"]))


def to_the_second(since):
    """GitHub gives an event's time to the second, rounded down, so an event just after `since` may seem to be before it."""
    at = model.parse_time(since)
    if not at:
        raise reading.Stop("adapter", f"no time to read the timeline from: {since!r}")
    return at.replace(microsecond=0)


def changes(node):
    """(the status the events of the timeline ended with, or None when they left the issue open or closed as it was,
    [who made them])."""
    events = [e for e in (node.get("timelineItems") or {}).get("nodes") or [] if e]
    if not events:
        return None, []
    after = [status_of("CLOSED" if e["__typename"] == "ClosedEvent" else "OPEN", e.get("stateReason")) for e in events]
    began_open, ends_open = events[0]["__typename"] == "ClosedEvent", after[-1] == harvest.ISSUE_OPEN
    who = {(e.get("actor") or {}).get("login") or "no author (deleted user)" for e in events}
    return None if began_open == ends_open else after[-1], sorted(who)


class Issues:
    def __init__(self, home, cfg):
        self.cfg, self.reader = cfg, Reader(home, cfg)

    def known(self, raw_id):
        """OWNER/REPO#N of an issue id whose repository the config names, as the config spells it, or None."""
        m = harvest.ISSUE_ID.fullmatch(str(raw_id))
        repo = self.cfg.repo(m.group(1)) if m else None
        return harvest.item_key(repo.name, int(m.group(2))) if repo else None

    def me(self):
        return self.reader.graphql("query { viewer { login } }")["viewer"]["login"]

    def list(self):
        nodes, _ = github_reads.read_searches(self.reader, self.cfg, harvest.today(), ("issue",))
        return {"tickets": list({t["id"]: t for t in map(ticket, nodes)}.values()), "complete": True}

    def get(self, ids):
        wanted = {harvest.normalize_ticket_id(i): self.known(i) for i in ids}
        nodes = github_reads.read_numbers(self.reader, self.cfg, {k for k in wanted.values() if k})
        found = {t["id"]: t for t in (ticket(n) for n in nodes if n["__typename"] == "Issue")}
        return {"tickets": [found.get(i) or {"id": i, "missing": True} for i in wanted]}

    def read(self, raw_id, fields):
        """The node of one issue with these fields, or None when it is no issue of a configured repository."""
        key = self.known(raw_id)
        if not key:
            return None
        repo, number = key.rsplit("#", 1)
        data = self.reader.graphql(f"query {{ n: {github_reads.repo_ref(repo)} {{ issueOrPullRequest(number: {number}) {{ "
                                   f"__typename ... on Issue {{ id state stateReason {fields} }} }} }} }}", missing_ok=True)
        node = (data.get("n") or {}).get("issueOrPullRequest")
        return node if node and node["__typename"] == "Issue" else None

    def body(self, ids):
        out = {}
        for raw in ids:
            node = self.read(raw, "body comments(last: 100) { nodes { viewerDidAuthor body } }")
            if node:
                own = [c["body"] for c in node["comments"]["nodes"]
                       if c["viewerDidAuthor"] and c["body"].startswith(APPEND_HEADING)]
                out[harvest.normalize_ticket_id(raw)] = {"text": node["body"], "urls": list(dict.fromkeys(
                    m.group(0) for text in own for m in harvest.GITHUB_URL.finditer(text)))}
        return {"bodies": out}

    def search(self, query, limit):
        words = re.sub(r'[":]', " ", query)  # no search qualifier comes from the text of a PR
        repos = " ".join(f"repo:{r.name}" for r in self.cfg.repositories)
        data = self.reader.graphql(*github_reads.search_query({"s": f"{repos} is:issue {words}"}, {}, ""))
        return {"tickets": [ticket(n) for n in data["s"]["nodes"] if n][:max(1, limit)]}

    def history(self, since):
        """The issues someone closed or reopened from `since`. An issue's updatedAt can be a second before the event that
        changed it, so the issues are read from a little earlier than their events."""
        start = to_the_second(since)
        updated = json.dumps((start - datetime.timedelta(minutes=1)).isoformat())
        pending, out = {f"r{i}": (r.name, "") for i, r in enumerate(self.cfg.repositories)}, {}
        while pending:
            fields = "".join(
                f"\n  {alias}: {github_reads.repo_ref(repo)} {{ issues(first: {PAGE}{after}, filterBy: {{since: {updated}}}) {{ "
                f"pageInfo {{ hasNextPage endCursor }} nodes {{ number repository {{ nameWithOwner }} "
                f"{EVENTS % json.dumps(start.isoformat())} }} }} }}" for alias, (repo, after) in pending.items())
            data, more = self.reader.graphql(f"query {{{fields}\n}}"), {}
            for alias, (repo, _) in pending.items():
                issues = data[alias]["issues"]
                for node in issues["nodes"]:
                    status, who = changes(node)
                    if who:
                        out[key_of(node)] = {"status": status, "editors": who, "by_hand": who}
                if issues["pageInfo"]["hasNextPage"]:
                    more[alias] = repo, f", after: {json.dumps(issues['pageInfo']['endCursor'])}"
            pending = more
        return {"since": start.isoformat(), "tickets": out}

    def set_status(self, raw_id, status, expected, since):
        """Closes or reopens one issue, if it still has the status `expected` and nobody closed or reopened it since
        `since`. One read gives both, just before the write."""
        if status not in WRITABLE:
            raise Refused(f"{status!r} is not a status harvest can give an issue")
        start = to_the_second(since).isoformat()
        node = self.read(raw_id, EVENTS % json.dumps(start))
        if node is None:
            raise Refused(f"{raw_id} is not an issue of a configured repository")
        now = status_of(node["state"], node.get("stateReason"))
        if now != expected:
            return {"ok": False, "status": now}
        _, who = changes(node)
        if who:
            return {"ok": False, "status": now,
                    "changed": f"the timeline shows that {', '.join(who)} closed or reopened the issue after {start}"}
        issue = json.dumps(node["id"])
        self.reader.graphql(REOPEN % issue if status == harvest.ISSUE_OPEN else CLOSE % (issue, status.upper()))
        return {"ok": True}

    def append(self, raw_id, urls):
        if not urls or not all(isinstance(u, str) and harvest.GITHUB_URL.fullmatch(u) for u in urls):
            raise Refused(f"append takes one or more GitHub issue or PR URLs, not {urls!r}")
        node = self.read(raw_id, "")
        if node is None:
            raise Refused(f"{raw_id} is not an issue of a configured repository")
        self.reader.graphql(COMMENT, {"id": node["id"], "body": "\n".join([APPEND_HEADING] + urls)})
        return {"ok": True}


def emit_error(kind, message, code=1):
    print(json.dumps({"error": {"kind": kind, "message": message}}, ensure_ascii=False))
    return code


def schema(cfg):
    return {"properties": {cfg.title_property: "title", cfg.status_property: "status", "updatedAt": "last_edited_time"},
            "status_options": list(harvest.ISSUE_STATUSES), "url_pattern": ""}


OPS = {
    "accounts": lambda i, p: {"accounts": [{"name": i.me(), "workspace": ""}]},
    "schema": lambda i, p: schema(i.cfg),
    "list": lambda i, p: i.list(),
    "get": lambda i, p: i.get(p.get("ids") or []),
    "body": lambda i, p: i.body(p.get("ids") or []),
    "find_by_url": lambda i, p: {"ids": {}},
    "search": lambda i, p: i.search(str(p.get("query", "")), int(p.get("limit") or 5)),
    "self": lambda i, p: {"user_id": i.me()},
    "history": lambda i, p: i.history(p.get("since")),
    "set_status": lambda i, p: i.set_status(str(p.get("id") or ""), str(p.get("status") or ""), str(p.get("from") or ""),
                                            p.get("since")),
    "append": lambda i, p: i.append(str(p.get("id") or ""), p.get("urls")),
}


def main(argv):
    home, rest = harvest.home_arg(argv)
    config, rest = harvest.config_arg(rest)
    if len(rest) != 1 or rest[0] not in OPS:
        return harvest.usage_exit(f"usage: github_adapter.py --home DIR [--config FILE] {'|'.join(OPS)}")
    try:
        cfg = harvest.load_config(home, config)
    except harvest.ConfigError as e:
        return emit_error("config", str(e))
    if not cfg.issue_tickets:
        return emit_error("config", f"the tickets are not GitHub issues (tracker.adapter: {cfg.adapter})")
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except ValueError as e:
        return emit_error("usage", f"stdin is not JSON: {e}", 2)
    try:
        result = OPS[rest[0]](Issues(home, cfg), payload)
    except reading.Stop as e:
        return emit_error(e.kind, e.message)
    except Refused as e:
        return emit_error("refused", str(e))
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
