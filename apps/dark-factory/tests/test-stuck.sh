#!/usr/bin/env bash
set -euo pipefail

# Builds dark-factory and runs it against stand-ins for gh, orca, and two stations: it finds what no station goes on with
# (stuck_cases.py) and CI that stays red on the default branch (main_ci_cases.py), asks the owner, and does what they answer.
# It also takes the reports of the bots about their jobs (report_cases.py), finds those that nobody reports (lost_cases.py),
# and keeps jobs from a pull request that is on hold (hold_cases.py).
#
#   ./apps/dark-factory/tests/test-stuck.sh [NAME OF A TEST, as in main_ci_cases.Asking...]

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/../../../dev/lib/system-bash.sh"
PACKAGE="$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)"
version="$(sed -n 's/^ *toolchain: "\(.*\)"$/\1/p' "$PACKAGE/workspace.blood")"
BLOOD="${DARK_FACTORY_BLOOD:-$HOME/.blood/toolchains/v$version/blood}"
if [[ ! -x "$BLOOD" ]]; then
  echo "test-stuck: SKIPPED, because there is no Blood at $BLOOD."
  exit 0
fi
if ! command -v jq >/dev/null; then
  echo "test-stuck: the stand-in for gh needs jq. Install it." >&2
  exit 1
fi
SANDBOX="$(mktemp -d)"
trap 'rm -rf "${SANDBOX:?}"' EXIT
export HOME="$SANDBOX/home" XDG_CACHE_HOME="$SANDBOX/cache" TMPDIR="$SANDBOX/tmp" DARK_FACTORY_BLOOD="$BLOOD"
mkdir -p "$HOME" "$TMPDIR"
"$PACKAGE/build.sh" "$SANDBOX/release"
tar -xzf "$SANDBOX/release/dark-factory-linux-x86_64.tar.gz" -C "$SANDBOX" dark-factory
if [[ $# -eq 0 ]]; then set -- stuck_cases main_ci_cases report_cases lost_cases hold_cases; fi
DARK_FACTORY_BUILT="$SANDBOX/dark-factory" PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SCRIPT_DIR" python3 -m unittest "$@"
echo "test-stuck: all passed."
