#!/usr/bin/env bash
set -euo pipefail

# Tests what orca/automations/sticky-fingers promises.
#
#   ./orca/automations/sticky-fingers/tests/test-sticky-fingers.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/../../../../dev/lib/system-bash.sh"
SANDBOX="$(mktemp -d)"
trap 'rm -rf "$SANDBOX"' EXIT
export HOME="$SANDBOX/home"
mkdir -p "$HOME"
export TMPDIR="$SANDBOX"
# The compiled modules are kept for the whole run, outside the repository.
export PYTHONPYCACHEPREFIX="$SANDBOX/pycache"
unset GH_TOKEN GITHUB_TOKEN GH_HOST

cd "$SCRIPT_DIR/.."
python3 "$SCRIPT_DIR/../../../../dev/lib/unittest_parallel.py" tests
