#!/usr/bin/env bash
set -euo pipefail

# Tests that the owner hears once of Python that crashes in the precheck of any
# Automation, on a copy of orca/ whose parts it breaks.
#
#   ./orca/automations/tests/test-precheck-crashes.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/../../../dev/lib/system-bash.sh"
SANDBOX="$(mktemp -d)"
trap 'rm -rf "$SANDBOX"' EXIT
export HOME="$SANDBOX/home"
mkdir -p "$HOME"
export TMPDIR="$SANDBOX"
# A broken module must not load from what an earlier run compiled.
export PYTHONDONTWRITEBYTECODE=1
unset GH_TOKEN GITHUB_TOKEN GH_HOST

python3 "$SCRIPT_DIR/test_precheck_crashes.py"
