"""Writes the reports that are due to Notion, in a process that nobody waits for.

    start(".../scripts/send_reports.py", home)     # in the precheck

    send_waiting(report_to, Bot("my-automation", ...))     # in send_reports.py, with its own lock held

Only one process at a time may be in send_waiting, or two of them make two pages of one report. The bot has that lock.
Python standard library only.
"""
from __future__ import annotations

import contextlib
import dataclasses
import datetime
import os
import signal
import subprocess
import sys
from collections.abc import Callable

import report_columns
import report_queue
from codex_connector import AppServer, ConnectorError, ToolError
from notion_codex import FETCH, Failure
from report_pages import ReportPages

SECONDS = 120  # for all reports of one run


class OutOfTime(Exception):
    """The time of the run is over."""


@dataclasses.dataclass(frozen=True)
class Bot:
    """What send_waiting needs of a bot. A change saves fn(what is saved now) under the lock of the bot, so that nothing
    another command saved in between is lost."""
    name: str  # of the Automation
    kind: str  # of its reports, one of report_page_text
    read: Callable  # () -> the reports of report_queue
    render: Callable  # (key) -> the Report, or None when nothing is saved for it any more
    change: Callable  # (fn), for the reports
    read_columns: Callable  # () -> the record of report_columns, or None
    change_columns: Callable  # (fn), for that record


def start(script, home):
    """Starts the script with --home and returns at once. It runs on when this process ends, or the group of it is killed,
    and has none of its pipes. A shell starts it, so that it is no child of this process, which will not wait for it."""
    command = [sys.executable, os.path.abspath(script), "--home", os.path.abspath(home)]
    try:
        subprocess.run(["/bin/sh", "-c", '"$@" &', "sh", *command], start_new_session=True, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        print(f"warning: {os.path.basename(script)} did not start in this run: {e}", file=sys.stderr)


def send_waiting(report_to, bot, *, seconds=SECONDS):
    """Writes the page of each report that is due, and ends after seconds. Call it in the main thread.

    Codex starts only when a page needs another text, or when the columns were wrong at the last look. A report that fails is
    saved with its error, and the next one follows. A run at least 10 minutes later tries it again (report_queue.ready).
    Without Codex or its connector, or after seconds, the run ends. While the columns are wrong no page is written, and the
    reports stay as they are, so that the run that finds the columns right writes them all."""
    # Codex is closed when the alarm is off again.
    with contextlib.ExitStack() as codex, contextlib.suppress(OutOfTime), _alarm(seconds):
        pages, looked, columns = None, False, bot.read_columns()
        if report_columns.is_about(columns, report_to):
            if report_columns.waits(columns, _now()):
                return
            bot.change_columns(lambda saved: report_columns.checking(saved, _now()))
            try:
                pages = _open(codex, report_to, bot)
                wrong = _look(pages, bot)
                if wrong is None:
                    raise Failure("unknown", f"the answer of {FETCH} has no columns")
            except Exception as e:
                error = _said(e)
                bot.change_columns(lambda saved: report_columns.check_failed(saved, error))
                return
            if wrong:
                return
            looked = True
        reports = bot.read()
        for key in report_queue.ready(reports, _now()):
            entry = reports[key]
            due, page, tried_at = entry["due"], entry["page"], entry["tried_at"]
            try:
                report = bot.render(key)
                if report is None:
                    bot.change(lambda saved: report_queue.dropped(saved, key, due))
                    continue
                digest = report.digest()
                if not page or digest != entry["digest"]:
                    if pages is None:
                        pages = _open(codex, report_to, bot)
                    if not looked:
                        if _look(pages, bot):
                            return
                        looked = True
                    bot.change(lambda saved: report_queue.tried(saved, key, _now()))
                    page = pages.put(report, report_queue.new_page(reports, key, _now()))
                    tried_at = _now()
                bot.change(lambda saved: report_queue.sent(saved, key, due, page, digest, tried_at))
            except Exception as e:
                error = _said(e)
                bot.change(lambda saved: report_queue.failed(saved, key, error, _now()))
                if _ends_the_run(e):
                    return


def _open(codex, report_to, bot):
    """The pages, through a codex that ends with the run."""
    server = codex.enter_context(AppServer(client_name=bot.name))
    return ReportPages(server, report_to.link_name, report_to.data_source_id)


def _look(pages, bot):
    """What report_columns.problems says about the columns as they are now, after it is saved for the owner."""
    wrong = report_columns.problems(pages.raw_schema(), bot.kind)
    if wrong is not None:
        bot.change_columns(lambda saved: report_columns.found(saved, pages.data_source_id, wrong, bot.name, _now()))
    return wrong


def _said(error):
    return f"{type(error).__name__}: {error}"


def _ends_the_run(error):
    """Whether the next report would fail for the same reason."""
    if isinstance(error, Failure):
        return error.kind == "account"
    return isinstance(error, OutOfTime) or (isinstance(error, ConnectorError) and not isinstance(error, ToolError))


@contextlib.contextmanager
def _alarm(seconds):
    """Raises OutOfTime in the main thread after seconds, wherever it is."""
    def ring(*_):
        raise OutOfTime(f"no end after {seconds} seconds, so it is unknown whether Notion has the page; a later run looks")

    before = signal.signal(signal.SIGALRM, ring)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)


def _now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()
