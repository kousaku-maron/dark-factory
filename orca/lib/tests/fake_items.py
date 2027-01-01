#!/usr/bin/env python3
"""The items of one bot in a fake `orca`: `orca bot item show|set|comment <number> ... --json`, in the shape Orca prints them.

They live in the JSON file $FAKE_ORCA.items, {"items": {"7": {"item", "events"}}, "die": "set", "fail": "set", "calls": [argv]}.
`die` kills the process that called, once, after the call took effect. `fail` is the command that Orca refuses. A call while
someone holds $FAKE_ORCA_LOCK fails: an agent or a worker waits for that lock.

Run as a program it is the whole `orca` of a test. A fake `orca` that knows more commands calls answer(). A test writes the
file through Items.
"""
import datetime
import fcntl
import itertools
import json
import os
import signal
import sys


_days = itertools.count(1)


def a_day_passes(folder):
    """Since the owner was told of what the *.json of this state folder have, and since an agent took it. The clock
    does not move, so each day is an hour longer than the one before: two reminders never name the same time."""
    day = datetime.timedelta(hours=24 + next(_days))

    def earlier(iso):
        return (datetime.datetime.fromisoformat(iso) - day).isoformat()

    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if not name.endswith(".json"):
            continue
        with open(path, encoding="utf-8") as f:
            content = json.load(f)
        if not isinstance(content, dict):
            continue
        told = [record for record in (content, *(content.get("questions") or {}).values())
                if isinstance(record, dict) and isinstance(record.get("told"), dict)]
        for record in told:
            record["told"]["at"] = earlier(record["told"]["at"])
        if told and content.get("taken_at"):
            content["taken_at"] = earlier(content["taken_at"])
        if told:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(content, f)


class Items:
    def __init__(self, fake_orca):
        self.path = f"{fake_orca}.items"

    def read(self):
        if not os.path.exists(self.path):
            return {"items": {}, "calls": []}
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def write(self, **changes):
        world = {**self.read(), **changes}
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(world, f, ensure_ascii=False)

    def _happened(self, number, who, text, at=1, **data):
        items = self.read()["items"]
        entry = items.setdefault(str(number), {
            "item": {"number": number, "title": "x", "status": "planned", "closedAt": None, "version": 1}, "events": []})
        entry["events"].append({"id": f"e{number}-{len(entry['events']) + 1}", "kind": "commented", "actor": {"kind": who},
                                "at": at, "data": {"text": text, **data}})
        entry["item"]["version"] += 1
        self.write(items=items)
        return entry["events"][-1]["id"]

    def asks(self, number, *prompts, context="it happened", at=1):
        """The bot asks these questions, each with two options, at this time in milliseconds. Returns the id of the event."""
        return self._happened(number, "bot", context, at, ask={"context": context, "questions": [
            {"prompt": p, "options": [{"label": "はい"}, {"label": "いいえ"}]} for p in prompts]})

    def says(self, number, text, answers=None):
        """The owner comments, as an answer to the questions of an event or to none."""
        return self._happened(number, "owner", text, **({"answers": answers} if answers else {}))

    def chooses(self, number, text):
        """The owner answers the newest questions of the item."""
        events = self.read()["items"][str(number)]["events"]
        return self.says(number, text, [e["id"] for e in events if "ask" in e["data"]][-1])

    def change(self, number, **fields):
        items = self.read()["items"]
        items[str(number)]["item"].update(fields)
        self.write(items=items)

    def remove(self, number):
        items = self.read()["items"]
        del items[str(number)]
        self.write(items=items)

    def comments(self, number):
        return [e["data"]["text"] for e in self.read()["items"][str(number)]["events"] if e["actor"]["kind"] == "bot"]

    def reminders(self, number):
        return [text for text in self.comments(number) if "前のお知らせ: " in text]

    def calls(self, command):
        return [argv for argv in self.read()["calls"] if argv[2] == command]


def _act(items, argv, stdin):
    command, number, rest = argv[2], argv[3], argv[4:-1]
    entry = items.read()["items"].get(number)
    if entry is None:
        return {"ok": False, "error": {"code": "not_found", "message": f"No item {number} on this computer."}}
    flags = dict(zip(rest[::2], rest[1::2]))
    if command == "show":
        events = entry["events"]
        if "--after" in flags:
            events = events[1 + [e["id"] for e in events].index(flags["--after"]):]
        more = {"nextCursor": events[2]["id"]} if len(events) > 3 else {}
        return {"ok": True, "result": {"item": entry["item"], "events": events[:3], **more}}
    if flags.get("--expected-version", str(entry["item"]["version"])) != str(entry["item"]["version"]):
        return {"ok": False, "error": {"code": "version_conflict", "message": "the item changed"}}
    if command == "set":
        items.change(int(number), status=flags["--status"], closedAt=None)
    if stdin is not None:
        items._happened(int(number), "bot", stdin)
    return {"ok": True, "result": {}}


def answer(argv):
    assert argv[:2] == ["bot", "item"] and argv[2] in ("show", "set", "comment") and argv[-1] == "--json", argv
    with open(os.environ.get("FAKE_ORCA_LOCK", f"{os.environ['FAKE_ORCA']}.lock"), "a", encoding="utf-8") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            sys.exit("fake orca: called while state.lock is held")
    items, command = Items(os.environ["FAKE_ORCA"]), argv[2]
    world = items.read()
    items.write(calls=world["calls"] + [argv])
    if world.get("fail") == command:
        print(json.dumps({"ok": False, "error": {"code": "broken", "message": "Orca broke"}}))
        return 1
    given = _act(items, argv, sys.stdin.read() if "-" in argv else None)
    if world.get("die") == command:
        items.write(die=None)
        os.kill(os.getppid(), signal.SIGKILL)
    print(json.dumps(given))
    return 0 if given["ok"] else 1


if __name__ == "__main__":
    sys.exit(answer(sys.argv[1:]))
