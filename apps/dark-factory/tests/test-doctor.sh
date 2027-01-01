#!/usr/bin/env bash
set -euo pipefail

# Builds dark-factory and runs `dark-factory doctor` against stand-ins for gh, orca, python3, and the home of a bot: what it finds
# when one thing after the other is wrong (doctor_cases.py).
#
#   ./apps/dark-factory/tests/test-doctor.sh [NAME OF A TEST, as in doctor_cases.Doctor...]

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/../../../dev/lib/system-bash.sh"
PACKAGE="$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)"
version="$(sed -n 's/^ *toolchain: "\(.*\)"$/\1/p' "$PACKAGE/workspace.blood")"
BLOOD="${DARK_FACTORY_BLOOD:-$HOME/.blood/toolchains/v$version/blood}"
if [[ ! -x "$BLOOD" ]]; then
  echo "test-doctor: SKIPPED, because there is no Blood at $BLOOD."
  exit 0
fi
SANDBOX="$(mktemp -d)"
trap 'rm -rf "${SANDBOX:?}"' EXIT
export HOME="$SANDBOX/home" XDG_CACHE_HOME="$SANDBOX/cache" TMPDIR="$SANDBOX/tmp" DARK_FACTORY_BLOOD="$BLOOD"
mkdir -p "$HOME" "$TMPDIR"
"$PACKAGE/build.sh" "$SANDBOX/release"
tar -xzf "$SANDBOX/release/"dark-factory-*.tar.gz -C "$SANDBOX" dark-factory
if [[ $# -eq 0 ]]; then set -- doctor_cases; fi
DARK_FACTORY_BUILT="$SANDBOX/dark-factory" PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SCRIPT_DIR" python3 -m unittest "$@"
echo "test-doctor: all passed."
