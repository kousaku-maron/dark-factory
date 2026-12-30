#!/usr/bin/env python3
"""Writes the verification-triage reports that are due to their pages in Notion.

    send_reports.py [--home DIR]

The precheck starts it with start_if_due and never waits for it, and so does `state.py publish-triage`. Each page is made
from what is saved when it is sent, without AI. What fails stays due in reports.json for a later run. Exit codes: 0 done;
1 busy, because another one sends or a command keeps state.lock; 2 usage; 10 config.
"""
import os
import sys

import cli_args
import crazy_diamond
import report_columns
import report_queue
import report_sender
import state_files
import state_writer
import triage_report
import verifier_questions
import verifier_triage
from report_page_text import TRIAGE
from report_to import NOTION


def start(home):
    report_sender.start(__file__, home)


def start_if_due(cfg, state, home):
    """Starts a process of this script when a report waits, or while the columns in Notion are wrong. Warns about each
    report that failed before."""
    if os.path.exists(state.columns):
        with state_writer.locked(state) as writer:
            if not wrong_columns(cfg, state):  # it is about a database that the reports do not go to
                writer.write_columns(None)
    if cfg.report_to.to != NOTION:
        return
    reports = state_files.read_json(state.reports, {})
    waiting = report_queue.waiting(reports)
    for key in waiting:
        if reports[key]["error"]:
            print(f"warning: the report of {key} could not be written to Notion and is tried again: {reports[key]['error']}",
                  file=sys.stderr)
    columns = wrong_columns(cfg, state)
    if columns:
        print(report_columns.warning(columns), file=sys.stderr)
    if waiting or columns:
        start(home)


def wrong_columns(cfg, state):
    """The columns.json about the database that the reports go to, or None."""
    columns = state_files.read_json(state.columns)
    return columns if report_columns.is_about(columns, cfg.report_to) else None


def send(cfg, state):
    def read():
        # Under the lock, so that what made a report due is saved too.
        with state_writer.locked(state):
            return state_files.read_json(state.reports, {})

    def render(key):
        with state_writer.locked(state):
            lines = verifier_questions.read_log(state.verifier_questions)
            entries = verifier_triage.read_log(state.verifier_triage)
        return triage_report.page(entries, verifier_questions.fold(lines, entries), cfg.verifier_artifacts_dir, key)

    def change(fn):
        with state_writer.locked(state) as writer:
            writer.write_reports(fn(state_files.read_json(state.reports, {})))

    def change_columns(fn):
        with state_writer.locked(state) as writer:
            writer.write_columns(fn(state_files.read_json(state.columns)))

    bot = report_sender.Bot("crazy-diamond", TRIAGE, read, render, change, lambda: state_files.read_json(state.columns),
                            change_columns)
    report_sender.send_waiting(cfg.report_to, bot)


def main(argv):
    home, rest = cli_args.home_arg(argv)
    if rest:
        return cli_args.usage_exit("usage: send_reports.py [--home DIR]")
    try:
        cfg = crazy_diamond.load_config(home)
    except crazy_diamond.ConfigError as e:
        print(e, file=sys.stderr)
        return 10
    if cfg.report_to.to != NOTION:
        return 0
    state = state_files.State(cfg.state_dir)
    try:
        with state_writer.sending(state):
            send(cfg, state)
    except state_writer.LockBusy as e:
        print(f"busy: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
