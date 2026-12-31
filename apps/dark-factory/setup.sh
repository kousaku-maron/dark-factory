#!/usr/bin/env bash
set -euo pipefail

# Builds dark-factory for this machine and installs it.
#
#   setup.sh                builds, then runs `dark-factory setup`
#   setup.sh --build FILE   only builds, to FILE
#
# DARK_FACTORY_BLOOD names another Blood than ~/.blood/toolchains/v<version>/blood.
# Exit 1: wrong usage, or `dark-factory setup` failed. Exit 2: Blood is missing or of another version. Exit 3: the build failed.

HERE="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
if [[ $# -ne 0 && ( $# -ne 2 || "$1" != --build || -z "$2" ) ]]; then
  echo "usage: setup.sh [--build FILE]" >&2
  exit 1
fi

want="$(sed -n 's/^ *toolchain: "\(.*\)"$/\1/p' "$HERE/package.blood")"
blood="${DARK_FACTORY_BLOOD:-$HOME/.blood/toolchains/v$want/blood}"
have="$("$blood" --version 2>/dev/null | cut -d' ' -f2 || true)"
if [[ "$have" != "$want" ]]; then
  {
    echo "dark-factory needs Blood $want at $blood and found ${have:-none}. Nothing was built."
    echo "Install Blood as https://github.com/anomalyco/blood says. When you have another version: blood toolchain install $want"
  } >&2
  exit 2
fi

work="$(mktemp -d)"
trap 'rm -rf "${work:?}"' EXIT
mkdir "$work/package"
cp -R "$HERE/package.blood" "$HERE/package.lock" "$HERE/src" "$work/package/"
if ! (cd "$work/package" && "$blood" build -o "$work/dark-factory" >&2) || [[ ! -f "$work/dark-factory" ]]; then
  echo "The build of dark-factory failed." >&2
  exit 3
fi
if [[ $# -eq 2 ]]; then
  cp "$work/dark-factory" "$2"
else
  "$work/dark-factory" setup
fi
