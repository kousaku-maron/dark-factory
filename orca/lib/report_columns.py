"""Whether the columns of the owner's Notion database are as the reports need them. Pure functions on the schema that Notion
gives, and on what a bot saves as columns.json while they are not:

    {"data_source": id, "problems": [sentence], "message": all of it for the owner, "since": ISO time,
     "checked_at": ISO time of the last look, "error": why that look said nothing or null, "reported": the owner was told,
     "told": on which item and when (reminders.py), only once they were, "taken_at": ISO time when jobs.py handed it to an
     agent, only once it did}

Without that file the columns are right, or nobody has looked. Each function returns a new record, None for no file, and
saving it is up to the caller. Python standard library only.
"""
from __future__ import annotations

import datetime

import report_page_text as text
from notion_codex import option_names
from report_to import NOTION

WAIT = datetime.timedelta(minutes=10)  # between two looks at columns that are wrong
_SQL_TYPES = {"text": "RICH_TEXT"}  # every other type has its own name there


def create_table():
    """The statement that makes a database with these columns, for reports of every kind, in the syntax of Notion's
    notion-create-database."""
    options = _options(text.RESULTS)
    return "CREATE TABLE ({})".format(", ".join(
        f'"{name}" {_SQL_TYPES.get(kind, kind.upper())}' + _option_list(options.get(name)) for name, kind in text.COLUMNS.items()))


def _options(kinds):
    """{column: the options that reports of these kinds need in it}"""
    return {text.KIND: tuple(kinds), text.RESULT: tuple(result for kind in kinds for result in text.RESULTS[kind])}


def _option_list(options):
    return "({})".format(", ".join(f"'{option}'" for option in options)) if options else ""


def problems(schema, *kinds):
    """One sentence for each thing the owner has to change before reports of these kinds can be written, or None when the
    schema (NotionSession.raw_schema) is empty: such an answer says nothing about the columns."""
    if not schema:
        return None
    needed = _options(kinds)
    types = {name: "text" if entry.get("type") == "rich_text" else entry.get("type") for name, entry in schema.items()}
    title = next((name for name, found in types.items() if found == "title"), text.TITLE)
    sentences = []
    for name, wanted in text.COLUMNS.items():
        found, options = types.get(name), needed.get(name, ())
        if name == text.TITLE and title != text.TITLE:
            sentences += [text.taken_title(found)] if found else []
            sentences.append(text.other_title(title))
        elif found is None or (found == "title" and wanted != "title"):  # the title column gets another name
            sentences.append(text.missing_column(name, wanted, options))
        elif found != wanted:
            sentences.append(text.wrong_type(name, found, wanted, options))
        elif schema[name].get("options") is not None:  # without them it is unknown which ones there are
            there = option_names(schema[name])
            sentences += [text.missing_option(name, option) for option in options if option not in there]
    return sentences


def is_about(record, report_to):
    """Whether the record is about the database that the reports go to now."""
    return record is not None and report_to.to == NOTION and record["data_source"] == report_to.data_source_id


def waits(record, now):
    """Whether the last look was too short a time ago for another one."""
    age = datetime.datetime.fromisoformat(now) - datetime.datetime.fromisoformat(record["checked_at"])
    return datetime.timedelta(0) <= age < WAIT  # less than 0 when the clock was wrong


def checking(record, now):
    """A look starts. Saved before it, so that a run that is killed waits too."""
    return record and {**record, "checked_at": now}


def check_failed(record, error):
    """The look ended with that error, so what was wrong before still counts."""
    return record and {**record, "error": error}


def found(record, data_source, wrong, automation, now):
    """The record after a look that found these problems. What was noted in it stays, such as that the owner was told, until one
    of them is new."""
    if not wrong:
        return None
    known = record is not None and record["data_source"] == data_source and set(wrong) <= set(record["problems"])
    return {"since": now, "reported": False, **(record if known else {}), "data_source": data_source, "problems": wrong,
            "message": text.columns_message(automation, wrong), "checked_at": now, "error": None}


def warning(record):
    """The line for the log of a run."""
    error = f" (the last look at them failed: {record['error']})" if record["error"] else ""
    return f"warning: no report is written to Notion until its columns are right{error}: {' '.join(record['problems'])}"
