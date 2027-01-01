#!/usr/bin/env bash
set -euo pipefail

# Tests lib/station.py through the sample station of dev/station-template/, laid out as a release will have them
# (station_cases.py). It needs no Blood.
#
#   ./apps/dark-factory/tests/test-station.sh [NAME OF A TEST, as in station_cases.Scan...]

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/../../../dev/lib/system-bash.sh"
ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../../.." && pwd)"
SANDBOX="$(mktemp -d)"
trap 'rm -rf "${SANDBOX:?}"' EXIT
export HOME="$SANDBOX/home" TMPDIR="$SANDBOX/tmp"
RELEASE="$SANDBOX/release"
mkdir -p "$HOME" "$TMPDIR" "$RELEASE/lib" "$RELEASE/stations/crazy-diamond"
# test-reads: orca/lib/locked_files.py orca/lib/pr_stack.py
cp "$ROOT/apps/dark-factory/lib/station.py" "$ROOT/orca/lib/locked_files.py" "$ROOT/orca/lib/pr_stack.py" "$RELEASE/lib/"
cp -R "$ROOT/dev/station-template/scripts" "$RELEASE/stations/crazy-diamond/"
if [[ $# -eq 0 ]]; then set -- station_cases; fi
STATION_RELEASE="$RELEASE" PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SCRIPT_DIR:$RELEASE/lib" python3 -m unittest "$@"
echo "test-station: all passed."
