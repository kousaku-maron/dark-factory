#!/usr/bin/env python3
"""The aerosmith adapter, implemented with Codex's Notion connector.

    notion_codex_adapter.py --home DIR accounts|schema|query|get|fetch|bodies|history|append   (JSON in, out)
    notion_codex_adapter.py --home DIR raw links|tools|call ...                    (codex_connector CLI)

Exit 0 with the result; exit 1 with {"error": {"kind", "message"}}; exit 3 when a guard refuses.
Only the tools in ALLOWED_TOOLS are ever called. The one write is `append`: one heading and what follows
it, added at the end of the body of a ticket while a bundle holding a task of it has a running worker, once
per run of that bundle for each ticket (append_target). The ticket's existing content is never edited. After
an append, the ticket's new last edit time and the heading go to the ticket's own_writes, so the precheck tells
the bot's own edit from a person's.
"""
import json
import re
import sys

import aerosmith
import codex_connector  # aerosmith puts orca/lib on sys.path
import notion_tickets
import state_files
import state_writer
import work_ledger
from codex_connector import AppServer, ConnectorError, ToolError
from notion_codex import (FETCH, FILE_UPLOAD, HISTORY, QUERY, UPDATE_PAGE, Failure, NotionSession, Refused,
                          content_refusal, emit_error, files_refusal, normalize_id, page_content, page_url, person_list,
                          property_values, tagged_json)

ALLOWED_TOOLS = frozenset({FETCH, QUERY, HISTORY, UPDATE_PAGE, FILE_UPLOAD})
# notion-update-page may only insert blocks at the end of the page: no property, title, icon, or
# template change, and no edit or replacement of the content already there.
APPEND_ARGS = frozenset({"page_id", "command", "content", "position", "link_id"})


def append_markdown(heading, text, media):
    """One `##` heading, the text under it, then each uploaded file on its own line."""
    heading = " ".join(heading.split())
    return "\n\n".join([f"## {heading}", text.strip()] + media) + "\n"


class Notion(NotionSession):
    """aerosmith's view of the configured data source: the tickets of the configured assignee, or of everybody."""

    def __init__(self, home, cfg, server):
        super().__init__(server, cfg.link_name, cfg.data_source_id, ALLOWED_TOOLS)
        self.home, self.cfg = home, cfg

    def filter_values(self, props):
        return {name: property_values(props.get(name)) for name in notion_tickets.filter_properties(self.cfg)}

    def url_values(self, props):
        return tuple(u for name in self.cfg.url_properties for u in property_values(props.get(name)))

    def row_ticket(self, row, edited_property):
        c = self.cfg
        return notion_tickets.Ticket(id=normalize_id(row.get("url", "")), url=row.get("url", ""),
                                     title=str(row.get(c.title_property, "")),
                                     status=str(row.get(c.status_property, "")),
                                     assignees=person_list(row.get(c.assignee_property)),
                                     properties=self.filter_values(row),
                                     edited_at=notion_tickets.edit_time(row.get(edited_property)),
                                     urls=self.url_values(row))

    def query(self, edited_property):
        c = self.cfg
        filters = []
        if c.assignee_user_id:
            filters.append({"type": "property", "property": c.assignee_property, "propertyType": "person",
                            "operator": "person_contains",
                            "value": {"type": "exact", "value": f"user://{c.assignee_user_id}"}})
        for status in c.exclude_statuses:
            filters.append({"type": "property", "property": c.status_property, "propertyType": "status",
                            "operator": "status_is_not", "value": {"type": "is_option", "value": status}})
        data = {"mode": "rows", "data_source_url": f"collection://{c.data_source_id}", "limit": 100,
                "filter_properties": [c.title_property, c.status_property, edited_property]
                + ([c.assignee_property] if c.assignee_user_id else [])
                + list(c.url_properties) + notion_tickets.filter_properties(c)}
        if filters:
            data["filter"] = {"type": "group", "operator": "and", "filters": filters}
        return {"tickets": [self.row_ticket(r, edited_property).to_dict() for r in self.query_rows(data)
                            if r.get("url")]}

    def page(self, page_id):
        """(Ticket, in_data_source) for a page, or None when it does not exist."""
        try:
            page = self.fetch_json(page_id)
        except ToolError:
            return None
        text = page.get("text", "")
        inside = self.in_data_source(text)
        props = tagged_json(text, "properties") or {}
        c = self.cfg
        ticket = notion_tickets.Ticket(id=page_id, url=page_url(page_id),
                                       title=str(props.get(c.title_property, page.get("title", ""))),
                                       status=str(props.get(c.status_property, "")),
                                       assignees=person_list(props.get(c.assignee_property)),
                                       properties=self.filter_values(props),
                                       edited_at=notion_tickets.edit_time(page.get("page_last_edited_at")),
                                       urls=self.url_values(props))
        return ticket, inside

    def get(self, ids):
        out = []
        for raw in ids:
            page_id = normalize_id(raw)
            found = self.page(page_id) if page_id else None
            if found is None:
                out.append({"id": page_id or raw, "missing": True})
            else:
                out.append(dict(found[0].to_dict(), in_data_source=found[1]))
        return {"tickets": out}

    def require_in_data_source(self, raw):
        page_id = normalize_id(raw)
        found = self.page(page_id) if page_id else None
        if found is None:
            raise Refused(f"{raw}: no such page")
        if not found[1]:
            raise Refused(f"{page_id} is not a row of the configured data source")
        return page_id

    def fetch(self, raw):
        page_id = self.require_in_data_source(raw)
        return {"text": self.fetch_json(page_id).get("text", "")}

    def history(self, raw, since=None):
        page_id = self.require_in_data_source(raw)
        args = {"page": page_id}
        if since:
            args["start_time"] = since
        return {"text": self.call(HISTORY, args)}

    def bodies(self, ids):
        out = {}
        for raw_id in ids:
            page_id = normalize_id(raw_id)
            text = self.fetch_json(page_id).get("text", "") if page_id else ""
            if not self.in_data_source(text):
                raise Refused(f"{raw_id} is not a row of the configured data source")
            out[page_id] = page_content(text)
        return {"bodies": out}

    def append(self, raw_id, heading, text, files, bundle_id=None, run=None):
        """Adds one heading, the text, and the files at the end of the ticket's body, for that run of `bundle_id`
        (default: the oldest running bundle of the ticket that has not written its section of this run)."""
        writes_for, refusal = append_target(self, raw_id, bundle_id, run)
        refusal = refusal or files_refusal(files) or content_refusal(f"{heading}\n{text}")
        if not heading.strip() or not text.strip():
            refusal = refusal or "append needs a heading and a text"
        if refusal:
            raise Refused(refusal)
        page_id = normalize_id(raw_id)
        media = [self.upload(path) for path in files]
        self.call(UPDATE_PAGE, {"page_id": page_id, "command": "insert_content",
                                "content": append_markdown(heading, text, media), "position": {"type": "end"}})
        mark_appended(self, page_id, heading, *writes_for)
        return {"ok": True, "files": len(media)}


def running_bundle(ledger, page_id, bundle_id=None):
    """(bundle id, bundle) of a bundle holding a task of the ticket whose worker runs: `bundle_id`, or else the oldest
    one that has not written its section of this run to the ticket (the oldest of all when each has). None when there
    is no such bundle."""
    found = [(bid, b) for bid, b in work_ledger.bundles(ledger, (work_ledger.RUNNING,), ticket=page_id)
             if bundle_id is None or bid == bundle_id]
    fresh = [(bid, b) for bid, b in found if [b["run"], page_id] not in b["appended_runs"]]
    return (fresh or found)[0] if found else None


def append_target(notion, raw_page, bundle_id=None, run=None):
    """((bundle id, run) the section on this page is of, None), or (None, why appending to it is refused). A named bundle
    takes its run too, because its worker may be of a run that was given up. Both the append op and `raw call` use it."""
    page_id = normalize_id(raw_page or "")
    if not page_id:
        return None, "the append names no page_id"
    if bool(bundle_id) != bool(run):
        return None, "an append for a bundle names both the bundle and the run of its worker"
    ledger = (work_ledger.read_ledger(state_files.State(notion.cfg.state_dir))
              or work_ledger.empty_ledger(aerosmith.NOTION))
    if page_id not in ledger["tickets"]:
        return None, f"{page_id} is not a ticket aerosmith holds"
    found = running_bundle(ledger, page_id, bundle_id)
    if not found:
        return None, (f"{page_id} has no running worker" + (f" in {bundle_id}" if bundle_id else "")
                      + "; only a worker's work is written to the ticket")
    bid, bundle = found
    if run and str(run) != str(bundle["run"]):
        return None, f"{bid} is at run {bundle['run']}, not run {run}; only the worker of its present run is written"
    if [bundle["run"], page_id] in bundle["appended_runs"]:
        return None, f"{page_id} already has the section of this run of {bid}"
    try:
        notion.require_in_data_source(page_id)
    except Refused as e:
        return None, str(e)
    return (bid, bundle["run"]), None


def mark_appended(notion, page_id, heading, bid, run):
    """Records the append on that run of the bundle, which may have ended meanwhile, and in the ticket's own_writes, with
    the edit time the ticket shows right after it."""
    try:
        edited = notion_tickets.edit_time(notion.fetch_json(page_id).get("page_last_edited_at"))
    except (ToolError, ConnectorError):
        edited = ""
    state = state_files.State(notion.cfg.state_dir)
    with state_writer.locked(state) as writer:
        ledger = work_ledger.read_ledger(state)
        ledger["bundles"][bid]["appended_runs"].append([run, page_id])
        ticket = ledger["tickets"][page_id]
        ticket["own_writes"] = ticket.get("own_writes", []) + [{"at": edited, "heading": " ".join(heading.split()),
                                                                "bundle": bid, "written": state_files.now_iso()}]
        writer.write_ledger(ledger)


def raw(home, cfg, argv):
    """The codex_connector CLI with this adapter's allowlist and append guard."""
    argv = list(argv)
    if cfg.codex_home and "--codex-home" not in argv:
        argv += ["--codex-home", cfg.codex_home]
    if argv[:1] == ["call"] and "--link" not in argv:
        argv += ["--link", cfg.link_name]
    appended = []

    def guard(server, tool, args):
        if tool == FILE_UPLOAD:
            return "upload files with the append op, which places them on the ticket"
        if tool != UPDATE_PAGE:
            return None
        extra = sorted(set(args) - APPEND_ARGS)
        if extra:
            return f"an append takes only page_id, command, content, and position (not {', '.join(extra)})"
        if args.get("command") != "insert_content" or args.get("position", {"type": "end"}) != {"type": "end"}:
            return 'only command "insert_content" at position {"type": "end"} is allowed'
        if not str(args.get("content", "")).lstrip().startswith("## "):
            return "an append starts with one ## heading"
        page_id = str(args.get("page_id", ""))
        if not re.fullmatch(r"[0-9a-fA-F]{32}", page_id.replace("-", "")):
            return "page_id must be the ticket's 32-hex page id, not a URL"
        writes_for, refusal = append_target(Notion(home, cfg, server), page_id)
        refusal = refusal or content_refusal(str(args["content"]))
        if refusal is None:
            heading = str(args["content"]).lstrip()[3:].split("\n", 1)[0]
            appended.append((Notion(home, cfg, server), normalize_id(page_id), heading, *writes_for))
        return refusal

    code = codex_connector.main(argv, allowed_tools=ALLOWED_TOOLS, guard=guard,
                                prog="notion_codex_adapter.py raw")
    if code == 0 and appended:
        mark_appended(*appended[0])
    return code


def main(argv):
    try:
        return run_command(argv)
    except state_writer.LockBusy as e:  # only mark_appended takes the lock
        return emit_error("state", f"The section is on the ticket, but state.json has no record of it: {e}. Do not "
                                   "append it again", 1)


def run_command(argv):
    home, rest = aerosmith.home_arg(argv)
    ops = ("accounts", "schema", "query", "get", "fetch", "bodies", "history", "append", "raw")
    if not rest or rest[0] not in ops:
        return aerosmith.usage_exit(f"usage: notion_codex_adapter.py --home DIR {'|'.join(ops)}")
    try:
        cfg = aerosmith.load_config(home)
    except aerosmith.ConfigError as e:
        return emit_error("config", str(e), 1)
    op = rest[0]
    if op == "raw":
        return raw(home, cfg, rest[1:])
    try:
        payload = json.loads(sys.stdin.read() or "{}") if op in ("query", "get", "fetch", "bodies", "history", "append") else {}
    except ValueError as e:
        return emit_error("usage", f"stdin is not JSON: {e}", 2)
    try:
        with AppServer(codex_home=cfg.codex_home or None, client_name="aerosmith") as server:
            n = Notion(home, cfg, server)
            if op == "accounts":
                result = n.accounts()
            elif op == "schema":
                result = n.schema()
            elif op == "query":
                result = n.query(str(payload.get("edited_property", "")))
            elif op == "get":
                result = n.get(payload.get("ids", []))
            elif op == "fetch":
                result = n.fetch(payload.get("id", ""))
            elif op == "bodies":
                result = n.bodies(payload.get("ids", []))
            elif op == "history":
                result = n.history(payload.get("id", ""), payload.get("since"))
            else:
                result = n.append(payload.get("id", ""), str(payload.get("heading", "")), str(payload.get("text", "")),
                                  payload.get("files") or [], payload.get("bundle") or None, payload.get("run"))
    except Refused as e:
        return emit_error("refused", str(e), 3)
    except Failure as e:
        return emit_error(e.kind, str(e), 1)
    except (ConnectorError, ValueError) as e:
        return emit_error("connector", str(e), 1)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
