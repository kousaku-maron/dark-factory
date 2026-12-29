"""Writes the reports that are due to Notion, in a process that nobody waits for.

    start(".../scripts/send_reports.py", home)     # in the precheck

    send_waiting(report_to, "my-automation", read, render, change)     # in send_reports.py, with its own lock held

Only one process at a time may be in send_waiting, or two of them make two pages of one report. The bot has that lock.
Python standard library only.
"""
from __future__ import annotations

import contextlib
import datetime
import os
import signal
import subprocess
import sys

import report_queue
from codex_connector import AppServer, ConnectorError, ToolError
from notion_codex import Failure
from report_pages import ReportPages

SECONDS = 120  # for all reports of one run


class OutOfTime(Exception):
    """The time of the run is over."""


def start(script, home):
    """Starts the script with --home and returns at once. It runs on when this process ends, or the group of it is killed,
    and has none of its pipes. A shell starts it, so that it is no child of this process, which will not wait for it."""
    command = [sys.executable, os.path.abspath(script), "--home", os.path.abspath(home)]
    try:
        subprocess.run(["/bin/sh", "-c", '"$@" &', "sh", *command], start_new_session=True, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        print(f"warning: {os.path.basename(script)} did not start, so no report goes to Notion in this run: {e}", file=sys.stderr)


def send_waiting(report_to, client_name, read, render, change, *, seconds=SECONDS):
    """Writes the page of each report that is due, and ends after seconds. Call it in the main thread.

    read() gives the reports of report_queue. render(key) gives the Report, or None when nothing is saved for it any more.
    change(fn) saves fn(reports) under the lock of the bot. Codex starts only when a page needs another text. A report that
    fails is saved with its error, and the next one follows. A run at least 10 minutes later tries it again
    (report_queue.ready). Without Codex or its connector, or after seconds, the run ends."""
    pages = None
    # Codex is closed when the alarm is off again.
    with contextlib.ExitStack() as codex, contextlib.suppress(OutOfTime), _alarm(seconds):
        reports = read()
        for key in report_queue.ready(reports, _now()):
            entry = reports[key]
            due, page, tried_at = entry["due"], entry["page"], entry["tried_at"]
            try:
                report = render(key)
                if report is None:
                    change(lambda saved: report_queue.dropped(saved, key, due))
                    continue
                digest = report.digest()
                if not page or digest != entry["digest"]:
                    if pages is None:
                        server = codex.enter_context(AppServer(client_name=client_name))
                        pages = ReportPages(server, report_to.link_name, report_to.data_source_id)
                    change(lambda saved: report_queue.tried(saved, key, _now()))
                    page = pages.put(report, report_queue.new_page(reports, key, _now()))
                    tried_at = _now()
                change(lambda saved: report_queue.sent(saved, key, due, page, digest, tried_at))
            except Exception as e:
                error = f"{type(e).__name__}: {e}"
                change(lambda saved: report_queue.failed(saved, key, error, _now()))
                if _ends_the_run(e):
                    return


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
