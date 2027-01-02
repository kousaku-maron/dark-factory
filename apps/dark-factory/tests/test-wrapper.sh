#!/usr/bin/env bash
set -euo pipefail

# Builds dark-factory and runs `dark-factory wrapper check|init|sync` against isolated homes and a copy of
# apps/pstack-out-of-tree (wrapper_cases.py).
#
#   ./apps/dark-factory/tests/test-wrapper.sh [NAME OF A TEST, as in wrapper_cases.Wrapper...]

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/../../../dev/lib/system-bash.sh"
PACKAGE="$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)"
OVERLAY_SRC="$(CDPATH='' cd -- "$PACKAGE/../pstack-out-of-tree" && pwd)"
version="$(sed -n 's/^ *toolchain: "\(.*\)"$/\1/p' "$PACKAGE/workspace.blood")"
BLOOD="${DARK_FACTORY_BLOOD:-$HOME/.blood/toolchains/v$version/blood}"
if [[ ! -x "$BLOOD" ]]; then
  echo "test-wrapper: SKIPPED, because there is no Blood at $BLOOD."
  exit 0
fi
SANDBOX="$(mktemp -d)"
trap 'rm -rf "${SANDBOX:?}"' EXIT
export HOME="$SANDBOX/home" XDG_CACHE_HOME="$SANDBOX/cache" TMPDIR="$SANDBOX/tmp" DARK_FACTORY_BLOOD="$BLOOD"
mkdir -p "$HOME" "$TMPDIR"
"$PACKAGE/build.sh" "$SANDBOX/release"
tar -xzf "$SANDBOX/release/"dark-factory-*.tar.gz -C "$SANDBOX" dark-factory
if [[ $# -eq 0 ]]; then set -- wrapper_cases; fi
DARK_FACTORY_BUILT="$SANDBOX/dark-factory" PSTACK_OVERLAY_SRC="$OVERLAY_SRC" PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SCRIPT_DIR" python3 -m unittest "$@"
echo "test-wrapper: all passed."
