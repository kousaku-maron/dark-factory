#!/usr/bin/env python3
"""A stand-in for gh that answers the GraphQL questions of github_read.blood from the world of fake_world.py, whose objects
have the fields of GitHub's schema, and gives the answer to the jq of the call. A list of the world is a connection. The world
also has the token of each login of gh, the logins that GitHub hides the repository from, and the call that is slow."""
import json
import os
import re
import subprocess
import sys
import time

import fake_world

TOKEN = re.compile(r'\s*(\.\.\.|"(?:[^"\\]|\\.)*"|[A-Za-z_]\w*|-?\d+|[{}()\[\]:,])[\s,]*')
MOST = 100  # GitHub refuses to give more at once
given = [0]  # the entries of all lists


class Query:
    def __init__(self, text):
        self.tokens, at = [], 0
        while at < len(text.rstrip()):
            found = TOKEN.match(text, at)
            assert found, f"no GraphQL: {text[at:at + 40]!r}"
            self.tokens.append(found[1])
            at = found.end()

    def take(self, token=None):
        assert token in (None, self.tokens[0]), (token, self.tokens[:5])
        return self.tokens.pop(0)

    def value(self):
        token = self.take()
        if token == "[":
            values = []
            while self.tokens[0] != "]":
                values.append(self.value())
            self.take("]")
            return values
        if token == "{":
            values = {}
            while self.tokens[0] != "}":
                name = self.take()
                self.take(":")
                values[name] = self.value()
            self.take("}")
            return values
        return json.loads(token) if token[0] in '"-0123456789' else {"true": True, "false": False}.get(token, token)

    def fields(self):
        """[(alias, name, arguments, fields)], with a type as the name and None as the alias for a fragment."""
        found = []
        self.take("{")
        while self.tokens[0] != "}":
            alias = name = self.take()
            if name == "...":
                self.take("on")
                found.append((None, self.take(), {}, self.fields()))
                continue
            if self.tokens[0] == ":":
                self.take()
                name = self.take()
            arguments = {}
            if self.tokens[0] == "(":
                self.take()
                while self.tokens[0] != ")":
                    key = self.take()
                    self.take(":")
                    arguments[key] = self.value()
                self.take(")")
            found.append((alias, name, arguments, self.fields() if self.tokens[0] == "{" else None))
        self.take("}")
        return found


def connection(rows, arguments):
    for key, kept in (("states", lambda r, w: r["state"] in w), ("itemTypes", lambda r, w: r["__typename"] in {
            "".join(part.capitalize() for part in name.split("_")) for name in w})):
        if key in arguments:
            wanted = arguments[key] if isinstance(arguments[key], list) else [arguments[key]]
            rows = [r for r in rows if r is None or kept(r, wanted)]
    if order := arguments.get("orderBy"):
        field = {"CREATED_AT": "createdAt", "UPDATED_AT": "updatedAt"}[order["field"]]
        rows = sorted(rows, key=lambda r: r[field], reverse=order["direction"] == "DESC")
    if "last" in arguments:
        assert arguments["last"] <= MOST
        return {"nodes": rows[-arguments["last"]:], "totalCount": len(rows), "pageInfo": {"hasNextPage": False, "endCursor": None}}
    start, first = int(arguments.get("after", 0)), arguments["first"]
    assert 0 < first <= MOST, first
    end = start + first
    given[0] += len(rows[start:end])
    return {"nodes": rows[start:end], "totalCount": len(rows), "pageInfo": {"hasNextPage": end < len(rows), "endCursor": str(end)}}


def answer(world, thing, fields):
    said = {}
    for alias, name, arguments, inner in fields:
        if alias is None:
            if name in (thing["__typename"], "Actor"):
                said.update(answer(world, thing, inner))
            continue
        if name == "node":
            value = world["by_id"][arguments["id"]]
        elif name == "object":
            value = world["by_id"].get(arguments["oid"])
        elif name == "isRequired":
            value = arguments["pullRequestNumber"] in thing["requiredBy"]
        elif name in ("pullRequest", "issue"):
            value = next((t for t in thing[f"{name}s"] if t["number"] == arguments["number"]), None)
            if value is None:
                sys.exit(f"gh: Could not resolve to {name} with the number of {arguments['number']}.")
        else:
            value = thing[name]
        if inner is not None and isinstance(value, list):
            value = connection(value, arguments)
        if inner is None or value is None:
            said[alias] = value
        elif "nodes" in value and "pageInfo" in value:
            said[alias] = {a: value[n] if n != "nodes" and n != "pageInfo" else
                            [None if row is None else answer(world, row, f) for row in value["nodes"]] if n == "nodes" else
                            answer(world, value["pageInfo"], f) for a, n, _, f in inner}
        else:
            said[alias] = answer(world, value, inner)
    return said


def login_of(world):
    """As gh does, the token of the environment goes before the login that gh uses by itself."""
    if "GH_TOKEN" not in os.environ:
        return "owner"
    return next((login for login, token in world["tokens"].items() if token == os.environ["GH_TOKEN"]), None)


def give_token(world, argv):
    assert argv[2:4] == ["--hostname", "github.com"] and argv[4].startswith("--user="), argv
    login = argv[4][len("--user="):]
    if login not in world["tokens"]:
        sys.exit(f"no oauth token found for github.com account {login}")
    print(world["tokens"][login])


def one_pull(asked):
    pull = f"{asked['owner']}/{asked['name']}#{asked['number']}"
    state = fake_world.answered(os.environ["WORLD"], f"state of {pull}", lambda world: world.get("state_of", {}).get(pull))
    if state is None:
        sys.exit("gh: Could not resolve to a PullRequest")
    print(json.dumps({"number": int(asked["number"]), "title": "", "state": state, "is_draft": False, "is_fork": False, "sha": "x",
                      "mergeable": "UNKNOWN", "review": None, "auto_merge": None, "reopened": {"nodes": []}}))


def main(argv):
    line = " ".join(argv)
    world = json.loads(fake_world.answered(os.environ["WORLD"], line, json.dumps))
    if world["slow"] and world["slow"] in line:
        time.sleep(30)
    if argv[:2] == ["auth", "token"]:
        return give_token(world, argv)
    login = login_of(world)
    if login is None:
        sys.exit("gh: Bad credentials (HTTP 401)")
    if login in world["hidden_from"]:
        sys.exit("gh: Not Found (HTTP 404)")
    if "rateLimit" not in line:  # what else the server asks finds nothing
        if "pullRequest(number:" in line:
            one_pull(dict(a.split("=", 1) for a in argv if a.startswith(("owner=", "name=", "number="))))
        elif "graphql" in argv:
            print('{"page": {"more": false, "cursor": null}, "nodes": []}')
        elif "/issues/" in line:
            print("open")
        elif "actions/workflows" not in line:
            print('{"name": "main", "has_issues": true}' if "default_branch" in line else "OWNER/my-app")
        return
    query = next(a for a in argv if a.startswith("query="))[len("query="):]
    world["github"]["viewer"] = {"login": login}
    for failure in world["gh_fails"]:
        if failure in query:
            sys.exit("gh: API rate limit exceeded")
    parsed = Query(query)
    parsed.take("query")
    data = {"data": answer(world, world["github"], parsed.fields())}
    if given[0] > world["most_given"]:
        sys.exit("gh: Resource limits for this query exceeded.")
    p = subprocess.run(["jq", "-c", argv[argv.index("--jq") + 1]], input=json.dumps(data), capture_output=True, text=True)
    sys.stdout.write(p.stdout)
    if p.returncode:
        sys.exit(f"gh: {p.stderr.strip()}")


if __name__ == "__main__":
    main(sys.argv[1:])
