#!/usr/bin/env python3
"""A fake `gh` for the tests of issues.py: `gh api user`, and `gh api graphql` from a JSON fixture. It runs the query it
is given, so an answer holds the fields that were asked for and nothing else.

    FAKE_GH_FIXTURE=gh.json fake_gh_graphql.py api graphql -f query=... -f owner=... -F number=1

The fixture holds:
- "me": the gh user's login.
- "repository": the one repository there is, with the field names of GitHub's GraphQL. A list is a connection. A null in
  it is a null node. A timeline event has its "__typename". A field the fixture lacks fails the call.
- "pulls": the pull requests that `resource(url:)` finds. One that is not there is null, without an error, as on GitHub.
- "page_size" (default 100): the most nodes a page of any connection holds, whatever `first` says.
- "broken" {"issue", "field", "exit", "stderr", "silent"}: that field of that issue is null in every answer that asks for
  it, and "errors" says so unless "silent" is true, with that exit code and stderr. The rest of the data is there all the
  same, as with the real gh.
Each call is appended to FAKE_GH_LOG as one JSON line {"argv", "stdout"}.
"""
import json
import os
import re
import sys

INTERFACES = {"Actor": ("User", "Bot", "Mannequin", "Organization")}
TOKEN = re.compile(r"\s*(\.\.\.|\$?[A-Za-z_]\w*|\d+|[{}()\[\]:!])[\s,]*")


class Query:
    """The selection of a query, parsed into [(alias, name, arguments, selection)] and [(None, type, {}, selection)] for
    an inline fragment."""

    def __init__(self, text, variables):
        self.tokens, at = [], 0
        while at < len(text.rstrip()):
            m = TOKEN.match(text, at)
            if not m:
                raise ValueError(f"cannot read the query at {text[at:at + 20]!r}")
            self.tokens.append(m.group(1))
            at = m.end()
        self.variables = variables
        declared, _, used = text.partition("{")
        if set(re.findall(r"\$\w+", declared)) != set(re.findall(r"\$\w+", used)):
            raise ValueError("a variable is declared and not used, or used and not declared")
        if self.take() != "query":
            raise ValueError("not a query")
        while self.tokens[0] != "{":
            self.take()
        self.selection = self.fields()

    def take(self, wanted=None):
        token = self.tokens.pop(0)
        if wanted not in (None, token):
            raise ValueError(f"{wanted} expected, not {token}")
        return token

    def fields(self):
        out = []
        self.take("{")
        while self.tokens[0] != "}":
            name = self.take()
            if name == "...":
                self.take("on")
                out.append((None, self.take(), {}, self.fields()))
                continue
            alias = name
            if self.tokens[0] == ":":
                self.take()
                name = self.take()
            arguments = self.arguments(")") if self.tokens[0] == "(" else {}
            out.append((alias, name, arguments, self.fields() if self.tokens[0] == "{" else None))
        self.take("}")
        return out

    def arguments(self, end):
        out = {}
        self.take()
        while self.tokens[0] != end:
            name = self.take()
            self.take(":")
            out[name] = self.value()
        self.take(end)
        return out

    def value(self):
        if self.tokens[0] == "{":
            return self.arguments("}")
        if self.tokens[0] == "[":
            self.take()
            out = []
            while self.tokens[0] != "]":
                out.append(self.value())
            self.take("]")
            return out
        token = self.take()
        return self.variables.get(token[1:]) if token[0] == "$" else int(token) if token.isdigit() else token


class Answer:
    def __init__(self, fixture):
        self.fixture, self.errors, self.asked_issue = fixture, [], None
        broken = fixture.get("broken", {})
        self.broken = broken.get("issue"), broken.get("field")

    def select(self, node, selection):
        out = {}
        for alias, name, arguments, inner in selection:
            if alias is None:
                out.update(self.select(node, inner) if node["__typename"] in INTERFACES.get(name, (name,)) else {})
            elif (self.asked_issue, name) == self.broken:
                out[alias] = None
                self.errors.append({"message": f"Something went wrong with {name}"})
            else:
                out[alias] = self.field(node, name, arguments, inner)
        return out

    def field(self, node, name, arguments, inner):
        if name == "repository" and "owner" in arguments:
            asked = f"{arguments['owner']}/{arguments['name']}"
            found = [node[name]] if node[name]["nameWithOwner"].lower() == asked.lower() else []
        elif name == "resource":
            found = [p for p in node.get("pulls", []) if p["url"] == arguments["url"]]
            return self.select(found[0], inner) if found else None
        elif name == "issue":
            self.asked_issue = arguments["number"]
            found = [i for i in node["issues"] if i and i["number"] == arguments["number"]]
        elif isinstance(node[name], list):
            return self.connection(node[name], arguments, inner)
        elif inner is None or node[name] is None:
            return node[name]
        else:
            return self.select(node[name], inner)
        if not found:
            self.errors.append({"message": f"Could not resolve the {name}"})
            return None
        return self.select(found[0], inner)

    def connection(self, items, arguments, inner):
        [wanted] = [arguments[end] for end in ("first", "last") if end in arguments]
        if not 1 <= wanted <= 100:
            raise ValueError("first or last must be 1 to 100")
        types = ["".join(word.title() for word in t.split("_")) for t in arguments.get("itemTypes", [])]
        items = [i for i in items if i is None or ((not types or i["__typename"] in types)
                                                   and i.get("state") in arguments.get("states", [i.get("state")])
                                                   and i.get("headRefName") == arguments.get("headRefName",
                                                                                             i.get("headRefName")))]
        if "orderBy" in arguments:
            items.sort(key=lambda i: i["number"] if i else 0, reverse=arguments["orderBy"]["direction"] == "DESC")
        size = min(wanted, self.fixture.get("page_size", 100))
        start = (max(len(items) - size, 0) if "last" in arguments
                 else int((arguments.get("after") or "cursor-0").split("-")[1]))
        end = start + size
        whole = {"totalCount": len(items), "nodes": items[start:end],
                 "pageInfo": {"hasNextPage": end < len(items), "endCursor": f"cursor-{end}"}}
        return {alias: [i and self.select(i, below) for i in whole[name]] if name == "nodes"
                else self.select(whole[name], below) if below else whole[name] for alias, name, _, below in inner}


def graphql(fixture, argv):
    """(the answer to an `api graphql` call for the fixture, without its errors; those errors)."""
    given = {}
    for flag, pair in zip(argv[2::2], argv[3::2]):
        name, _, value = pair.partition("=")
        given[name] = {"-f": str, "-F": int}[flag](value)
    answer = Answer(fixture)
    return {"data": answer.select(fixture, Query(given.pop("query"), given).selection)}, answer.errors


def main(argv):
    with open(os.environ["FAKE_GH_FIXTURE"], encoding="utf-8") as f:
        fixture = json.load(f)
    code, stderr = 0, ""
    if argv == ["api", "user"]:
        said = {"login": fixture["me"]}
    elif argv[:2] == ["api", "graphql"]:
        said, errors = graphql(fixture, argv)
        if errors:
            broken = fixture.get("broken", {})
            if not broken.get("silent"):
                said["errors"] = errors
            code, stderr = broken.get("exit", 1), broken.get("stderr", f"gh: {errors[0]['message']}")
    else:
        raise ValueError(f"no answer for {argv}")
    said = json.dumps(said, ensure_ascii=False)
    with open(os.environ["FAKE_GH_LOG"], "a", encoding="utf-8") as f:
        f.write(json.dumps({"argv": argv, "stdout": said}) + "\n")
    print(said)
    if stderr:
        print(stderr, file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
