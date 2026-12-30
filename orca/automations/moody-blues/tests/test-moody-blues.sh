#!/usr/bin/env bash
set -euo pipefail

# Tests what orca/automations/moody-blues promises, against a fake gh
# (tests/fake_gh.py), never the real GitHub: config parsing, glob matching,
# CI green filtering, paginated files lookup, immutable artifact storage,
# noise prevention, exit codes, and the Automation precheck wrapper.
#
# It also checks every decision that the prechecks of the tests made
# (tests/decision_pairs.py). To keep them, as {"facts", "answer"} per line of
# <folder>/decisions.jsonl:
#
#   ./orca/automations/moody-blues/tests/test-moody-blues.sh
#   MOODY_BLUES_DECISIONS=<folder> ./orca/automations/moody-blues/tests/test-moody-blues.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/../../../../dev/lib/system-bash.sh"
SANDBOX="$(mktemp -d)"
trap 'rm -rf "$SANDBOX"' EXIT
export HOME="$SANDBOX/home"
mkdir -p "$HOME"
export TMPDIR="$SANDBOX"
# The compiled modules are kept for the whole run, outside the repository.
export PYTHONPYCACHEPREFIX="$SANDBOX/pycache"
# A test that forgets its fake must not reach the real one.
export CODEX_BIN=/nonexistent/codex
unset GH_TOKEN GITHUB_TOKEN GH_HOST

mkdir -p "${MOODY_BLUES_DECISIONS:=$SANDBOX/decisions}"
MOODY_BLUES_DECISIONS="$(CDPATH='' cd -- "$MOODY_BLUES_DECISIONS" && pwd)"
export MOODY_BLUES_DECISIONS

cd "$SCRIPT_DIR/.."
PYTHONPATH="$SCRIPT_DIR/recorder" python3 "$SCRIPT_DIR/../../../../dev/lib/unittest_parallel.py" tests
python3 "$SCRIPT_DIR/decision_pairs.py" "$MOODY_BLUES_DECISIONS"
