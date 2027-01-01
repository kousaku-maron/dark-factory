#!/usr/bin/env bash
set -euo pipefail

# Builds dark-factory and runs it against stand-ins for gh, orca, and two stations: it finds what no station goes on with,
# asks the owner, and does what they answer.
#
#   ./apps/dark-factory/tests/test-stuck.sh [NAME OF A TEST...]

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/../../../dev/lib/system-bash.sh"
PACKAGE="$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)"
version="$(sed -n 's/^ *toolchain: "\(.*\)"$/\1/p' "$PACKAGE/package.blood")"
BLOOD="${DARK_FACTORY_BLOOD:-$HOME/.blood/toolchains/v$version/blood}"
if [[ ! -x "$BLOOD" ]]; then
  echo "test-stuck: SKIPPED, because there is no Blood at $BLOOD."
  exit 0
fi
SANDBOX="$(mktemp -d)"
trap 'rm -rf "${SANDBOX:?}"' EXIT
export HOME="$SANDBOX/home" XDG_CACHE_HOME="$SANDBOX/cache" TMPDIR="$SANDBOX/tmp" DARK_FACTORY_BLOOD="$BLOOD"
mkdir -p "$HOME" "$TMPDIR"
"$PACKAGE/build.sh" "$SANDBOX/release"
tar -xzf "$SANDBOX/release/dark-factory-linux-x86_64.tar.gz" -C "$SANDBOX" dark-factory
DARK_FACTORY_BUILT="$SANDBOX/dark-factory" PYTHONDONTWRITEBYTECODE=1 python3 "$SCRIPT_DIR/stuck_cases.py" "$@"
echo "test-stuck: all passed."
