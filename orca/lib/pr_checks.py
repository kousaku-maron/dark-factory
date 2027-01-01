"""All checks of the head commit of a pull request, however many there are.

    query = f"... commits(last: 1) {{ nodes {{ commit {{ {ROLLUP_FIELDS} }} }} }} ..."
    complete_contexts(pr_nodes, graphql)
    contexts = head_contexts(node)

GitHub gives at most 100 checks at once, and those that Automations wrote (commit_status.py) are among them. So a reader
that stops there can miss a failure. The PullRequest nodes need `url`, `headRefOid`, and `repository.nameWithOwner` too.
Python standard library only.
"""
from __future__ import annotations

PAGE = 100
RUNNING_STATES = {"PENDING", "EXPECTED"}
GOOD_CONCLUSIONS = {"SUCCESS", "NEUTRAL", "SKIPPED"}
CONTEXTS = """pageInfo { hasNextPage endCursor } nodes { __typename
          ... on CheckRun { name conclusion status startedAt detailsUrl
            checkSuite { status conclusion app { slug } workflowRun { event workflow { name } } } }
          ... on StatusContext { context state description targetUrl } }"""
ROLLUP_FIELDS = f"statusCheckRollup {{ contexts(first: {PAGE}) {{ {CONTEXTS} }} }}"


class ChecksUnread(Exception):
    """GitHub did not give all checks, so nothing can be judged from them."""


def _connection(node):
    commits = [n for n in (node.get("commits") or {}).get("nodes") or [] if n]
    rollup = (commits[-1].get("commit") or {}).get("statusCheckRollup") if commits else None
    return (rollup or {}).get("contexts")


def head_contexts(node):
    """The checks of a PR node's latest commit, with the marks of Automations."""
    return [c for c in (_connection(node) or {}).get("nodes") or [] if c]


def newest_runs(contexts):
    """The contexts without the check runs that a later one replaces, as GitHub's own page shows them: a check of the same
    name, app, and workflow, for the same event. Of two that began at once, or without a time, both stay."""
    began = {}

    def check_of(c):
        suite = c.get("checkSuite") or {}
        run = suite.get("workflowRun") or {}
        return c.get("name"), (suite.get("app") or {}).get("slug"), (run.get("workflow") or {}).get("name"), run.get("event")

    runs = [c for c in contexts if c.get("__typename") == "CheckRun"]
    for c in runs:
        began[check_of(c)] = max(began.get(check_of(c), ""), c.get("startedAt") or "")
    return [c for c in contexts if c.get("__typename") != "CheckRun" or (c.get("startedAt") or "") == began[check_of(c)]]


def is_running(c):
    return c.get("status") != "COMPLETED" if c.get("__typename") == "CheckRun" else c.get("state") in RUNNING_STATES


def in_cancelled_run(c):
    """Whether the check is a job of a GitHub Actions run that was cancelled as a whole. Such a job can still have failed,
    as one that collects the results of the others does. The suite of another app is no run, so it does not count."""
    suite = c.get("checkSuite") or {}
    return bool(suite.get("workflowRun")) and suite.get("conclusion") == "CANCELLED"


def unsuccessful(contexts):
    """The checks that ended without success and that no later run replaces. A cancelled run is one."""
    def is_good(c):
        return (c.get("conclusion") in GOOD_CONCLUSIONS if c.get("__typename") == "CheckRun" else
                c.get("state") == "SUCCESS")
    return [c for c in newest_runs(contexts) if not is_running(c) and not is_good(c)]


def complete_contexts(pr_nodes, graphql):
    """Adds to each PR node the checks after its first page. graphql(query) returns the data of a query, and one call
    reads the next page of every PR that has one."""
    checks = [(node, _connection(node)) for node in pr_nodes]
    while unread := [(node, known) for node, known in checks if known and known["pageInfo"]["hasNextPage"]]:
        query = ""
        for i, (node, known) in enumerate(unread):
            owner, name = node["repository"]["nameWithOwner"].split("/", 1)
            query += (
                f'\n  p{i}: repository(owner: "{owner}", name: "{name}") {{ object(oid: "{node["headRefOid"]}") {{'
                f' ... on Commit {{ statusCheckRollup {{'
                f' contexts(first: {PAGE}, after: "{known["pageInfo"]["endCursor"]}") {{ {CONTEXTS} }}'
                " } } } }")
        data = graphql(f"query {{{query}\n}}")
        for i, (node, known) in enumerate(unread):
            rollup = ((data.get(f"p{i}") or {}).get("object") or {}).get("statusCheckRollup")
            if not rollup:
                raise ChecksUnread(f"GitHub did not give the rest of the checks of {node['url']}")
            known["nodes"] += rollup["contexts"]["nodes"]
            known["pageInfo"] = rollup["contexts"]["pageInfo"]
