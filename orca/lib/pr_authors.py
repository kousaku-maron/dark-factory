"""Whose pull requests an Automation takes, out of the `authors` list of its config.

    search = f"is:pr is:open {search_terms(authors)}"
    nodes = keep_wanted(nodes, authors, viewer)

"@me" is the user gh is logged in as, called the viewer here, and "dependabot[bot]" a bot. `keep_wanted` takes the
PullRequest nodes that search found, with `isCrossRepository` and AUTHOR_FIELDS. Python standard library only.
"""
from __future__ import annotations

import re

ME = "@me"
DEFAULT_AUTHORS = (ME,)
# No wildcard and no space, so that an entry cannot add anything else to the search.
AUTHOR_PATTERN = r"^(?:@me|[A-Za-z0-9][A-Za-z0-9_-]*(?:\[bot\])?)$"
AUTHOR_FIELDS = "author { __typename login }"


def parse_authors(value, problems):
    """The authors as a tuple, "@me" alone when value is None. What is wrong with value goes to problems."""
    if value is None:
        return DEFAULT_AUTHORS
    if not isinstance(value, list) or not value:
        problems.append(f"authors: must be a non-empty list, not {value!r}")
        return DEFAULT_AUTHORS
    bad = [a for a in value if not isinstance(a, str) or not re.fullmatch(AUTHOR_PATTERN, a)]
    problems.extend(f'authors: must be "@me", a GitHub login, or a login with "[bot]", not {a!r}' for a in bad)
    return DEFAULT_AUTHORS if bad else tuple(value)


def search_terms(authors):
    """The terms for GitHub's search, which takes a pull request that one of them matches."""
    return " ".join(f"author:{author}" for author in authors)


def keep_wanted(nodes, authors, viewer):
    """The nodes whose code may run here. A fork counts only when it is the viewer's own: anybody can push to a fork, and
    a worker runs the code of the pull request on the owner's computer."""
    if set(authors) == {ME}:
        return nodes
    listed = {author.lower() for author in authors}

    def is_wanted(node):
        author = node.get("author")
        if not author:
            return False
        login = author["login"].lower()
        if ME in listed and login == viewer.lower():
            return True
        name = f"{login}[bot]" if author["__typename"] == "Bot" else login
        return name in listed and node.get("isCrossRepository") is False

    return [node for node in nodes if is_wanted(node)]
