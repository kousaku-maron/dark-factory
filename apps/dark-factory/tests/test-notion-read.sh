#!/usr/bin/env bash
set -euo pipefail

# Builds dark-factory and runs its server against stand-ins for GitHub and for Codex with its connection to Notion: what it
# writes to outside/tickets.json of a box, and what it does when Notion does not give all of it (notion_read_cases.py).
#
#   ./apps/dark-factory/tests/test-notion-read.sh [NAME OF A TEST, as in notion_read_cases.Tickets...]

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/../../../dev/lib/system-bash.sh"
ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../../.." && pwd)"
PACKAGE="$ROOT/apps/dark-factory"
version="$(sed -n 's/^ *toolchain: "\(.*\)"$/\1/p' "$PACKAGE/workspace.blood")"
BLOOD="${DARK_FACTORY_BLOOD:-$HOME/.blood/toolchains/v$version/blood}"
if [[ ! -x "$BLOOD" ]]; then
  echo "test-notion-read: SKIPPED, because there is no Blood at $BLOOD."
  exit 0
fi
if ! command -v jq >/dev/null; then
  echo "test-notion-read: the stand-in for gh needs jq. Install it." >&2
  exit 1
fi
SANDBOX="$(mktemp -d)"
trap 'rm -rf "${SANDBOX:?}"' EXIT
export HOME="$SANDBOX/home" XDG_CACHE_HOME="$SANDBOX/cache" TMPDIR="$SANDBOX/tmp" DARK_FACTORY_BLOOD="$BLOOD"
# A test that forgets its stand-in must not reach the real one.
export CODEX_BIN=/nonexistent/codex
unset CODEX_HOME
mkdir -p "$HOME" "$TMPDIR" "$SANDBOX/lib/codex_connector"
"$PACKAGE/build.sh" "$SANDBOX/release"
tar -xzf "$SANDBOX/release/dark-factory-linux-x86_64.tar.gz" -C "$SANDBOX" dark-factory
# test-reads: orca/lib/notion_rows.py orca/lib/notion_codex.py orca/lib/codex_connector/__init__.py orca/lib/tests/fake_codex.py
cp "$ROOT/orca/lib/notion_rows.py" "$ROOT/orca/lib/notion_codex.py" "$SANDBOX/lib/"
cp "$ROOT"/orca/lib/codex_connector/*.py "$SANDBOX/lib/codex_connector/"
if [[ $# -eq 0 ]]; then set -- notion_read_cases; fi
DARK_FACTORY_BUILT="$SANDBOX/dark-factory" RELEASE_LIB="$SANDBOX/lib" PYTHONDONTWRITEBYTECODE=1 \
  PYTHONPATH="$SCRIPT_DIR:$ROOT/orca/lib/tests" python3 -m unittest "$@"
echo "test-notion-read: all passed."
