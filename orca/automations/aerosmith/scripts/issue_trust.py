"""Whether aerosmith takes an issue, and why not: whose words an AI worker may follow. In doubt, it does not take one.

    names = trusted(authors, viewer)
    verdict = judge(issue, closers, mentions, names)

authors are what orca/lib/pr_authors.py parsed, and viewer is the user gh is logged in as. It reads nothing itself. It
takes the GraphQL nodes as GitHub gives them, read with the *_FIELDS below, and indexes them, so that a query that lost
a field raises KeyError here instead of trusting somebody. Python standard library only.
"""
from __future__ import annotations

import dataclasses

import aerosmith  # noqa: F401  (puts orca/lib on sys.path)
import issue_marks
from closing_refs import closing_refs, part_refs
from pr_authors import ME

ACTOR = "{ __typename login }"  # null for a deleted account
_TEXT_FIELDS = f"""author {ACTOR} body lastEditedAt
  userContentEdits(first: 100) {{ pageInfo {{ hasNextPage }} nodes {{ editor {ACTOR} }} }}"""
COMMENT_FIELDS = f"{_TEXT_FIELDS} createdAt"
ISSUE_FIELDS = f"""number state title repository {{ nameWithOwner }} {_TEXT_FIELDS}
  renames: timelineItems(first: 100, itemTypes: [RENAMED_TITLE_EVENT]) {{
    pageInfo {{ hasNextPage }} nodes {{ ... on RenamedTitleEvent {{ actor {ACTOR} }} }} }}
  assignedActors(first: 1) {{ totalCount }}"""
PULL_FIELDS = f"url state body author {ACTOR} repository {{ nameWithOwner }} headRepository {{ nameWithOwner }}"

TAKE, WAIT, IGNORE = "take", "wait", "ignore"
# Why an issue is not taken. The author, or somebody who changed the text, is not listed; or not every change was read.
UNLISTED, EDITED, EDITS_UNREAD = "unlisted", "edited", "edits_unread"
MARKED, CLOSED, ASSIGNED, PULL_OPEN = "marked", "closed", "assigned", "pull_open"


@dataclasses.dataclass(frozen=True)
class Verdict:
    action: str
    reasons: tuple = ()  # none for TAKE, one for IGNORE, and all that hold for WAIT
    pulls: tuple = ()    # the URLs of the pull requests behind PULL_OPEN


def trusted(authors, viewer):
    return frozenset((viewer if author == ME else author).lower() for author in authors)


def actor_name(actor):
    """The name an author list has for this actor, or None for one that no list can name."""
    if actor is None:
        return None
    return {"User": actor["login"], "Bot": f"{actor['login']}[bot]"}.get(actor["__typename"])


def is_listed(actor, names):
    name = actor_name(actor)
    return name is not None and name.lower() in names


def issue_problem(issue, names):
    """Why the title and the body of an issue are not to be followed, or None. One change by somebody who is not listed
    is enough, whoever changed the text after that."""
    return _text_problem(issue, [(issue["userContentEdits"], "editor"), (issue["renames"], "actor")], names)


def comment_problem(comment, names):
    """The same for the body of a comment."""
    return _text_problem(comment, [(comment["userContentEdits"], "editor")], names)


def _text_problem(node, history, names):
    if not is_listed(node["author"], names):
        return UNLISTED
    edits = node["userContentEdits"]
    unread = node["lastEditedAt"] is not None and (edits is None or not edits["nodes"])
    for changes, by in history:
        if changes is None or changes["nodes"] is None:
            unread = True
            continue
        if any(change is not None and not is_listed(change[by], names) for change in changes["nodes"]):
            return EDITED
        unread = unread or None in changes["nodes"] or changes["pageInfo"]["hasNextPage"] is not False
    return EDITS_UNREAD if unread else None


def judge(issue, closers, mentions, names):
    """closers are the pull requests that GitHub links as closing the issue, mentions those whose text names it."""
    if not is_listed(issue["author"], names):
        return Verdict(IGNORE, (UNLISTED,))
    if issue_marks.is_marked(issue["body"]):
        return Verdict(IGNORE, (MARKED,))
    repository = issue["repository"]["nameWithOwner"]
    key = f"{repository}#{issue['number']}".lower()
    pulls = [p["url"] for p in closers if _counts(p, repository, names)]
    pulls += [p["url"] for p in mentions if _counts(p, repository, names) and _works_on(p, key)]
    problem = issue_problem(issue, names)
    reasons = [reason for reason, holds in ((CLOSED, issue["state"] != "OPEN"),
                                            (ASSIGNED, issue["assignedActors"]["totalCount"] != 0),
                                            (PULL_OPEN, pulls), (problem, problem)) if holds]
    return Verdict(WAIT if reasons else TAKE, tuple(reasons), tuple(dict.fromkeys(pulls)))


def is_from_no_fork(pull):
    """Whether pull goes from a branch of its repository itself, which takes write access."""
    head = pull["headRepository"]  # null once the fork is deleted
    return head is not None and head["nameWithOwner"].lower() == pull["repository"]["nameWithOwner"].lower()


def is_own_pull(pull, viewer):
    """Whether pull is one a worker may go on with: opened by viewer, the user gh is logged in as, and from no fork. The
    name of its branch does not tell, because a fork can have a branch of the same name."""
    author = pull["author"]
    return (is_from_no_fork(pull) and author is not None and author["__typename"] == "User"
            and author["login"].lower() == viewer.lower())


def _counts(pull, repository, names):
    """Whether pull is open and can hold up an issue of repository. One by a listed person always counts. Any other
    counts only from a branch of repository itself: anybody can open one from a fork or in a repository of their own, and
    can have a listed bot open one there."""
    if pull["state"] != "OPEN":
        return False
    if is_listed(pull["author"], names) and pull["author"]["__typename"] == "User":
        return True
    return is_from_no_fork(pull) and pull["repository"]["nameWithOwner"].lower() == repository.lower()


def _works_on(pull, key):
    where, body = pull["repository"]["nameWithOwner"], pull["body"]
    return key in (ref.lower() for ref in closing_refs(where, body) + part_refs(where, body))
