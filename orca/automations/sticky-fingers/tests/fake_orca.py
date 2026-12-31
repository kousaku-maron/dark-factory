#!/usr/bin/env python3
"""A fake `orca` for the tests, first on PATH: the items of one bot, in the shape Orca prints them."""
import json
import sys

import fake_world


def flags(argv):
    found = {}
    for flag, value in zip(argv[::2], argv[1::2]):
        found.setdefault(flag, []).append(value)
    return found


def event(entry, kind, actor, **data):
    entry["events"].append({"id": f"e{len(entry['events']) + 1}", "kind": kind, "actor": {"kind": actor}, "data": data})


def act(w, command, args, stdin):
    if command == "list":
        given = flags(args)
        found = [e["item"] for e in reversed(w["items"].values())
                 if e["item"]["closedAt"] is None and given["--link"][0] in e["item"]["links"]]
        start = int(given.get("--cursor", ["0"])[0])
        return {"items": found[start:start + 5], "nextCursor": str(start + 5) if start + 5 < len(found) else None}
    if command == "add":
        given, number = flags(args), len(w["items"]) + 1
        w["items"][str(number)] = {"events": [], "item": {
            "number": number, "title": given["--title"][0], "status": "planned", "closedAt": None, "links": given["--link"]}}
        event(w["items"][str(number)], "made", "bot")
        return {}
    entry, rest = w["items"][args[0]], args[1:]
    if command == "show":
        start = [e["id"] for e in entry["events"]].index(rest[1]) + 1 if rest else 0
        page = entry["events"][start:start + 5]
        more = {"nextCursor": page[-1]["id"]} if start + 5 < len(entry["events"]) else {}
        return {"item": entry["item"], "events": page, **more}
    if command == "done":
        entry["item"].update(status="done", closedAt=1)
        return {}
    given = flags(rest)
    entry["item"]["status"] = given["--status"][0]
    ask = {"ask": {"context": stdin, "questions": [
        {"prompt": q, "options": [{"label": o} for o in given["--option"]]} for q in given["--ask"]]}} if "--ask" in given else {}
    event(entry, "commented", "bot", text=stdin, **ask)
    event(entry, "status", "bot", to=given["--status"][0])
    return {}


def main(argv):
    assert argv[:2] == ["bot", "item"] and argv[-1] == "--json", argv
    command, args = argv[2], argv[3:-1]
    stdin = sys.stdin.read() if "--comment-file" in args else None
    result = fake_world.called(argv, f"orca {command}", lambda w: act(w, command, args, stdin))
    print(json.dumps({"ok": True, "result": result}))


if __name__ == "__main__":
    main(sys.argv[1:])
