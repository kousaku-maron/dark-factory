"""Tells the owner again, once a day, of what still stops a bot and of each question that has no answer yet, on the Orca
item that has it.

Two kinds of records hold what the owner was told. Each has "told": {"item": <number>, "at": <ISO time of the last time>}:

- A file such as stop.json, which goes away once its cause is gone. Until then, the owner hears of it each day.
- A question in owner-questions.json, {"questions": {<name>: {"prompt", "event", "told", ...}}, "taken_at"}, where event is
  the one on the item that asked it. The owner hears of it until they answer on the item, or until it has no subject left.

send() first looks whether the item has the reminder already, so a run that died before it saved that does not write a
second one. It sets no new question, because that would replace those still open on the item. The owner reads Japanese.
Python standard library only.
"""
from __future__ import annotations

import dataclasses
import datetime
import json
import sys
from collections.abc import Callable

import orca_items

EVERY = datetime.timedelta(days=1)
NOT_FIXED = "まだ直っていません。直るまで、1日に1回お知らせします。"
NO_ANSWER = "次の質問の返事を待っています。返事があるまで、1日に1回お知らせします。"
LAST_TOLD = "前のお知らせ: "
CHOSEN = " → "  # Orca writes an answer to several questions as "<question> → <option>", one per line
SENT, OVER, NO_ITEM = "the owner was told again", "the owner has answered", "its item is gone"


class NotAsked(Exception):
    """The item has no such question."""


@dataclasses.dataclass(frozen=True)
class Reminder:
    name: str              # of the file without .json, or of the question
    told: dict
    about: str
    event: str | None = None  # the one that asked the question, and None for a file

    def text(self):
        at = datetime.datetime.fromisoformat(self.told["at"]).strftime("%Y-%m-%d %H:%M:%S UTC")
        return f"{NO_ANSWER if self.event else NOT_FIXED}\n\n{self.about}\n\n{LAST_TOLD}{at}\n"


def told_on(item):
    """The "told" of a record that the owner has just been told of on this item."""
    return {"item": int(item), "at": _now().isoformat()}


def is_due(record):
    told = (record or {}).get("told")
    return bool(told) and _now() - datetime.datetime.fromisoformat(told["at"]) >= EVERY


def find_question(item, prompt):
    """A question for Reminders.keep(), which the item has asked with this --ask, or raises NotAsked."""
    prompt, asked = prompt.strip(), _asked(orca_items.show(int(item)).events)
    event = next((event for event in reversed(asked) if prompt in asked[event]), None)
    if event is None:
        known = [f"  {text}" for text in asked[list(asked)[-1]]] if asked else ["  none"]
        raise NotAsked("\n".join([f"item {item} has not asked {prompt!r}. Its newest questions:", *known]))
    return {"prompt": prompt, "event": event, "told": told_on(item)}


@dataclasses.dataclass(frozen=True)
class Reminders:
    """Those of one Automation. files are names of JSON files that `state` has a path for and the writer a write_<name>().
    stands(name, question) says whether the question still has a subject."""
    state: object
    locked: Callable  # state_writer.locked
    files: tuple
    stands: Callable | None = None  # None for an Automation without questions

    def due(self):
        return [*self.due_files(), *self.due_questions()]

    def due_files(self):
        records = [(name, _read(getattr(self.state, name))) for name in self.files]
        return [Reminder(name, record["told"], record["message"]) for name, record in records if is_due(record)]

    def due_questions(self):
        return [Reminder(name, q["told"], q["prompt"], q["event"]) for name, q in self._questions().items() if is_due(q)]

    def _questions(self):
        """The questions that still have a subject."""
        if self.stands is None:
            return {}
        saved = (_read(self.state.owner_questions) or {}).get("questions", {})
        return {name: q for name, q in saved.items() if self.stands(name, q)}

    def keep(self, writer, name, question):
        """Saves a question that the owner was just asked. Call it with the lock held."""
        self._write(writer, dict(self._questions(), **{name: question}))

    def prune(self, writer):
        """Forgets the questions that have no subject left, so that none comes back with a later one of its kind. Call it
        with the lock held, after a write that ends one."""
        kept, saved = self._questions(), _read(self.state.owner_questions) or {}
        if kept != saved.get("questions", {}):
            self._write(writer, kept)

    def _write(self, writer, questions, **more):
        writer.write_owner_questions({"questions": questions, **more} if questions else None)

    def questions_record(self):
        """What station_jobs.file_job reads about the questions that are due, or None."""
        due = self.due_questions()
        return due and {"reported": False, "since": min(r.told["at"] for r in due),
                        "message": f"no answer for a day to: {'; '.join(r.about for r in due)}",
                        "taken_at": (_read(self.state.owner_questions) or {}).get("taken_at")} or None

    def take_questions(self, writer):
        """Notes that jobs.py gives the due questions to an agent. Call it with the lock held."""
        self._write(writer, self._questions(), taken_at=_now().isoformat())

    def send(self):
        """Tells the owner again of everything that is due, and prints what came of each. Call it without the lock.
        Returns the exit code: 1 when Orca failed, and the same reminder is due again."""
        code = 0
        for reminder in self.due():
            try:
                outcome = _send(reminder)
            except orca_items.OrcaError as e:
                print(f"{reminder.name}: {e}", file=sys.stderr)
                code = 1
                continue
            with self.locked(self.state) as writer:
                self._settle(writer, reminder, outcome)
            print(f"{reminder.name}: {outcome}")
        return code

    def _settle(self, writer, reminder, outcome):
        if reminder.event is None:
            record = _read(getattr(self.state, reminder.name)) or {}
            if record.get("told") == reminder.told:
                after = {"told": told_on(reminder.told["item"])} if outcome == SENT else {"reported": False, "told": None}
                getattr(writer, f"write_{reminder.name}")(dict(record, **after))
            return
        questions = self._questions()
        if (questions.get(reminder.name) or {}).get("told") != reminder.told:
            return
        if outcome == SENT:
            questions[reminder.name]["told"] = told_on(reminder.told["item"])
        else:
            del questions[reminder.name]
        self._write(writer, questions)


def _send(reminder):
    number = reminder.told["item"]
    try:
        item = orca_items.show(number)
    except orca_items.NoItem:
        return NO_ITEM
    if reminder.event and not _waits(item, reminder):
        return OVER
    text = reminder.text()
    if any(_lines(text) <= _lines((e.get("data") or {}).get("text") or "") for e in item.events if _is_by(e, "bot")):
        return SENT
    if not item.is_open:
        try:
            orca_items.reopen(number)
        except orca_items.OrcaError:  # an item that the owner canceled does not open again
            orca_items.comment(number, text)
            return SENT
        item = orca_items.show(number)
    orca_items.remind(item, text)
    return SENT


def _waits(item, reminder):
    """Whether the question is open on the item. A newer set of questions without it replaced it, which a bot does only to
    a question that has no subject left."""
    asked = _asked(item.events)
    if not item.is_open or reminder.about not in asked[list(asked)[-1]]:
        return False
    ids = [e["id"] for e in item.events]
    return not any(_answers(asked, e["data"], reminder.about) for e in item.events[ids.index(reminder.event) + 1:]
                   if _is_by(e, "owner"))


def _answers(asked, said, prompt):
    """Whether what the owner wrote is no answer to other questions alone. Words of their own may be about any."""
    prompts = asked.get(said.get("answers"))
    if prompts is None:
        return True
    if len(prompts) == 1:
        return prompt in prompts
    lines = _lines(said.get("text") or "")
    others = {line for line in lines for other in prompts if other != prompt and line.startswith(other + CHOSEN)}
    return lines != others


def _asked(events):
    """{event id: the prompts of the questions it asked}, oldest first"""
    return {e["id"]: [(q.get("prompt") or "").strip() for q in e["data"]["ask"].get("questions") or []]
            for e in events if _is_by(e, "bot") and (e.get("data") or {}).get("ask")}


def _is_by(event, who):
    return event["kind"] == "commented" and event["actor"]["kind"] == who


def _lines(text):
    return {line.strip() for line in text.splitlines() if line.strip()}


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def _now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
