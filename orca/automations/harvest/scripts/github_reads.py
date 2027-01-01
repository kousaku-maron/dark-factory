"""Reads the issues and PRs of a precheck run from GitHub: the ones in scope, the ones they or a ticket name, and the
parents of stacked PRs. Where the tickets are issues, github_adapter.py reads the issues in scope with the same searches,
and a run reads only PRs as items. Writes nothing. Python standard library only.
"""
import datetime
import json

import harvest
import model
import reading

PAGE = 100         # search results per call, newest first
SEARCH_CAP = 1000  # GitHub returns no more results than this for one search
BATCH = 50         # aliases per by-number or parent query
PARENT_DEPTH = 3   # PRs stacked deeper than this are unknown
ISSUE_FIELDS = """__typename number url title state stateReason closedAt updatedAt body author { login }
      repository { nameWithOwner }
      closedByPullRequestsReferences(first: 10, includeClosedPrs: true) {
        nodes { number state repository { nameWithOwner } } }"""
PR_FIELDS = """__typename number url title state isDraft baseRefName headRefName headRefOid mergedAt closedAt updatedAt body
      author { login } repository { nameWithOwner }
      closingIssuesReferences(first: 10) { nodes { number repository { nameWithOwner } } }"""
ITEM_FIELDS = f"... on Issue {{ {ISSUE_FIELDS} }}\n      ... on PullRequest {{ {PR_FIELDS} }}"


def split_repo(repo):
    return repo.split("/", 1)


def repo_ref(repo):
    owner, name = split_repo(repo)
    return f'repository(owner: {json.dumps(owner)}, name: {json.dumps(name)})'


def window_start(repo, today):
    return (datetime.date.fromisoformat(today) - datetime.timedelta(days=repo.window_days)).isoformat()


def search_alias(i, is_pr, is_open):
    """The alias of the search for these items of the i-th repository."""
    return f"s{i}{'pr' if is_pr else 'issue'}{'open' if is_open else 'closed'}"


def searches(cfg, today, kinds):
    """{alias: search string} for the in-scope items of these kinds ("issue", "pr") of every repository."""
    out = {}
    for i, r in enumerate(cfg.repositories):
        since = window_start(r, today)
        for kind, quals in (("issue", r.issues), ("pr", r.prs)):
            if not quals or kind not in kinds:
                continue
            base = f"repo:{r.name} is:{kind} {quals} archived:false sort:updated-desc"
            out[search_alias(i, kind == "pr", True)] = f"{base} is:open"
            out[search_alias(i, kind == "pr", False)] = f"{base} is:closed closed:>={since}"
    return out


def search_query(qs, after, checks):
    """(query, variables) running each search in `qs` from its cursor in `after`, or from the first page."""
    params = [f"${a}: String!" for a in qs] + [f"${a}_after: String!" for a in qs if after.get(a)]
    found = "".join(f"\n  {a}: search(query: ${a}, type: ISSUE, first: {PAGE}"
                    f"{f', after: ${a}_after' if after.get(a) else ''}) "
                    f"{{ issueCount pageInfo {{ hasNextPage endCursor }} nodes {{ {ITEM_FIELDS} }} }}" for a in qs)
    variables = dict(qs, **{f"{a}_after": after[a] for a in qs if after.get(a)})
    head = "query(" + ", ".join(params) + ")" if params else "query"
    return f"{head} {{\n  rateLimit {{ cost }}{checks}{found}\n}}", variables


def read_searches(reader, cfg, today, kinds):
    """([node], {alias: the oldest updatedAt it returned} of the searches with more than SEARCH_CAP results) of every issue
    or PR of these kinds that the configured searches return, page by page."""
    aliases = {f"r{i}": r.name for i, r in enumerate(cfg.repositories)}
    checks = "".join(f"\n  {a}: {repo_ref(r)} {{ nameWithOwner }}" for a, r in aliases.items())
    pending, after = searches(cfg, today, kinds), {}
    found, capped = [], {}
    while checks or pending:  # the first call also checks that each repository exists
        query, variables = search_query(pending, after, checks)
        data = reader.graphql(query, variables, repo_aliases=aliases if checks else None)
        checks, more = "", {}
        for alias, q in pending.items():
            result = data.get(alias) or {}
            if not after.get(alias) and (result.get("issueCount") or 0) > SEARCH_CAP:
                reader.note(f"{q!r} has {result['issueCount']} results; GitHub returns the {SEARCH_CAP} most recently "
                            "updated, so older ones were not read")
                capped[alias] = ""
            nodes = result.get("nodes") or []
            if alias in capped and nodes:
                capped[alias] = nodes[-1].get("updatedAt") or ""
            found += [node for node in nodes if node and "number" in node and not excluded(cfg, node)]
            page = result.get("pageInfo") or {}
            if page.get("hasNextPage"):
                if not page.get("endCursor"):
                    raise reading.Stop("api", f"GitHub says {q!r} has more results but gives no endCursor to read them")
                more[alias], after[alias] = q, page["endCursor"]
        pending = more
    return found, capped


def read_scope(reader, cfg, today):
    """({key: Item}, {key: body}, the capped searches of read_searches) of every item in scope."""
    nodes, capped = read_searches(reader, cfg, today, ("pr",) if cfg.issue_tickets else ("issue", "pr"))
    items, bodies = {}, {}
    for node in nodes:
        it = reader.item(node, in_scope=True)
        items[it.key], bodies[it.key] = it, node.get("body") or ""
    return items, bodies, capped


def excluded(cfg, node):
    repo = cfg.repo(node["repository"]["nameWithOwner"])
    return node.get("__typename") == "PullRequest" and int(node["number"]) in repo.exclude_prs


def read_numbers(reader, cfg, keys):
    """The GraphQL nodes of these issue or PR keys, read by number; keys that do not exist are left out."""
    out = []
    keys = sorted(keys)
    for start in range(0, len(keys), BATCH):
        chunk = keys[start:start + BATCH]
        fields = "".join(
            f"\n  n{j}: {repo_ref(k.rsplit('#', 1)[0])} {{ issueOrPullRequest(number: {k.rsplit('#', 1)[1]}) "
            f"{{ {ITEM_FIELDS} }} }}" for j, k in enumerate(chunk))
        data = reader.graphql(f"query {{\n  rateLimit {{ cost }}{fields}\n}}", missing_ok=True)
        for j in range(len(chunk)):
            node = ((data.get(f"n{j}") or {}).get("issueOrPullRequest"))
            if node and not excluded(cfg, node):
                out.append(node)
    return out


def left_unread(cfg, today, capped, node):
    """Whether the searches leave this issue or PR out for its age alone: it closed before the window, or its search has
    more than SEARCH_CAP results and returned only newer ones. Any other that they do not return does not match them."""
    i, repo = next(((i, r) for i, r in enumerate(cfg.repositories)
                    if r.name.lower() == node["repository"]["nameWithOwner"].lower()), (None, None))
    is_pr, is_open = node["__typename"] == "PullRequest", node["state"] == "OPEN"
    if repo is None or not (repo.prs if is_pr else repo.issues):
        return False
    if not is_open and node["closedAt"][:10] < window_start(repo, today):
        return True
    alias = search_alias(i, is_pr, is_open)
    return alias in capped and (node.get("updatedAt") or "") <= capped[alias]


def read_waiting(reader, cfg, today, waiting, capped, items, bodies):
    """Adds to items and bodies those of `waiting`, {key: whether to take it as in scope}, that the searches left unread."""
    have = {k.lower() for k in items}
    scoped = {k.lower(): in_scope for k, in_scope in waiting.items()}
    for node in read_numbers(reader, cfg, {k for k in waiting if k.lower() not in have
                                           and cfg.repo(k.rsplit("#", 1)[0])}):
        if left_unread(cfg, today, capped, node):
            key = harvest.item_key(node["repository"]["nameWithOwner"], node["number"])
            items[key] = reader.item(node, in_scope=scoped.get(key.lower(), False))
            bodies[key] = node.get("body") or ""


def read_parents(reader, cfg, items):
    """{(repo lowercased, head branch): [PR]} for every PR a merged PR went into, PARENT_DEPTH deep."""
    parents = {}
    for it in items.values():
        if it.is_pr:
            parents.setdefault((it.repo.lower(), it.head), []).append(it)
    if not cfg.follow_parent_pr:
        return parents
    asked, frontier = set(), [it for it in items.values() if it.is_pr]
    for _ in range(PARENT_DEPTH):
        need = sorted({(p.repo, p.base) for p in frontier if p.state == "MERGED"
                       and not model.is_landed_base(cfg, p.base) and (p.repo.lower(), p.base) not in parents
                       and (p.repo.lower(), p.base) not in asked})
        if not need:
            break
        asked.update((r.lower(), b) for r, b in need)
        frontier = []
        for start in range(0, len(need), BATCH):
            chunk = need[start:start + BATCH]
            fields = "".join(
                f"\n  p{j}: {repo_ref(repo)} {{ pullRequests(headRefName: {json.dumps(base)}, first: 5, "
                f"states: [OPEN, CLOSED, MERGED], orderBy: {{field: UPDATED_AT, direction: DESC}}) "
                f"{{ nodes {{ {PR_FIELDS} }} }} }}" for j, (repo, base) in enumerate(chunk))
            data = reader.graphql(f"query {{\n  rateLimit {{ cost }}{fields}\n}}", missing_ok=True)
            for j in range(len(chunk)):
                for node in ((data.get(f"p{j}") or {}).get("pullRequests") or {}).get("nodes") or []:
                    pr = reader.item(node, in_scope=False)
                    parents.setdefault((pr.repo.lower(), pr.head), []).append(pr)
                    frontier.append(pr)
    return parents


def known_keys(cfg, decisions, observed, items, tickets):
    """Item keys to read besides the search: items linked to a ticket or named in a listed ticket, and the
    issues and PRs that in-scope items name, unless the issues are the tickets."""
    keys = {k for k, d in decisions.get("links", {}).items() if d.get("ticket")} | set(observed.get("links", {}))
    keys |= harvest.github_keys(u for t in tickets.values() for u in t.urls)
    if not cfg.issue_tickets:
        for it in items.values():
            keys.update(it.closes + it.closers)
    have = {k.lower() for k in items}
    return {k for k in keys if k.lower() not in have and cfg.repo(k.rsplit("#", 1)[0])}


def read_universe(reader, cfg, decisions, observed, tickets, today, waiting):
    items, bodies, capped = read_scope(reader, cfg, today)
    read_waiting(reader, cfg, today, waiting, capped, items, bodies)
    cached = {k.lower(): model.Item.from_dict(d) for k, d in (observed.get("items") or {}).items()}
    fetch = set()
    for key in known_keys(cfg, decisions, observed, items, tickets):
        hit = cached.get(key.lower())
        if hit and hit.terminal:
            items[hit.key] = hit
        else:
            fetch.add(key)
    if fetch:
        read = [reader.item(node, in_scope=False) for node in read_numbers(reader, cfg, fetch)]
        items.update({it.key: it for it in read})
    return items, bodies
