#!/usr/bin/env python3
"""A stand-in for `orca bot item`, `orca bot chats`, and `orca orchestration worker-show`, in the shape Orca prints them."""
import json
import os
import sys

import fake_world

PAGE = 3


def flags(argv):
    found, names = {}, [i for i, a in enumerate(argv) if a.startswith("--")]
    for i in names:
        found.setdefault(argv[i], []).append(argv[i + 1] if i + 1 < len(argv) else None)
    return found


def act(world, command, args):
    given = flags(args)
    if command == "list":
        assert given.get("--bot", ["abc"]) == ["abc"], args
        return {"items": [e["item"] for e in world["items"].values()
                          if ("--all" in given or e["item"]["closedAt"] is None) and given["--link"][0] in e["item"]["links"]], "nextCursor": None}
    if command == "add":
        number = len(world["items"]) + 1
        world["items"][str(number)] = {"events": [{"id": "e1", "kind": "made", "actor": {"kind": "bot"}, "data": None}], "item": {
            "number": number, "title": given["--title"][0], "status": "planned", "closedAt": None, "links": given["--link"]}}
        return {}
    entry = world["items"].get(args[0])
    if entry is None:
        return None
    if command == "show":
        start = [e["id"] for e in entry["events"]].index(given["--after"][0]) + 1 if "--after" in given else 0
        page = entry["events"][start:start + PAGE]
        return {"item": entry["item"], "events": page, "nextCursor": page[-1]["id"] if start + PAGE < len(entry["events"]) else None}
    if command == "done":
        fake_world.close_item(world, args[0], "bot")
        entry["reason"] = given["--reason"][0]
        return {}
    if command == "comment":
        fake_world.add_event(world, args[0], "bot", given["--text"][0])
        return {}
    assert command == "set", command
    entry["item"]["status"] = given["--status"][0]
    if "--ask" not in given:
        fake_world.add_event(world, args[0], "bot", given["--comment"][0])
        return {}
    fake_world.add_event(world, args[0], "bot", given["--comment"][0], ask={"context": given["--comment"][0], "questions": [
        {"prompt": given["--ask"][0], "options": [{"label": o} for o in given["--option"]]}]})
    return {}


def act_on_lives(world, command, args):
    given = flags(args)
    if command == "chats":
        assert "--all" in given, args
        return {"bot": given["--bot"][0], "chats": world["chats"].get(given["--bot"][0], [])}
    assert command == "worker-show", command
    return world["dispatches"].get(given["--dispatch"][0])


def refuse(code, message):
    print(json.dumps({"ok": False, "error": {"code": code, "message": message}}))
    sys.exit(1)


def main(argv):
    assert argv[-1] == "--json", argv
    is_item = argv[:2] == ["bot", "item"]
    assert is_item or argv[:2] in (["bot", "chats"], ["orchestration", "worker-show"]), argv
    command, *args = argv[2 if is_item else 1:-1]
    with open(os.environ["WORLD"]) as file:
        if json.load(file)["orca_is_down"]:
            refuse("runtime_unavailable", "Orca does not run")
    result = fake_world.answered(os.environ["WORLD"], f"orca {' '.join([command, *args])}",
                                 lambda world: (act if is_item else act_on_lives)(world, command, args))
    if result is None:
        refuse(*(("not_found", "There is no such item") if is_item else ("dispatch_not_found", "There is no such dispatch")))
    print(json.dumps({"ok": True, "result": result}, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:])
