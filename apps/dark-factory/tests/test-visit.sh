#!/usr/bin/env bash
set -euo pipefail

# Builds dark-factory as it is once crazy-diamond and sticky-fingers have the mark `per_box`, with the sample of
# dev/station-template/ in their place, and runs its server against a stand-in for GitHub (visit_cases.py and note_cases.py),
# and `job next` with what it hands out (handout_cases.py) and against a stand-in for Orca (outage_cases.py).
#
#   ./apps/dark-factory/tests/test-visit.sh [NAME OF A TEST, as in visit_cases.Visits...]

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/../../../dev/lib/system-bash.sh"
ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../../.." && pwd)"
PACKAGE="$ROOT/apps/dark-factory"
version="$(sed -n 's/^ *toolchain: "\(.*\)"$/\1/p' "$PACKAGE/workspace.blood")"
BLOOD="${DARK_FACTORY_BLOOD:-$HOME/.blood/toolchains/v$version/blood}"
if [[ ! -x "$BLOOD" ]]; then
  echo "test-visit: SKIPPED, because there is no Blood at $BLOOD."
  exit 0
fi
if ! command -v jq >/dev/null; then
  echo "test-visit: the stand-in for gh needs jq. Install it." >&2
  exit 1
fi
SANDBOX="$(mktemp -d)"
trap 'rm -rf "${SANDBOX:?}"' EXIT
export HOME="$SANDBOX/home" XDG_CACHE_HOME="$SANDBOX/cache" TMPDIR="$SANDBOX/tmp" DARK_FACTORY_BLOOD="$BLOOD"
RELEASE="$SANDBOX/current"
# Where it is in a clone, because copy-stations.sh, which build.sh calls, reads orca/ beside apps/.
COPY="$SANDBOX/clone/apps/dark-factory"
mkdir -p "$HOME" "$TMPDIR" "$COPY" "$RELEASE/lib" "$RELEASE/stations"
cp -R "$PACKAGE/src" "$PACKAGE/workspace.blood" "$PACKAGE/package.lock" "$PACKAGE/build.sh" "$PACKAGE/copy-stations.sh" "$PACKAGE/install.sh" "$PACKAGE/VERSION" "$COPY/"
ln -s "$ROOT/orca" "$SANDBOX/clone/orca"
for name in crazy-diamond sticky-fingers; do
  station="$COPY/src/stations/$name/station.blood"
  sed 's/timeout_minutes: 1 }/timeout_minutes: 1, per_box: true }/' "$PACKAGE/src/stations/$name/station.blood" >"$station"
  if ! grep -q 'per_box: true' "$station"; then
    echo "test-visit: $name did not get the mark in $station. Change the sed above." >&2
    exit 1
  fi
  mkdir "$RELEASE/stations/$name"
  cp -R "$ROOT/dev/station-template/scripts" "$RELEASE/stations/$name/"
done
"$COPY/build.sh" "$SANDBOX/built"
tar -xzf "$SANDBOX/built/"*.tar.gz -C "$SANDBOX" dark-factory
# test-reads: orca/lib/locked_files.py orca/lib/pr_stack.py
cp "$PACKAGE/lib/station.py" "$ROOT/orca/lib/locked_files.py" "$ROOT/orca/lib/pr_stack.py" "$RELEASE/lib/"
if [[ $# -eq 0 ]]; then set -- visit_cases note_cases handout_cases outage_cases; fi
DARK_FACTORY_BUILT="$SANDBOX/dark-factory" STATION_RELEASE="$RELEASE" PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SCRIPT_DIR" python3 -m unittest "$@"
echo "test-visit: all passed."
