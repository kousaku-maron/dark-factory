#!/usr/bin/env bash
set -euo pipefail

# Tests the shared modules in orca/lib that bots import (notion_codex, notion_rows, worker_model, yaml_subset, bot_config_api, pr_artifact, commit_status, closed_pr_links, verification_artifacts, verification_text, pr_stack, pr_authors, pr_checks, worker_runs, worker_turn, closing_refs, issue_marks, machine_gate, repo_visibility, report_to, report_pages, report_queue, report_columns, report_sender, orca_items, reminders, crash-notice.sh, crash_exit),
# against in-memory stand-ins, never the real Codex, Notion, or Orca CLI.
#
#   ./orca/lib/tests/test-orca-lib.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/../../../dev/lib/system-bash.sh"
SANDBOX="$(mktemp -d)"
trap 'rm -rf "$SANDBOX"' EXIT
export HOME="$SANDBOX/home"
mkdir -p "$HOME"
export TMPDIR="$SANDBOX"
# The compiled modules are kept for the whole run, outside the repository.
export PYTHONPYCACHEPREFIX="$SANDBOX/pycache"
# A test that forgets its fake must not reach the real one.
export CODEX_BIN=/nonexistent/codex
unset CODEX_HOME ORCA_BOTS_ROOT ORCA_CLI_COMMAND

cd "$SCRIPT_DIR/.."
python3 "$SCRIPT_DIR/../../../dev/lib/unittest_parallel.py" tests
