"""Whether aerosmith takes an issue, and why not: whose words an AI worker may follow. In doubt, it does not take one.

    names = trusted(authors, viewer)
    verdict = judge(issue, closers, mentions, names, account(assignee, viewer))

authors are what orca/lib/pr_authors.py parsed, assignee is written like one of them or "" for none, and viewer is
the user gh is logged in as. Whether somebody changed an issue later is not looked at: only people with write access can
change the issue of another, and they are trusted.

It reads nothing itself. It takes the GraphQL nodes as GitHub gives them, read with the *_FIELDS below, and indexes them,
so that a query that lost a field raises KeyError here instead of trusting somebody. Python standard library only.
"""
from __future__ import annotations

import dataclasses

import aerosmith  # noqa: F401  (puts orca/lib on sys.path)
from closing_refs import closing_refs, part_refs
from pr_authors import ME

ACTOR = "{ __typename login }"  # null for a deleted account
ISSUE_FIELDS = f"""number state title body updatedAt author {ACTOR} repository {{ nameWithOwner }}
  assignedActors(first: 100) {{ nodes {{ ... on Actor {ACTOR} }} }}"""
PULL_FIELDS = f"url state body updatedAt author {ACTOR} repository {{ nameWithOwner }} headRepository {{ nameWithOwner }}"

TAKE, WAIT, IGNORE = "take", "wait", "ignore"
# Why an issue is not taken. UNLISTED: its author is not listed.
UNLISTED, CLOSED, UNASSIGNED, PULL_OPEN = "unlisted", "closed", "unassigned", "pull_open"
REASONS = {UNLISTED, CLOSED, UNASSIGNED, PULL_OPEN}


@dataclasses.dataclass(frozen=True)
class Verdict:
    action: str
    reasons: tuple = ()  # none for TAKE, one for IGNORE, and all that hold for WAIT
    pulls: tuple = ()    # the URLs of the pull requests behind PULL_OPEN


def action_for(reasons):
    return IGNORE if UNLISTED in reasons else WAIT if reasons else TAKE


def account(name, viewer):
    """The account that a name in the config stands for, as is_listed compares it."""
    return (viewer if name == ME else name).lower()


def trusted(authors, viewer):
    return frozenset(account(author, viewer) for author in authors)


def actor_name(actor):
    """The name an author list has for this actor, or None for one that no list can name."""
    if actor is None:
        return None
    return {"User": actor["login"], "Bot": f"{actor['login']}[bot]"}.get(actor["__typename"])


def is_listed(actor, names):
    name = actor_name(actor)
    return name is not None and name.lower() in names


def _is_assigned(issue, assignee):
    """Whether assignee is one of those whom GitHub names. A null list or a null in it names nobody."""
    actors = issue["assignedActors"]
    return actors is not None and any(is_listed(actor, {assignee}) for actor in actors["nodes"] or ())


def judge(issue, closers, mentions, names, assignee):
    """closers are the pull requests that GitHub links as closing the issue, mentions those whose text names it.
    With "" as the assignee, it does not matter who is assigned."""
    if not is_listed(issue["author"], names):
        return Verdict(action_for((UNLISTED,)), (UNLISTED,))
    repository = issue["repository"]["nameWithOwner"]
    key = f"{repository}#{issue['number']}".lower()
    pulls = [p["url"] for p in closers if _counts(p, repository, names)]
    pulls += [p["url"] for p in mentions if _counts(p, repository, names) and key in worked_on(p)]
    reasons = tuple(reason for reason, holds in ((CLOSED, issue["state"] != "OPEN"),
                                                 (UNASSIGNED, assignee and not _is_assigned(issue, assignee)),
                                                 (PULL_OPEN, pulls)) if holds)
    return Verdict(action_for(reasons), reasons, tuple(dict.fromkeys(pulls)))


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
    return pull["state"] == "OPEN" and can_hold_up(pull, repository, names)


def can_hold_up(pull, repository, names):
    """Whether pull holds up an issue of repository while it is open and works on it. One by a listed person always does.
    Any other does only from a branch of repository itself: anybody can open one from a fork or in a repository of their
    own, and can have a listed bot open one there."""
    if is_listed(pull["author"], names) and pull["author"]["__typename"] == "User":
        return True
    return is_from_no_fork(pull) and pull["repository"]["nameWithOwner"].lower() == repository.lower()


def worked_on(pull):
    """The issues, as lowercase OWNER/REPO#N, that the text of pull says it closes or is a part of."""
    where, body = pull["repository"]["nameWithOwner"], pull["body"]
    return {ref.lower() for ref in closing_refs(where, body) + part_refs(where, body)}
