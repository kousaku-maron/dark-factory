#!/usr/bin/env python3
"""The harvest tracker adapter for Notion, through Codex's Notion connector, as the owner's Notion account.

    notion_adapter.py --home DIR [--config FILE] <op>   (JSON in, JSON out)
    <op>: accounts|schema|list|get|body|find_by_url|search|self|history|set_status|append

It reads the config at FILE, by default the home's config/automations/harvest.yaml.

Exit 0 with the result; exit 1 with {"error": {"kind", "message"}}. Only the tools in ALLOWED_TOOLS are called.
There are two writes, each to one row of the data source and nothing else, with no comment. set_status sets the
status property to one of its options, only while the status is the one harvest decided on and has not changed since
harvest did: it reads the version history from that time first, then the page again. Notion has no conditional write,
so an edit between that read of the page and the write can still be overwritten. append adds one section at the end
of the page's body: a heading and GitHub issue or PR URLs.

    accounts      {}                              -> {"accounts": [{"name", "workspace"}]}
    schema        {}                              -> {"properties": {name: type}, "status_options": [...],
                                                      "url_pattern": regex with an (?P<id>) group}
    list          {"view_url", "seconds"?}        -> {"tickets": [Ticket], "complete"}: the rows of that saved view,
                                                     page by page until done or until the next page would pass
                                                     `seconds` (complete false); more rows than Notion pages fail

    get           {"ids": [...]}                  -> {"tickets": [Ticket | {"id", "missing": true}]}
    body          {"ids": [...]}                  -> {"bodies": {id: {"text", "urls"}}}
    find_by_url   {"urls": [...]}                 -> {"ids": {url: [ticket ids whose page has that URL]}}
    search        {"query", "limit"}              -> {"tickets": [Ticket]}
    self          {}                              -> {"user_id"}: the Notion user of the Codex link (the owner)
    history       {"since"}                       -> {"since", "tickets": {id: {"status", "editors", "by_hand"}}}: one
                                                     notion-get-version-changes call on the data source from `since`
                                                     to now, as far back as Notion reads in one call ("since" is
                                                     where it starts). Each row with a property edited in that range
                                                     has the status it ended with, or null when the status ended as
                                                     it began, and the users who edited its properties ("no author
                                                     (<source>)" for an edit Notion names no user for). `by_hand` are
                                                     those with an edit no MCP client made; set_status edits
                                                     through one. When Notion gives no changes (no edit access, a
                                                     range older than the plan keeps): {"since": "", "reason"}
    set_status    {"id", "status", "from",        -> {"ok": true}, or, with nothing written, {"ok": false, "status":
                   "since"}                          the status now} when the page, read again just before writing, is
                                                     no longer `from`, with "changed" when it is `from` but may not
                                                     have been since `since`: why, such as someone who changed the
                                                     status and set it back, or a version history that cannot tell
    append        {"id", "urls"}                  -> {"ok": true}: APPEND_HEADING and one line per URL, at the end of
                                                     the page's body; every URL is a GitHub issue or PR

Ticket = {"id": 32 hex, "url", "title", "status", "urls", "updated_at", "in_data_source"}.
updated_at is the data source's last_edited_time property, to the millisecond. harvest stops when the data source
has no such property, so `list` and the ops after it read one.
Every op but accounts works on the data source tracker.scope.view_url reads, as Notion names it for that view.
"""
import json
import re
import sys
import time

import harvest
import model
from codex_connector import AppServer, ConnectorError, ToolError  # harvest puts orca/lib on sys.path
from notion_codex import (FETCH, HISTORY, QUERY, SELF, UPDATE_PAGE, Failure, NotionSession, Refused, emit_error,
                          normalize_id, option_names, page_content, page_url, property_values, tagged_json)

SEARCH = "notion.search"
ALLOWED_TOOLS = frozenset({FETCH, HISTORY, QUERY, SEARCH, SELF, UPDATE_PAGE})
ID = r"[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}"
URL_PATTERN = rf"https?://(?:[\w-]+\.)?notion\.(?:so|site|com)/[^\s)\]>\"'|]*?(?P<id>{ID})"
VIEW_ID = re.compile(r"(?:view://|[?&]v=)([0-9a-fA-F-]{32,36})")
MAX_CANDIDATES = 5  # pages read to confirm one search
MAX_EDITS = 8  # edits of one ticket followed to tell whether its status changed
APPEND_HEADING = "## GitHub"
NOT_FOUND = re.compile(r"could not find|not found|does not exist|object_not_found", re.I)


class Notion(NotionSession):
    def __init__(self, cfg, server):
        super().__init__(server, cfg.link_name, "", ALLOWED_TOOLS)  # resolve_data_source() sets it
        self.cfg = cfg
        self._pages = {}

    def resolve_data_source(self):
        """Sets data_source_id to the data source the scope view reads: the dataSourceUrl Notion gives for it."""
        want = VIEW_ID.search(self.cfg.view_url).group(1).replace("-", "").lower()
        try:
            text = self.fetch_json(self.cfg.view_url).get("text", "")
        except ToolError as e:
            raise Failure("schema", f"cannot read tracker.scope.view_url: {e}") from None
        for view_id, body in re.findall(r'<view url="view://([^"]+)">(.*?)</view>', text, re.S):
            if view_id.replace("-", "").lower() == want:
                try:
                    source = json.loads(body.strip()).get("dataSourceUrl") or ""
                except ValueError:
                    source = ""
                if source.startswith("collection://"):
                    self.data_source_id = source[len("collection://"):]
                    return
        raise Failure("schema", "tracker.scope.view_url: Notion names no data source for that view")

    def schema(self):
        status = self.raw_schema().get(self.cfg.status_property) or {}
        return {**super().schema(), "status_options": option_names(status), "url_pattern": URL_PATTERN}

    def typed_property(self, kind):
        """The name of the first property of this type, or ""."""
        return next((n for n, p in self.raw_schema().items() if p.get("type") == kind), "")

    def edited_property(self):
        """The last_edited_time property, read as updated_at."""
        return self.typed_property("last_edited_time")

    def ticket(self, page_id, props, in_data_source, extra_urls=()):
        c = self.cfg
        urls = [u for name in c.url_properties for u in property_values(props.get(name))]
        return {"id": page_id, "url": page_url(page_id), "title": str(props.get(c.title_property, "")),
                "status": str(props.get(c.status_property, "")), "urls": list(dict.fromkeys(urls + list(extra_urls))),
                "updated_at": str(props.get(self.edited_property(), "")), "in_data_source": in_data_source}

    def list(self, view_url, seconds=None):
        """The rows of the saved view, read page by page with next_cursor; the view's own filter is the scope.
        With `seconds`, paging stops before a page that would end past that budget, and "complete" is false."""
        c = self.cfg
        wanted = [c.title_property, c.status_property] + list(c.url_properties) + [self.edited_property()]
        rows, complete, started, longest = [], True, time.monotonic(), 0.0
        pages = self.query_pages({"mode": "view", "view_url": view_url, "page_size": 100, "filter_properties": wanted})
        while True:
            asked = time.monotonic()
            page, more = next(pages)
            longest = max(longest, time.monotonic() - asked)
            rows += page
            if not more:
                break
            if seconds is not None and time.monotonic() - started + longest > seconds:
                complete = False
                break
        return {"tickets": [self.ticket(normalize_id(r["url"]), r, True)
                            for r in rows if r.get("url") and normalize_id(r["url"])], "complete": complete}

    def page(self, page_id):
        """The fetched text of a page, or None when Notion says it does not exist. Cached for this process.
        Any other fetch error fails the op, so a passing error never looks like a deleted ticket."""
        if page_id not in self._pages:
            try:
                self._pages[page_id] = self.fetch_json(page_id).get("text", "")
            except ToolError as e:
                if not NOT_FOUND.search(str(e)):
                    raise Failure("adapter", f"fetching {page_id} failed: {e}") from None
                self._pages[page_id] = None
        return self._pages[page_id]

    def page_ticket(self, page_id):
        text = self.page(page_id)
        if text is None:
            return None
        props = tagged_json(text, "properties") or {}
        return self.ticket(page_id, props, self.in_data_source(text), harvest_urls(page_content(text)))

    def get(self, ids):
        out = []
        for raw in ids:
            page_id = normalize_id(raw)
            t = self.page_ticket(page_id) if page_id else None
            out.append(t or {"id": page_id or raw, "missing": True})
        return {"tickets": out}

    def body(self, ids):
        out = {}
        for raw in ids:
            page_id = normalize_id(raw)
            text = self.page(page_id) if page_id else None
            if text is None or not self.in_data_source(text):
                continue
            content = page_content(text)
            props = tagged_json(text, "properties") or {}
            urls = [u for name in self.cfg.url_properties for u in property_values(props.get(name))]
            out[page_id] = {"text": content, "urls": list(dict.fromkeys(urls + harvest_urls(content)))}
        return {"bodies": out}

    def candidates(self, query, limit):
        """Ids of the data source's pages a Notion search returns, best first."""
        text = self.call(SEARCH, {"query": query, "data_source_url": f"collection://{self.data_source_id}",
                                  "page_size": max(1, min(limit, 25))})
        own = self.data_source_id.replace("-", "")
        ids = [i.replace("-", "").lower() for i in re.findall(ID, text)]
        return [i for i in dict.fromkeys(ids) if i != own]

    def find_by_url(self, urls):
        out = {}
        for url in urls:
            keys = harvest.github_keys([url])
            hits = []
            for page_id in self.candidates(url, MAX_CANDIDATES)[:MAX_CANDIDATES]:
                text = self.page(page_id)
                if text and self.in_data_source(text) and keys & harvest.github_keys([text]):
                    hits.append(page_id)
            out[url] = hits
        return {"ids": out}

    def search(self, query, limit):
        tickets = []
        for page_id in self.candidates(query, limit * 2):
            t = self.page_ticket(page_id)
            if t and t["in_data_source"]:
                tickets.append(t)
            if len(tickets) >= limit:
                break
        return {"tickets": tickets}


    def me(self):
        """The Notion user the Codex link acts as: notion-get-self's {"user": {"id"}}."""
        try:
            user = (json.loads(self.call(SELF, {})).get("user") or {}).get("id")
        except (ToolError, ValueError) as e:
            raise Failure("adapter", f"{SELF} failed: {e}") from None
        if not user:
            raise Failure("adapter", f"{SELF} named no user")
        return {"user_id": user}

    def history(self, since):
        """What changed in the data source's rows from `since`: for each row with a property edited, the status it
        ended with when the status changed, and who edited (see the module docstring)."""
        try:
            got = self.version_changes(f"collection://{self.data_source_id}", since)
        except Failure as e:
            if e.kind != "history":
                raise
            return {"since": "", "reason": str(e)}
        status, tickets = self.cfg.status_property, {}
        for change in got["changes"]:
            page_id = normalize_id(change.get("url") or "") if change.get("type") == "properties" else None
            if not page_id:
                continue
            after = change.get("after") or {}
            row = tickets.setdefault(page_id, {"status": None, "editors": [], "by_hand": []})
            if status in after:
                row["status"] = str(after[status] or "")
            authors = [(str(c.get("author") or f"no author ({c.get('source') or 'unknown'})"), c.get("source"))
                       for c in change.get("contributors") or []]
            row["editors"] = sorted({*row["editors"], *(author for author, _ in authors)})
            row["by_hand"] = sorted({*row["by_hand"], *(author for author, source in authors if source != "mcp")})
        return {"since": got["since"], "tickets": tickets}

    def status_changed(self, page_id, since):
        """Why the status of a row may not have been the same all the time since `since`, or "" when it was. One read of
        the version history cannot tell a status that someone set back from an edit of another property: both end as
        they began. So this reads again from after the row's first edit, while there is one: a status that was set back
        shows as changed in the read that begins with it changed."""
        start, source = model.parse_time(since), f"collection://{self.data_source_id}"
        if not start:
            return f"no time to read the version history from: {since!r}"
        for _ in range(MAX_EDITS + 1):
            try:
                got = self.version_changes(source, start.isoformat(timespec="milliseconds"))
            except (Failure, ConnectorError) as e:
                return f"the version history cannot be read: {e}"
            covered = model.parse_time(got["since"])
            if not covered or covered > start:
                return f"the version history does not reach back to {since}"
            edits = [c for c in got["changes"] if c.get("type") == "properties"
                     and normalize_id(c.get("url") or "") == page_id]
            if not edits:
                return ""
            if any(self.cfg.status_property in (c.get(side) or {}) for c in edits for side in ("before", "after")):
                return f"the version history shows that the status changed after {since}"
            times = [model.parse_time(c.get("first_edit_time")) for c in edits]
            if None in times or min(times) <= start:
                return f"the version history does not say when the ticket was edited after {since}"
            start = min(times)
        return f"the ticket has more than {MAX_EDITS} edits after {since}: too many to tell whether its status changed"

    def set_status(self, raw_id, status, expected, since):
        """Sets the status property of one row of the data source to one of its options, if the page, read now, still
        has the status `expected` and has had it since `since` (status_changed). The page is read after the history, so
        an edit in between is seen. Only that property changes: no other property, no content, no comment."""
        page_id = normalize_id(raw_id or "")
        if not page_id:
            raise Refused(f"{raw_id!r} is not a page id")
        if status not in self.schema()["status_options"]:
            raise Refused(f"{status!r} is not a status of the data source")
        changed = self.status_changed(page_id, since)
        text = self.page(page_id)
        if text is None or not self.in_data_source(text):
            raise Refused(f"{page_id} is not a row of the data source")
        now = str((tagged_json(text, "properties") or {}).get(self.cfg.status_property, ""))
        if now != expected:
            return {"ok": False, "status": now}
        if changed:
            return {"ok": False, "status": now, "changed": changed}
        try:
            self.call(UPDATE_PAGE, {"page_id": page_id, "command": "update_properties",
                                    "properties": {self.cfg.status_property: status}})
        except ToolError as e:
            raise Failure("write", f"setting the status of {page_id} failed: {e}") from None
        return {"ok": True}

    def append(self, raw_id, urls):
        """Adds APPEND_HEADING and the URLs, one a line, at the end of the body of one row of the data source.
        Nothing else on the page changes."""
        page_id = normalize_id(raw_id or "")
        if not page_id:
            raise Refused(f"{raw_id!r} is not a page id")
        if not urls or not all(isinstance(u, str) and harvest.GITHUB_URL.fullmatch(u) for u in urls):
            raise Refused(f"append takes one or more GitHub issue or PR URLs, not {urls!r}")
        text = self.page(page_id)
        if text is None or not self.in_data_source(text):
            raise Refused(f"{page_id} is not a row of the data source")
        try:
            self.call(UPDATE_PAGE, {"page_id": page_id, "command": "insert_content",
                                    "content": "\n".join([APPEND_HEADING] + urls), "position": {"type": "end"}})
        except ToolError as e:
            raise Failure("write", f"appending to {page_id} failed: {e}") from None
        return {"ok": True}


def harvest_urls(text):
    return [m.group(0) for m in harvest.GITHUB_URL.finditer(text or "")]


OPS = ("accounts", "schema", "list", "get", "body", "find_by_url", "search", "self", "history", "set_status", "append")


def dispatch(n, op, payload):
    if op == "accounts":
        return n.accounts()
    if op == "self":
        return n.me()
    n.resolve_data_source()
    if op == "schema":
        try:
            return n.schema()
        except ToolError as e:
            raise Failure("schema", f"cannot read data source {n.data_source_id}: {e}") from None
    if op == "list":
        return n.list(payload["view_url"], payload.get("seconds"))
    if op == "get":
        return n.get(payload.get("ids") or [])
    if op == "body":
        return n.body(payload.get("ids") or [])
    if op == "find_by_url":
        return n.find_by_url(payload.get("urls") or [])
    if op == "history":
        return n.history(str(payload.get("since") or ""))
    if op == "set_status":
        return n.set_status(str(payload.get("id") or ""), str(payload.get("status") or ""),
                            str(payload.get("from") or ""), payload.get("since"))
    if op == "append":
        return n.append(str(payload.get("id") or ""), payload.get("urls"))
    return n.search(str(payload.get("query", "")), int(payload.get("limit") or 5))


def main(argv):
    home, rest = harvest.home_arg(argv)
    config, rest = harvest.config_arg(rest)
    if len(rest) != 1 or rest[0] not in OPS:
        return harvest.usage_exit(f"usage: notion_adapter.py --home DIR [--config FILE] {'|'.join(OPS)}")
    try:
        cfg = harvest.load_config(home, config)
    except harvest.ConfigError as e:
        return emit_error("config", str(e), 1)
    if cfg.issue_tickets:
        return emit_error("config", "the tickets are GitHub issues (tracker.adapter); run github_adapter.py", 1)
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except ValueError as e:
        return emit_error("usage", f"stdin is not JSON: {e}", 2)
    try:
        with AppServer(codex_home=cfg.codex_home or None, client_name="harvest") as server:
            result = dispatch(Notion(cfg, server), rest[0], payload)
    except Failure as e:
        return emit_error(e.kind, str(e), 1)
    except Refused as e:
        return emit_error("refused", str(e), 1)
    except (ConnectorError, ValueError) as e:
        return emit_error("connector", str(e), 1)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
