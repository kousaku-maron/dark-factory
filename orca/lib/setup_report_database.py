#!/usr/bin/env python3
"""Makes the Notion database for the reports of the bots, once, and writes the settings that name it.

    setup_report_database.py show --home HOME CONFIG...
    setup_report_database.py page --link NAME --page URL
    setup_report_database.py make --home HOME --link NAME [--page URL] [--not-in-notion] CONFIG...
    setup_report_database.py use  --home HOME --link NAME --database URL CONFIG...

HOME is the home of the bot whose chat runs the setup. CONFIG is <bots root>/<bot>/config/automations/<automation>.yaml,
also of different bots. Name all that share the database in one call. show and page only read. make makes the database on
that page, and needs no page to go on with one that is made. use takes one that is there, and never changes it. Both save
report_to and notion in each CONFIG. Each prints one JSON object, and exits with 1 and {"error": {"kind", "message"}} when
it could not do it.

<HOME>/state/report-database.json is the record of an attempt that is not over:

    {"link_name", "page": page id, "page_url", "title", "asked_at": ISO time, "data_source": UUID or null}

It is saved with null before Notion is asked, because an answer can get lost. While it says null, nobody knows whether the
database is there, and make asks Notion for no other one without --not-in-notion. With that, make forgets the attempt and
makes another one, also when the record names a data source, as for a database that a person deleted. So leave it out to go
on with the one it made. The record is deleted when every CONFIG names the database. Python standard library only.
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime
import json
import os
import pathlib
import re
import sys
import uuid

import report_columns
from bot_config_edit import prepare_edit
from bot_config_errors import ApiError
from bot_config_files import delete_file, read_file_bytes, read_unchanged, sha256_bytes, write_file
from codex_connector import AppServer, ConnectorError
from notion_codex import CREATE_DATABASE, FETCH, Failure, NotionSession, emit_error, normalize_id
from report_page_text import DATABASE_TITLE, RESULTS
from report_to import DATA_SOURCE_RE, GITHUB, NONE, NOTION, parse
from yaml_subset import YamlError, parse_yaml

CLIENT = "setup-report-database"
RECORD = os.path.join("state", "report-database.json")
ERRORS = (Failure, ApiError, ConnectorError, OSError)
EXAMPLE_ID = str(uuid.UUID(int=0))  # in the config.example.yaml of an automation
_DATA_SOURCE_TAG = re.compile(r"<data-source\s[^>]*?collection://([0-9a-f]{8}(?:-?[0-9a-f]{4}){3}-?[0-9a-f]{12})", re.I)


@dataclasses.dataclass(frozen=True)
class Target:
    """The database that the configs are to name."""
    link_name: str
    data_source: str  # a UUID


@dataclasses.dataclass(frozen=True)
class Config:
    given: str  # the path as it was given
    path: pathlib.Path
    sha: str
    to: str
    link_name: str  # "" when it names no connector
    data_source: str | None  # None when it names no database

    @property
    def done(self):
        return self.to == NOTION and self.data_source is not None and self.link_name != ""

    def edited(self, target):
        """The text of the file when it names the target. The automation's own parser has checked it."""
        link_name = (self.data_source and self.link_name) or target.link_name
        return prepare_edit(str(self.path.parents[3]), {
            "target": {"kind": "automation_settings", "botDir": self.path.parents[2].name, "automation": self.path.stem},
            "expectedSha256": self.sha,
            "patch": {"report_to": NOTION, "notion.link_name": link_name,
                      "notion.data_source": f"collection://{target.data_source}"}})[-1]


class Record:
    """The record of an attempt. A change fails when another process changed the file since it was read here."""

    def __init__(self, home):
        if not os.path.isdir(home):
            raise Failure("usage", f"--home {home} is no folder")
        self.home = os.path.realpath(home)
        self.path = os.path.join(self.home, RECORD)
        raw = _read(self.path)
        self.sha = sha256_bytes(raw) if raw is not None else None
        self.data = json.loads(raw) if raw is not None else None

    def save(self, data):
        text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        write_file(self.home, self.path, text, RECORD, self.sha)
        self.sha, self.data = sha256_bytes(text.encode()), data

    def delete(self):
        if self.sha is not None:
            delete_file(self.home, self.path, self.sha)


def read_configs(paths):
    """Each file once, in the order given."""
    return [_read_config(given, pathlib.Path(real)) for real, given in {os.path.realpath(p): p for p in paths}.items()]


def _read_config(given, path):
    if len(path.parts) < 6 or path.parts[-3:-1] != ("config", "automations") or path.suffix != ".yaml":
        raise Failure("usage", f"{given}: not <bots root>/<bot>/config/automations/<automation>.yaml")
    raw = _read(path)
    if raw is None:
        raise Failure("config", f"{given}: there is no such file")
    try:
        data = parse_yaml(raw.decode("utf-8"))
    except (UnicodeDecodeError, YamlError) as e:
        raise Failure("config", f"{given}: {e}") from None
    to, problems = data.get("report_to", NONE), []
    # Read as one that does not use Notion yet, because what is missing for that is what the setup writes.
    found = parse({**data, "report_to": NONE if to == NOTION else to}, problems)
    if problems:
        raise Failure("config", f"{given}: {'; '.join(problems)}")
    data_source = None if found.data_source_id in ("", EXAMPLE_ID) else found.data_source_id
    return Config(given, path, sha256_bytes(raw), to, found.link_name, data_source)


def _read(path):
    """The content of the file, or None without one."""
    _, raw, error = read_file_bytes(str(path))
    if error:
        raise Failure("file", error)
    return raw


def check_configs(configs, link_name):
    """Fails when one of them cannot be saved. Returns the database that they name, or None. Its connector is link_name when
    none of them names one for it."""
    for config in configs:
        if config.to == GITHUB:
            raise Failure("config", f"{config.given}: report_to is {GITHUB}, and a setting that is there stays. Change it "
                                    f"to {NONE} first if these reports are to go to Notion")
    named = [config for config in configs if config.data_source]
    if len({config.data_source for config in named}) > 1:
        raise Failure("config", "the configs name different databases: " + ", ".join(
            f"{config.given} names collection://{config.data_source}" for config in named))
    for config in configs:
        if not config.done:
            config.edited(Target(link_name, EXAMPLE_ID))
    if not named:
        return None
    return Target(next((config.link_name for config in named if config.link_name), link_name), named[0].data_source)


def show(args):
    attempt, configs = Record(args.home).data, read_configs(args.configs)
    connectors, error = [], None
    try:
        with AppServer(client_name=CLIENT) as server:
            connectors = NotionSession(server, "", "", ()).accounts()["accounts"]
    except ConnectorError as e:
        error = str(e)
    return {"configs": [{"path": c.given, "report_to": c.to, "link_name": c.link_name or None, "data_source": c.data_source}
                        for c in configs],
            "attempt": attempt, "connectors": connectors, "connectors_error": error}


def page(args):
    with AppServer(client_name=CLIENT) as server:
        found = _fetch_page(NotionSession(server, args.link, "", {FETCH}), args.page)
    return {"title": found.get("title"), "url": found.get("url"),
            "audience": (found.get("visibility") or {}).get("audience")}


def make(args):
    # The record first: another process deletes it only after it has saved the configs.
    record, configs, made = Record(args.home), read_configs(args.configs), False
    target = check_configs(configs, args.link)
    if target is None and record.data and not args.not_in_notion:
        if record.data["data_source"] is None:
            raise Failure("unknown", _what_to_look_for(record.data))
        target = Target(record.data["link_name"], record.data["data_source"])
    try:
        if not all(config.done for config in configs):
            with AppServer(client_name=CLIENT) as server:
                if target is None:
                    target, made = _create(server, args, record, configs), True
                _check_columns(server, target)
        return _save(target, record, configs, made)
    except ERRORS as e:
        if not made:
            raise
        kind, message = _kind_and_message(e)
        raise Failure(kind, f"{message}\nThe database collection://{target.data_source} was made before this went wrong. To "
                            "go on with it, run make again without --not-in-notion, which would make another one.") from None


def use(args):
    record, configs = Record(args.home), read_configs(args.configs)
    named = check_configs(configs, args.link)
    with AppServer(client_name=CLIENT) as server:
        target = Target(args.link, _data_source_of(NotionSession(server, args.link, "", {FETCH}), args.database))
        if named and named.data_source != target.data_source:
            raise Failure("config", f"a config names another database already, collection://{named.data_source}, and a "
                                    "setting that is there stays")
        if not all(config.done for config in configs):
            _check_columns(server, target)
    return _save(target, record, configs, False)


def _create(server, args, record, configs):
    """The database that Notion makes now."""
    if not args.page:
        raise Failure("usage", "there is no database yet, so name the page to make it on with --page")
    notion = NotionSession(server, args.link, "", {FETCH, CREATE_DATABASE})
    parent = _fetch_page(notion, args.page)
    page_id = normalize_id(parent["id"])
    record.save({"link_name": args.link, "page": page_id, "page_url": parent.get("url") or args.page,
                 "title": DATABASE_TITLE, "data_source": None,
                 "asked_at": datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()})
    try:  # another process may have made one and deleted its record since the configs were read
        for config in configs:
            read_unchanged(str(config.path), config.sha)
    except ApiError:
        record.delete()
        raise
    try:
        found = _data_sources(notion.call(CREATE_DATABASE, {
            "schema": report_columns.create_table(), "title": DATABASE_TITLE,
            "parent": {"type": "page_id", "page_id": page_id}}))
        if len(found) != 1:
            raise Failure("unknown", f"the answer of {CREATE_DATABASE} names {len(found)} data sources, not one")
        record.save({**record.data, "data_source": found[0]})
    except ERRORS as e:
        raise Failure("unknown", f"{_what_to_look_for(record.data)} What went wrong: {e}") from None
    return Target(args.link, found[0])


def _what_to_look_for(record):
    return (f"Notion was asked at {record['asked_at']} to make the database \"{record['title']}\" on the page "
            f"{record['page_url']}, and it is unknown whether it did. Open that page and look for a database with that title "
            "made at about that time. If it is there, run use with its URL. If it is not, also after a few minutes, run make "
            "with --not-in-notion. Until then no other one is made.")


def _fetch_page(notion, url):
    found = notion.fetch_json(url)
    if (found.get("metadata") or {}).get("type") != "page" or not normalize_id(found.get("id")):  # the id is a URL
        raise Failure("page", f"{url} is no page of Notion")
    return found


def _data_source_of(notion, url):
    """The data source of the database with this URL, or the one that a collection:// URL names."""
    if url.startswith("collection://") and DATA_SOURCE_RE.fullmatch(url):
        return str(uuid.UUID(DATA_SOURCE_RE.fullmatch(url)[1]))
    found = notion.fetch_json(url)
    if (found.get("metadata") or {}).get("type") == "page":
        raise Failure("database", f"{url} is a page, not a database")
    sources = _data_sources(found.get("text", ""))
    if len(sources) != 1:
        listed = ", ".join(f"collection://{source}" for source in sources)
        raise Failure("database", f"{url} has {len(sources)} data sources, not one. Name one by its own URL: {listed or 'none'}")
    return sources[0]


def _data_sources(text):
    """The UUID of each data source that has a tag in the text, once."""
    return list(dict.fromkeys(str(uuid.UUID(found)) for found in _DATA_SOURCE_TAG.findall(text)))


def _check_columns(server, target):
    """Fails unless the reports of every kind can be written to the database."""
    wrong = report_columns.problems(
        NotionSession(server, target.link_name, target.data_source, {FETCH}).raw_schema(), *RESULTS)
    if wrong is None:
        raise Failure("unreadable", f"the answer of {FETCH} has no columns of collection://{target.data_source}, so no "
                                    "setting was written. Run this again")
    if wrong:
        raise Failure("columns", "\n- ".join((
            f"the columns of collection://{target.data_source} are not as the reports need them, so no setting was written:",
            *wrong)))


def _save(target, record, configs, made):
    written = [config for config in configs if not config.done]
    for config in written:
        write_file(str(config.path.parents[3]), str(config.path), config.edited(target), "automation_settings", config.sha)
    record.delete()
    return {"link_name": target.link_name, "data_source": target.data_source, "made": made,
            "written": [config.given for config in written],
            "unchanged": [config.given for config in configs if config.done]}


def _kind_and_message(error):
    if isinstance(error, Failure):
        return error.kind, str(error)
    if isinstance(error, ApiError):
        where = f"{error.extra['path']}: " if "path" in error.extra else ""
        return "config" if error.code == "validation_error" else error.code, where + error.message
    return "connector" if isinstance(error, ConnectorError) else "file", str(error)


def main(argv=None):
    parser = argparse.ArgumentParser(description="The Notion database for the reports of the bots.")
    commands = parser.add_subparsers(dest="command", required=True)
    for run, options in ((show, ("--home",)), (page, ("--link", "--page")), (make, ("--home", "--link")),
                         (use, ("--home", "--link", "--database"))):
        command = commands.add_parser(run.__name__)
        command.set_defaults(run=run)
        for option in options:
            command.add_argument(option, required=True)
        if run is make:
            command.add_argument("--page", help="the page to make the database on")
            command.add_argument("--not-in-notion", action="store_true", help="a person looked: the last one is not there")
        if run is not page:
            command.add_argument("configs", nargs="+", metavar="CONFIG")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(args.run(args), ensure_ascii=False, indent=2))
        return 0
    except ERRORS as e:
        return emit_error(*_kind_and_message(e), 1)


if __name__ == "__main__":
    sys.exit(main())
