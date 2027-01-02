#!/usr/bin/env python3
"""Reads every row of one Notion database, with the body of each, for the server of apps/dark-factory.

    python3 notion_rows.py     one JSON object on stdin, one on stdout, nothing on stderr

It asks through Codex's Notion connector and never writes to Notion. Python standard library only.

stdin   {"connection": "Team Notion", "database": "<id of the data source>", "view": null or "<URL of a saved view>",
         "seconds": 300, "pages": [{"id", "edited_at", "body", "complete"}]}
        `seconds` is for everything, the start of Codex too. `pages` are the bodies an earlier read left: a row with the
        same id and the same edited_at is not fetched again.
exit 0  {"columns": [{"name", "kind", "options"}],
         "rows": [{"id", "url", "edited_at", "properties": {column: [string]}, "body", "complete"}]}
        Every row and every body was read. `complete` is false when Notion left out a part of the body.
exit 1  {"stop": {"why", "fix"}, "too_slow", "left", "columns", "pages"}
        Something was not read. `left` is how many known rows have no body yet, `pages` what the next read can go on from.
        `why` and `fix` never hold what Notion, Codex, or Python said, because that can hold a ticket or a login. The
        names of the connections are the one exception.
"""
import datetime
import json
import os
import re
import shlex
import shutil
import signal
import sys
import traceback

from codex_connector import AppServer, ConnectorError, ToolError, resolve_link
from notion_codex import (FETCH, QUERY, Failure, NotionSession, normalize_id, option_names, page_content, page_url,
                          property_values)

LOOK = f"cd {shlex.quote(os.path.dirname(os.path.abspath(__file__)))} && python3 -m codex_connector links notion"
TOO_MANY = re.compile(r"rate.?limit|too many requests|\b429\b", re.I)
NOT_FOUND = re.compile(r"could not find|not found|does not exist", re.I)


class Stop(Exception):
    def __init__(self, why, fix):
        super().__init__(why)
        self.why, self.fix = why, fix


class TooSlow(Exception):
    """`seconds` are over."""


def refused(error, not_found):
    """The Stop for a ToolError, whose own text goes no further."""
    if TOO_MANY.search(str(error)):
        return Stop("Notion refuses to answer because it got too many questions",
                    "write a longer `every` for this source. The server reads again by itself")
    if NOT_FOUND.search(str(error)):
        return not_found
    return Stop("Notion refuses to answer",
                f"see whether Codex is still connected to Notion: {LOOK}. If it is, check `database` and `view`")


def unreadable(what):
    return Stop(f"Notion gave an answer for {what} that cannot be read",
                f"the server reads again by itself. If this stays, see whether Codex still reaches Notion: {LOOK}")


def no_database():
    return Stop("Notion does not find the database",
                "check that `database` is the id of the data source, and that the Notion account of this connection can "
                "open it")


def no_view():
    return Stop("Notion does not find the view",
                "copy the link of the view in Notion again and write it as `view`, or leave `view` out to read every row")


def not_a_page(page_id):
    return Stop(f"the page {page_url(page_id)} cannot be read as a page of this database",
                "check `database` and `view`, and that the Notion account of this connection can open the page")


def edit_time(value):
    """A Notion edit time as UTC ISO 8601 with milliseconds, or "" when it is empty or unreadable."""
    try:
        t = datetime.datetime.fromisoformat(str(value or "").strip().replace("Z", "+00:00"))
    except ValueError:
        return ""
    t = (t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc)).astimezone(datetime.timezone.utc)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


def raw_value(row, name, kind=None):
    """Notion gives a property called url or id as `userDefined:<name>`: the plain `url` is the address of the page.
    A date property comes as `date:<name>:start`, with optional `date:<name>:end` and `date:<name>:is_datetime`."""
    if kind == "date" and (f"date:{name}:start" in row or f"date:{name}:end" in row):
        return [v for v in (row.get(f"date:{name}:start"), row.get(f"date:{name}:end")) if v not in (None, "")]
    return row.get(f"userDefined:{name}", None if name in ("url", "id") else row.get(name))


def strings(value, kind):
    if kind in ("title", "text"):  # "[1]" is a text here, not a list
        return [] if value in (None, "") else [str(value)]
    return property_values(value)


class Codex(AppServer):
    """Time that runs out while it closes would leave codex running."""

    def close(self):
        signal.setitimer(signal.ITIMER_REAL, 0)
        super().close()


class Database(NotionSession):
    def __init__(self, server, connection, database):
        super().__init__(server, connection, database, {FETCH, QUERY})

    def columns(self):
        try:
            schema = self.raw_schema()
        except ToolError as e:
            raise refused(e, no_database()) from None
        if not schema:
            raise unreadable("the database")
        return [{"name": name, "kind": str(p.get("type")), "options": option_names(p)} for name, p in schema.items()]

    def query_answer(self, data):
        try:
            answer = super().query_answer(data)
        except ValueError:
            answer = None
        if not isinstance(answer, dict) or not isinstance(answer.get("results"), list):
            raise unreadable("the rows")
        return dict(answer, has_more=bool(answer.get("has_more") or answer.get("next_cursor")))

    def rows(self, view, columns):
        """{id: row without its body}, in Notion's order."""
        edited = next((c["name"] for c in columns if c["kind"] == "last_edited_time"), None)
        if edited is None:
            raise Stop('the database has no property of the type "Last edited time"',
                       'add a "Last edited time" property to the database in Notion. It may stay hidden in every view')
        data = ({"mode": "view", "view_url": view, "page_size": 100} if view else
                {"mode": "rows", "data_source_url": f"collection://{self.data_source_id}", "limit": 100})
        try:
            found = self.query_rows(data)
        except ToolError as e:
            raise refused(e, no_view() if view else no_database()) from None
        except Failure:  # more rows, and no cursor to them
            raise unreadable("the rows") from None
        rows = {}
        for row in found:
            url = str(row.get("url") or "") if isinstance(row, dict) else ""
            page_id = normalize_id(url.split("?")[0])  # what follows may name a view
            if not page_id:
                raise unreadable("the rows")
            rows[page_id] = {"id": page_id, "url": url, "edited_at": edit_time(raw_value(row, edited)),
                             "properties": {c["name"]: strings(raw_value(row, c["name"], c["kind"]), c["kind"])
                                            for c in columns}}
        return rows

    def body(self, page_id):
        """{"body", "complete"} of a page of this database."""
        try:
            page = self.fetch_json(page_id)
        except ToolError as e:
            if TOO_MANY.search(str(e)):
                raise refused(e, None) from None
            raise not_a_page(page_id) from None
        text = page.get("text") if isinstance(page, dict) else None
        if not isinstance(text, str) or not self.in_data_source(text):
            raise not_a_page(page_id)
        return {"body": page_content(text), "complete": not (page.get("truncated") or page.get("unknown_block_count"))}


class Read:
    """What is known so far, so that a stop in the middle can hand it on."""

    def __init__(self):
        self.columns, self.pages, self.unread = [], {}, []

    def stopped(self, stop, too_slow=False):
        return {"stop": {"why": stop.why, "fix": stop.fix}, "too_slow": too_slow, "left": len(self.unread),
                "columns": self.columns, "pages": list(self.pages.values())}

    def everything(self, database, view):
        self.columns = database.columns()
        rows = database.rows(view, self.columns)
        self.unread = [page_id for page_id, row in rows.items()
                       if not row["edited_at"] or self.pages.get(page_id, {}).get("edited_at") != row["edited_at"]]
        while self.unread:
            page_id = self.unread[0]
            self.pages[page_id] = {"id": page_id, "edited_at": rows[page_id]["edited_at"], **database.body(page_id)}
            del self.unread[0]
        return {"columns": self.columns, "rows": [{**self.pages[page_id], **row} for page_id, row in rows.items()]}


def check_connection(server, name):
    names = [str(link.get("link_name")) for link in server.links("notion")]
    if not names:
        raise Stop("Codex has no connection to Notion",
                   f"connect Notion to Codex, and see whether it is there: {LOOK}")
    if not resolve_link(server, "notion", name):
        raise Stop(f"Codex has no connection to Notion of this name. It has {', '.join(names)}",
                   "write one of these names as the connection, or connect this one to Codex")


def time_over(signum, frame):
    raise TooSlow


def answer(asked, read):
    """(what goes to stdout, exit code)."""
    try:
        read.pages = {page["id"]: page for page in asked["pages"]}
        if not shutil.which(os.environ.get("CODEX_BIN") or "codex"):
            raise Stop("the server does not find the command codex on its PATH",
                       "install Codex, log in, and connect Notion to it. Then start the server again in a terminal or a "
                       "service whose PATH has codex")
        signal.signal(signal.SIGALRM, time_over)
        signal.setitimer(signal.ITIMER_REAL, asked["seconds"])
        with Codex(client_name="notion-rows") as server:
            check_connection(server, asked["connection"])
            found = read.everything(Database(server, asked["connection"], asked["database"]), asked.get("view"))
        return found, 0
    except TooSlow:
        return read.stopped(Stop("Notion did not give everything in time", "give the read more time"), too_slow=True), 1
    except Stop as stop:
        return read.stopped(stop), 1
    except ConnectorError:
        return read.stopped(Stop("Codex ended, or gave no answer",
                                 f"see whether Codex runs and is logged in: {LOOK}. The server reads again by itself")), 1


def main():
    read = Read()
    try:
        out, code = answer(json.load(sys.stdin.buffer), read)
    except Exception as e:
        line = [n for frame, n in traceback.walk_tb(e.__traceback__) if frame.f_globals is globals()][-1]
        out, code = read.stopped(Stop(f"the read of Notion failed with {type(e).__name__} at line {line} of notion_rows.py",
                                      "the server reads again by itself. If this stays, open an issue of dark-factory "
                                      "with this text")), 1
    # Half of a character, as in a text that was cut, is no UTF-8.
    sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8", "replace") + b"\n")
    return code


if __name__ == "__main__":
    sys.stderr = open(os.devnull, "w", encoding="utf-8")  # a traceback of Python can hold what Notion said
    sys.exit(main())
