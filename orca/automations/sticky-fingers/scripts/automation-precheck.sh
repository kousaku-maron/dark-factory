#!/usr/bin/env bash
set -uo pipefail

# The --precheck command of the Orca Automation that install.sh registers. That
# Automation stays disabled, because dark-factory starts the work. When somebody
# enables it, this skips every run, but for a crash of its Python, which the
# agent tells the owner (orca/lib/crash-notice.sh).
#
#   automation-precheck.sh [<bot home>]   (default: the current directory)

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
BOT_HOME="${1:-$PWD}"
. "$(CDPATH='' cd -P -- "$SCRIPT_DIR/../../../lib" && pwd)/crash-notice.sh"

run_python "$BOT_HOME/state/sticky-fingers" "$SCRIPT_DIR/precheck.py" --home "$BOT_HOME"
exit 1
