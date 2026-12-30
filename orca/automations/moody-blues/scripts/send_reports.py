#!/usr/bin/env python3
"""Writes the reports that are due to Notion, one page per verified commit.

    send_reports.py [--home DIR]

The precheck starts it when a report is due, or while the columns in Notion are wrong, and does not wait for it
(orca/lib/report_sender.py). One runs at a time: it ends at once while another one has <state>/reports.lock. It takes
<state>/state.lock only to read and write <state>/reports.json and <state>/columns.json, never while it talks to Notion.
A program makes each page from the saved artifacts, and nothing of it goes to GitHub. Python standard library only.
"""
from __future__ import annotations

import sys

import artifact_store
import cli_args
import moody_blues
import report_queue
import report_sender
import state_files
import state_writer
from report_page_text import FAILED, PASSED, VERIFICATION
from report_pages import Report
from report_to import NOTION
from verification_text import render_verification_report


def report_of(artifacts_dir, key):
    """The Report of a key of reports.json as of its commit, so that a page sent late does not tell of later runs. None
    when no artifact is saved for it."""
    repo, number, sha = report_queue.split_key(key)
    artifacts = artifact_store.artifacts_until(artifacts_dir, repo, number, sha)
    if not artifacts:
        return None
    blocking = artifact_store.standing_severities(artifacts).count("blocking")
    return Report(repo, number, sha, VERIFICATION, f"#{number} {artifacts[0]['pr_title']}", FAILED if blocking else PASSED,
                  blocking, render_verification_report(artifacts[0], history=artifacts))


def send(cfg):
    state = state_files.State.from_dir(cfg.state_dir)

    def read():
        # Under the lock, because a report is due a moment before its artifact is saved.
        with state_writer.locked(state):
            return state_files.read_json(state.reports) or {}

    def change(fn):
        with state_writer.locked(state) as writer:
            writer.write_reports(fn(state_files.read_json(state.reports) or {}))

    def change_columns(fn):
        with state_writer.locked(state) as writer:
            writer.write_columns(fn(state_files.read_json(state.columns)))

    bot = report_sender.Bot("moody-blues", VERIFICATION, read, lambda key: report_of(cfg.artifacts_dir, key), change,
                            lambda: state_files.read_json(state.columns), change_columns)
    with state_writer.sending(state):
        report_sender.send_waiting(cfg.report_to, bot)


def main(argv):
    home, rest = cli_args.home_arg(argv)
    if rest:
        return cli_args.usage_exit("usage: send_reports.py [--home DIR]")
    try:
        cfg = moody_blues.load_config(home)
        if cfg.report_to.to == NOTION:
            send(cfg)
    except (moody_blues.ConfigError, state_writer.LockBusy) as e:
        print(f"no report was sent: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
