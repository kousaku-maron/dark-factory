#!/usr/bin/env bash
set -uo pipefail

# The --precheck command of the Orca Automation. Exit 0 wakes the agent, any
# other exit skips this run. A stop wakes the agent once, to write a stop item,
# until state.py ack-stop marks it reported. Wrong columns in Notion do the
# same until state.py ack-columns.
# What goes on for a day after that wakes it again, each day, for a reminder.
# A crash of its Python wakes it too (orca/lib/crash-notice.sh).
#
#   automation-precheck.sh [<bot home>]   (default: the current directory)

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
BOT_HOME="${1:-$PWD}"
STATE="$BOT_HOME/state/moody-blues"
. "$(CDPATH='' cd -P -- "$SCRIPT_DIR/../../../lib" && pwd)/crash-notice.sh"

run_python "$STATE" "$SCRIPT_DIR/precheck.py" --home "$BOT_HOME"
rc=$?
if [[ "$rc" -eq 0 ]]; then
  exit 0
fi
if [[ "$rc" -ge 10 ]]; then
  run_python "$STATE" "$SCRIPT_DIR/state.py" --home "$BOT_HOME" unreported-stop && exit 0
  run_python "$STATE" "$SCRIPT_DIR/state.py" --home "$BOT_HOME" unreported-columns && exit 0
fi
run_python "$STATE" "$SCRIPT_DIR/state.py" --home "$BOT_HOME" reminder-due && exit 0
exit 1
