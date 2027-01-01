#!/usr/bin/env bash
set -euo pipefail

# Builds dark-factory and runs its server against a stand-in for GitHub: what it writes to outside/github.json of a box,
# and what it does when GitHub does not give all of it (github_read_cases.py).
#
#   ./apps/dark-factory/tests/test-github-read.sh [NAME OF A TEST, as in github_read_cases.Reading...]

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/../../../dev/lib/system-bash.sh"
PACKAGE="$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)"
version="$(sed -n 's/^ *toolchain: "\(.*\)"$/\1/p' "$PACKAGE/workspace.blood")"
BLOOD="${DARK_FACTORY_BLOOD:-$HOME/.blood/toolchains/v$version/blood}"
if [[ ! -x "$BLOOD" ]]; then
  echo "test-github-read: SKIPPED, because there is no Blood at $BLOOD."
  exit 0
fi
if ! command -v jq >/dev/null; then
  echo "test-github-read: the stand-in for gh needs jq. Install it." >&2
  exit 1
fi
SANDBOX="$(mktemp -d)"
trap 'rm -rf "${SANDBOX:?}"' EXIT
export HOME="$SANDBOX/home" XDG_CACHE_HOME="$SANDBOX/cache" TMPDIR="$SANDBOX/tmp" DARK_FACTORY_BLOOD="$BLOOD"
mkdir -p "$HOME" "$TMPDIR"
"$PACKAGE/build.sh" "$SANDBOX/release"
tar -xzf "$SANDBOX/release/dark-factory-linux-x86_64.tar.gz" -C "$SANDBOX" dark-factory
if [[ $# -eq 0 ]]; then set -- github_read_cases; fi
DARK_FACTORY_BUILT="$SANDBOX/dark-factory" PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SCRIPT_DIR" python3 -m unittest "$@"
echo "test-github-read: all passed."
