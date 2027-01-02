#!/usr/bin/env python3
"""A fake `codex app-server` whose Notion has one data source, for the tests of report_pages.py, of the bots that use it, and of
notion_rows.py.

    notion = FakeNotion(tmp_dir)
    env = dict(os.environ, **notion.env)     # CODEX_BIN and FAKE_NOTION
    notion.trouble("notion.notion-create-pages", "die")
    notion.pages, notion.calls, notion.starts

It answers the fetch of a data source, a page, and a database, the three tools that write a report, and the one that makes a
database. Any other call, and an unknown argument, column, or option, or a value of a wrong type is a tool error, as Notion
would answer. Its columns are {name: type} in
notion.change(columns={...}), and the options of its selects {name: [option]} in notion.change(options={...}). A query
gives only the rows that its filter lets through, and none of the pages whose ids are in notion.change(unlisted=[...]), as
for a page that is very new or in the trash.

notion.add_page(title) makes a page that a database can be made on, and notion.add_database(title, *ids of data sources) a
database. notion.databases has the ones that are there. The data source of a new one has the columns and options that its
CREATE TABLE text asked for. The text that answers notion-create-database follows the description of that tool and was not
seen from the real one.

It also answers the two reads of notion_rows.py:
- A query in view mode gives the rows of a saved view: notion.change(views={url: [page ids]}). Any other view_url is not found.
- The fetch of a page, by its id, gives its ancestor path, its properties, and its content. A page is one of
  notion.change(pages=[{"id", "properties", "content"}]), and these may be in it too: "parent", the id of another data source
  that its ancestor path names, "truncated", and "unknown_block_count".
A column may also be a status, whose options are in groups as Notion gives them, a person, whose value is a JSON string of a
list, a date, which a row gives as `date:<name>:start`, `date:<name>:end`, and `date:<name>:is_datetime`, or a
last_edited_time, which only notion.change(pages=[...]) sets. A row has a column called url or id as `userDefined:<name>`.

trouble(on, how, text="") makes what is on, a tool or a JSON-RPC method, go wrong. With text, only a call that has that
text in its arguments. how is one of
  refuse  a tool error, and nothing is done
  busy    a tool error as of too many questions, and nothing is done
  die     it is done, and the process ends without an answer
  silent  it is done, and no answer ever comes
  async   it is done, and the answer is a task that still runs
  vague   it is done, and the answer names no page
  empty   it is done, and the answer is {}
  twice   it is done, and the answer names a second data source
  cursor  it is done, and the answer has no has_more, only a next_cursor when there is more
  freeze  it is done and answered, and then nothing is read any more, also not after SIGTERM
  hang    nothing is done, and no answer ever comes

with notion.held(): nothing is done or answered until the block ends.
"""
import contextlib
import json
import os
import re
import signal
import sys
import time
import uuid

FETCH, QUERY = "notion.fetch", "notion.query-data-sources"
CREATE, UPDATE = "notion.notion-create-pages", "notion.notion-update-page"
CREATE_DATABASE = "notion.notion-create-database"
TOOLS = (FETCH, QUERY, CREATE, UPDATE, CREATE_DATABASE)
LINK = {"link_id": "link-1", "link_name": "Work", "profile_workspace_name": "Example"}
DATA_SOURCE_ID = "1234abcd-0000-4000-8000-00000000000f"
COLUMNS = {"タイトル": "title", "リポジトリ": "text", "PR の URL": "url", "コミット": "text", "種類": "select", "結果": "select",
           "マージを止める指摘": "number"}
OPTIONS = {"種類": ["検証", "判断"], "結果": ["合格", "不合格", "判断待ち", "未対応あり", "対応ずみ"]}
PAGE_SIZE = 2
SQL_TYPES = {"TITLE": "title", "RICH_TEXT": "text", "URL": "url", "NUMBER": "number", "SELECT": "select"}
SQL_COLUMN = re.compile(r'''"([^"]+)" ([A-Z_]+)(?:\(('[^']+'(?:, ?'[^']+')*)\))?''')


class FakeNotion:
    """What a test sees of it. The state is one JSON file, so it outlives each codex process."""

    def __init__(self, directory):
        self.path = os.path.join(directory, "notion.json")
        self.env = {"CODEX_BIN": os.path.abspath(__file__), "FAKE_NOTION": self.path}
        if not os.path.exists(self.path):
            self._save({"links": [LINK], "columns": COLUMNS, "options": OPTIONS, "pages": [], "unlisted": [], "views": {},
                        "troubles": [], "places": [], "databases": [], "sources": {}})

    def _load(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def _save(self, state):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(state, f)

    def change(self, **fields):
        self._save({**self._load(), **fields})

    def trouble(self, on, how, text=""):
        self.change(troubles=[*self._load()["troubles"], {"on": on, "how": how, "text": text}])

    def no_trouble(self):
        self.change(troubles=[])

    @contextlib.contextmanager
    def held(self):
        with open(self.path + ".held", "w", encoding="utf-8"):
            pass
        try:
            yield
        finally:
            os.remove(self.path + ".held")

    @property
    def pages(self):
        """[{"id", "properties", "content"}] in the order they were made."""
        return self._load()["pages"]

    @property
    def databases(self):
        """[{"id", "title", "page", "sources": [id]}] in the order they were made. page is the id of the page it is on."""
        return self._load()["databases"]

    def add_page(self, title, **fields):
        """The URL of a new page."""
        place = {"id": str(uuid.uuid4()), "title": title, **fields}
        self.change(places=[*self._load()["places"], place])
        return page_url(place)

    def add_database(self, title, *sources):
        """The URL of a new database."""
        database = {"id": str(uuid.uuid4()), "title": title, "page": None, "sources": list(sources)}
        self.change(databases=[*self.databases, database])
        return page_url(database)

    def _log(self):
        if not os.path.exists(self.path + ".log"):
            return []
        with open(self.path + ".log", encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    @property
    def calls(self):
        """[(tool, arguments)] of every call, those that went wrong too."""
        return [(entry["tool"], entry["arguments"]) for entry in self._log() if "tool" in entry]

    @property
    def starts(self):
        """The process id of every codex that was started."""
        return [entry["started"] for entry in self._log() if "started" in entry]


class ToolError(Exception):
    pass


def check(condition, message):
    if not condition:
        raise ToolError(f"validation_error: {message}")


def check_keys(args, required, optional=()):
    check(set(required) <= set(args) <= {*required, *optional}, f"arguments {sorted(args)}, not {sorted(required)}")


def check_properties(state, properties):
    for name, value in properties.items():
        check(name in state["columns"], f"no property named {name}")
        check(state["columns"][name] != "last_edited_time", f"{name} is set by Notion")
        wanted = int if state["columns"][name] == "number" else str
        check(type(value) is wanted, f"{name} is a {state['columns'][name]}, not {value!r}")
        check(state["columns"][name] not in ("select", "status") or value in state["options"][name],
              f"{name} has no option {value!r}")


def lets_through(state, item, page):
    """Whether an item of a filter lets the page through."""
    if item["type"] == "group":
        check_keys(item, ("type", "operator", "filters"))
        check(item["operator"] in ("and", "or"), "operator of a group")
        found = [lets_through(state, inner, page) for inner in item["filters"]]
        return all(found) if item["operator"] == "and" else any(found)
    check_keys(item, ("type", "property", "propertyType", "operator", "value"))
    check(state["columns"].get(item["property"]) == item["propertyType"], f"{item['property']} is no {item['propertyType']}")
    check(item["propertyType"] in ("title", "text", "url") and item["operator"] == "string_is", "operator")
    check(item["value"].get("type") == "exact" and isinstance(item["value"].get("value"), str), "value")
    return page["properties"].get(item["property"]) == item["value"]["value"]


def page_url(page):
    return f"https://app.notion.com/p/{page['id'].replace('-', '')}"


def source_text(source_id, source):
    schema = {name: column(source, name, kind) for name, kind in source["columns"].items()}
    return (f'<data-source url="collection://{source_id}">\n<data-source-state>'
            f"{json.dumps({'schema': schema}, ensure_ascii=False)}</data-source-state>\n</data-source>")


def column(source, name, kind):
    """A column as the fetch of the data source gives it."""
    options = [{"name": option, "color": "blue"} for option in source["options"].get(name, [])]
    shown = {"select": {"options": options}, "status": {"groups": {"to_do": options[:1], "complete": options[1:]}}}
    return {"name": name, "type": kind, **shown.get(kind, {})}


def fetch(state, args):
    check_keys(args, ("id",))
    kind, _, source_id = args["id"].rpartition("collection://")
    if "collection://" in args["id"]:
        source = state if source_id == DATA_SOURCE_ID else state["sources"].get(source_id)
        check(not kind and source, "object_not_found: Could not find it")
        return {"metadata": {"type": "data_source"}, "text": source_text(source_id, source)}
    for kind, found in [("page", place) for place in state["places"]] + [("database", d) for d in state["databases"]]:
        if args["id"] in (found["id"], page_url(found)):
            listed = "".join(f'<data-source url="collection://{source}"></data-source>\n' for source in found.get("sources", ()))
            return {"id": f"{page_url(found)}?src=1", "title": found["title"], "url": page_url(found), "metadata": {"type": kind},
                    "text": f"<{kind}>\n{listed}</{kind}>",
                    **({"visibility": found["visibility"]} if "visibility" in found else {})}
    page = next((p for p in state["pages"] if p["id"] == args["id"]), None)
    if page is None:
        raise ToolError("object_not_found: Could not find it")
    return {"text": f"<ancestor-path><parent-data-source url=\"collection://{page.get('parent', DATA_SOURCE_ID)}\"/>"
                    f"</ancestor-path>\n<properties>\n{json.dumps(page['properties'], ensure_ascii=False)}\n</properties>\n"
                    f"<content>\n{page['content']}\n</content>",
            **{key: page[key] for key in ("truncated", "unknown_block_count") if key in page}}


def parse_create_table(text):
    """{"columns", "options"} of the statement."""
    found = re.fullmatch(r"CREATE TABLE \((.*)\)", text, re.S)
    check(found, "not a CREATE TABLE statement")
    columns, options, at, body = {}, {}, 0, found[1]
    while True:
        column = SQL_COLUMN.match(body, at)
        check(column, f"not a column: {body[at:]}")
        name, kind, listed = column.groups()
        check(kind in SQL_TYPES and name not in columns, f"column {name} {kind}")
        check(bool(listed) == (kind == "SELECT"), f"options of {name}")
        columns[name] = SQL_TYPES[kind]
        if listed:
            options[name] = re.findall(r"'([^']+)'", listed)
            check(not any("," in option for option in options[name]), f"an option of {name} has a comma")
            check(len(set(options[name])) == len(options[name]), f"{name} has an option twice")
        at = column.end()
        if at == len(body):
            break
        check(body[at:at + 2] == ", ", f"no comma after {name}")
        at += 2
    if "title" not in columns.values():
        columns["Name"] = "title"
    check(list(columns.values()).count("title") == 1, "more than one title column")
    return {"columns": columns, "options": options}


def create_database(state, args):
    check_keys(args, ("schema", "parent"), ("title", "description", "is_inline", "workspace"))
    for name, value in args.items():
        wanted = {"parent": dict, "is_inline": bool}.get(name, str)
        check(type(value) is wanted, f"{name} is no {wanted.__name__}")
    parent = args["parent"]
    check_keys(parent, ("page_id",), ("type",))
    check(parent.get("type", "page_id") == "page_id", "type of the parent")
    check(isinstance(parent["page_id"], str), "page_id is no str")
    check(parent["page_id"].replace("-", "") in [place["id"].replace("-", "") for place in state["places"]], "no such page")
    source_id, source = str(uuid.uuid4()), parse_create_table(args["schema"])
    database = {"id": str(uuid.uuid4()), "title": args.get("title", ""), "page": parent["page_id"], "sources": [source_id]}
    state["sources"][source_id] = source
    state["databases"].append(database)
    return f'Created database: <database url="{page_url(database)}">\n{source_text(source_id, source)}\n</database>'


def row_properties(state, page, shown):
    props = {}
    for name in shown:
        value = page["properties"].get(name)
        if state["columns"].get(name) == "date":
            if isinstance(value, dict):
                props[f"date:{name}:start"] = value.get("start")
                props[f"date:{name}:end"] = value.get("end")
                props[f"date:{name}:is_datetime"] = value.get("is_datetime", 0)
            else:
                props[f"date:{name}:start"] = value
                props[f"date:{name}:end"] = None
                props[f"date:{name}:is_datetime"] = 1 if isinstance(value, str) and "T" in value else 0
        else:
            props[f"userDefined:{name}" if name in ("url", "id") else name] = value
    return props


def query(state, args):
    check_keys(args, ("data",))
    data = args["data"]
    if data.get("mode") == "view":
        check_keys(data, ("mode", "view_url"), ("filter_properties", "page_size", "start_cursor"))
        check(data["view_url"] in state["views"], "Could not find view")
        listed = [p for p in state["pages"] if p["id"] in state["views"][data["view_url"]]]
    else:
        check_keys(data, ("mode", "data_source_url"), ("filter", "filter_properties", "limit", "sort", "start_cursor"))
        check(data["mode"] == "rows", "mode")
        check(data["data_source_url"] == f"collection://{DATA_SOURCE_ID}", "Could not find data source")
        listed = state["pages"]
    shown = data.get("filter_properties", list(state["columns"]))
    check(set(shown) <= set(state["columns"]), "filter_properties")
    rows = [{"url": page_url(p), **row_properties(state, p, shown)} for p in listed
            if p["id"] not in state["unlisted"] and ("filter" not in data or lets_through(state, data["filter"], p))]
    start = int(data.get("start_cursor", 0))
    end = start + PAGE_SIZE
    more = end < len(rows)
    return {"results": rows[start:end], "has_more": more, **({"next_cursor": str(end)} if more else {})}


def create(state, args):
    check_keys(args, ("parent", "pages"), ("allow_async",))
    check(args["parent"] == {"type": "data_source_id", "data_source_id": DATA_SOURCE_ID}, "parent")
    made = []
    for page in args["pages"]:
        check_keys(page, ("properties", "content"))
        check_properties(state, page["properties"])
        made.append({"id": uuid.uuid4().hex, **page})
    state["pages"] += made
    return {"pages": [{"id": str(uuid.UUID(p["id"])), "url": page_url(p), "properties": p["properties"]} for p in made]}


def update(state, args):
    page = next((p for p in state["pages"] if p["id"] == args.get("page_id", "").replace("-", "")), None)
    check(page, "Could not find page")
    if args.get("command") == "update_properties":
        check_keys(args, ("page_id", "command", "properties"), ("allow_async",))
        check_properties(state, args["properties"])
        page["properties"].update(args["properties"])
    else:
        check(args.get("command") == "replace_content", "command")
        check_keys(args, ("page_id", "command", "new_str"), ("allow_async",))
        page["content"] = args["new_str"]
    return {"page_id": args["page_id"]}


def answer_call(notion, state, tool, args, how):
    """The answer of the tool. What it changes is saved before."""
    if how == "refuse":
        raise ToolError("Notion refuses this")
    if how == "busy":
        raise ToolError("rate_limited: You have been rate limited.")
    check(tool in TOOLS, f"{tool} is not for reports")
    args = dict(args)
    check(args.pop("link_id", None) in [link["link_id"] for link in state["links"]], "unknown link_id")
    answer = {FETCH: fetch, QUERY: query, CREATE: create, UPDATE: update,
              CREATE_DATABASE: create_database}[tool](state, args)
    notion.change(pages=state["pages"], databases=state["databases"], sources=state["sources"])
    if how == "cursor":
        del answer["has_more"]
    if how == "twice":
        return f'{answer}\n<data-source url="collection://{uuid.uuid4()}"></data-source>'
    return {"async": {"async_task": {"id": "task-1", "status": "running"}}, "vague": {"pages": []}, "empty": {}}.get(how, answer)


def silence():
    """Never answers, and ends with whoever asked."""
    sys.stdin.read()
    sys.exit(1)


def handle(notion, method, params):
    """(the result of a JSON-RPC request, whether to freeze after it)."""
    state, on = notion._load(), params.get("tool", method)
    said = json.dumps(params, ensure_ascii=False)
    how = next((t["how"] for t in state["troubles"] if t["on"] == on and t["text"] in said), None)
    if how == "hang":
        silence()
    if method == "mcpServerStatus/list":
        described = {"description": "The account to use. One of: " + json.dumps(state["links"])}
        tools = {name: {"name": name, "inputSchema": {"properties": {"link_id": described}}} for name in TOOLS}
        return {"data": [{"name": "codex_apps", "tools": tools}]}, False
    if method == "thread/start":
        return {"thread": {"id": "thread-1"}}, False
    if method != "mcpServer/tool/call":
        return {}, False
    try:
        answer, error = answer_call(notion, state, on, params["arguments"], how), False
        text = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
    except ToolError as e:
        text, error = str(e), True
    if how == "die":
        sys.exit(1)
    if how == "silent":
        silence()
    return {"content": [{"type": "text", "text": text}], "isError": error}, how == "freeze"


def main():
    notion = FakeNotion(os.path.dirname(os.environ["FAKE_NOTION"]))

    def log(entry):
        with open(notion.path + ".log", "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    log({"started": os.getpid()})
    for line in sys.stdin:
        message = json.loads(line)
        if "id" not in message:
            continue
        params = message.get("params") or {}
        if "tool" in params:
            log({"tool": params["tool"], "arguments": params["arguments"]})
        while os.path.exists(notion.path + ".held"):
            time.sleep(0.02)
        result, freeze = handle(notion, message["method"], params)
        if freeze:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}, ensure_ascii=False), flush=True)
        if freeze:
            time.sleep(60)  # whoever waits for this one to end is late
            sys.exit(1)


if __name__ == "__main__":
    main()
