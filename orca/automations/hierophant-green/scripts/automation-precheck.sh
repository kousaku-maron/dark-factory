#!/usr/bin/env bash
set -uo pipefail

# The --precheck command of the Orca Automation. Exit 0 wakes the agent, any
# other exit skips this run. A crash of its Python wakes the agent too, to tell the
# owner (orca/lib/crash-notice.sh).
#
#   automation-precheck.sh [<bot home>]   (default: the current directory)

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
BOT_HOME="${1:-$PWD}"
. "$(CDPATH='' cd -P -- "$SCRIPT_DIR/../../../lib" && pwd)/crash-notice.sh"

run_python "$BOT_HOME/state/hierophant-green" "$SCRIPT_DIR/precheck.py" --home "$BOT_HOME"
