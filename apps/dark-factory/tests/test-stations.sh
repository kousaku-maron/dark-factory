#!/usr/bin/env bash
set -euo pipefail

# Tests copy-stations.sh: what it copies out of a clone runs without the clone. It needs no Blood.
#
#   ./apps/dark-factory/tests/test-stations.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/../../../dev/lib/system-bash.sh"
ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../../.." && pwd -P)"
# Without the links in the path, because macOS has its temporary folder behind one.
SANDBOX="$(cd "$(mktemp -d)" && pwd -P)"
trap 'rm -rf "${SANDBOX:?}"' EXIT
export HOME="$SANDBOX/home" TMPDIR="$SANDBOX/tmp"
unset PYTHONPATH
mkdir -p "$HOME" "$TMPDIR" "$SANDBOX/elsewhere" "$SANDBOX/bot" "$SANDBOX/clone/apps/dark-factory/src" "$SANDBOX/clone/orca"
echo '{"id": "abc"}' >"$SANDBOX/bot/bot.json"

fail() { echo "FAIL: $*" >&2; exit 1; }
equal() { [[ "$2" == "$3" ]] || fail "$1: expected '$3', got '$2'"; }

# A clone in which somebody ran the stations and opened the folders in the Finder.
cp "$ROOT/apps/dark-factory/copy-stations.sh" "$SANDBOX/clone/apps/dark-factory/"
cp -R "$ROOT/apps/dark-factory/src/stations" "$SANDBOX/clone/apps/dark-factory/src/"
cp -R "$ROOT/orca/automations" "$ROOT/orca/lib" "$SANDBOX/clone/orca/"
for folder in lib lib/codex_connector automations/aerosmith/scripts; do
  mkdir -p "$SANDBOX/clone/orca/$folder/__pycache__"
  touch "$SANDBOX/clone/orca/$folder/__pycache__/old.pyc" "$SANDBOX/clone/orca/$folder/.DS_Store"
done
VERSION="$SANDBOX/a version"
"$SANDBOX/clone/apps/dark-factory/copy-stations.sh" "$VERSION"
rm -rf "${SANDBOX:?}/clone"

equal "the stations" "$(ls "$VERSION/stations")" "$(ls "$ROOT/apps/dark-factory/src/stations")"
equal "what does not belong there" "$(find "$VERSION" -name tests -o -name __pycache__ -o -name .DS_Store -o -name 'bot_config*')" ""
for file in LICENSE NOTICE; do
  [[ -s "$VERSION/stations/moody-blues/prompts/codex-review/$file" ]] || fail "the $file of the review prompt is missing"
done

cd "$SANDBOX/elsewhere"
for station in "$VERSION"/stations/*; do
  name="$(basename "$station")"
  [[ -s "$station/skills/$name/SKILL.md" ]] || fail "$name has no SKILL.md"
  python3 "$station/scripts/jobs.py" --home "$SANDBOX/bot" scan --look >"$SANDBOX/jobs" 2>"$SANDBOX/said" || fail "$name does not start: $(cat "$SANDBOX/said")"
  python3 -c 'import json, sys; json.load(sys.stdin)["jobs"]' <"$SANDBOX/jobs" || fail "$name printed: $(cat "$SANDBOX/jobs")"
  python3 - "$station/scripts" "$ROOT" "$(echo "$name" | tr - _)" <<'PYTHON' || fail "a module of $name cannot be imported, or not from the version"
import importlib, os, sys
scripts, clone, first = sys.argv[1:]
sys.path.insert(0, scripts)
importlib.import_module(first)  # puts lib/ on sys.path
for file in sorted(os.listdir(scripts)):
    if file.endswith(".py"):
        importlib.import_module(file[:-3])
outside = [m.__file__ for m in list(sys.modules.values()) if (getattr(m, "__file__", None) or "").startswith(clone + os.sep)]
sys.exit(f"from the repository: {outside}" if outside else 0)
PYTHON
done
echo "test-stations: all passed."
