#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C # the same order of the files in the hash on every machine

# Builds udon for this machine, when no command built from the same source is there yet, and prints the path of the
# command: ${UDON_HOME:-~/.local/share/udon}/<hash of the source>/udon
#
#   install.sh           builds
#   install.sh --path    only prints the path, built or not
#
# UDON_BLOOD names another Blood than ~/.blood/toolchains/v<version>/blood.
# Exit 2: Blood is missing or of another version. Exit 3: the build failed. Nothing is left half built.

HERE="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"

sha() { if command -v sha256sum >/dev/null; then sha256sum; else shasum -a 256; fi | cut -d' ' -f1; }
target_of() (
  cd "$1"
  key="$({ uname -sm; for f in package.blood src/*.blood; do echo "$f"; cat "$f"; done; } | sha | cut -c1-16)"
  echo "${UDON_HOME:-$HOME/.local/share/udon}/$key/udon"
)

if [[ $# -gt 1 || ( $# -eq 1 && "$1" != --path ) ]]; then echo "usage: install.sh [--path]" >&2; exit 1; fi
target="$(target_of "$HERE")"
if [[ $# -eq 1 || -x "$target" ]]; then echo "$target"; exit 0; fi

want="$(sed -n 's/^ *toolchain: "\(.*\)"$/\1/p' "$HERE/package.blood")"
blood="${UDON_BLOOD:-$HOME/.blood/toolchains/v$want/blood}"
have="$("$blood" --version 2>/dev/null | cut -d' ' -f2 || true)"
if [[ "$have" != "$want" ]]; then
  echo "udon needs Blood $want at $blood and found ${have:-none}. Nothing was built." >&2
  exit 2
fi

# A copy, so that the build writes nothing beside the source, and the hash names exactly what was built.
work="$(mktemp -d)"
new=""
trap 'rm -rf "${work:?}"; if [[ -n "$new" ]]; then rm -f "$new"; fi' EXIT
mkdir "$work/udon"
cp -R "$HERE/package.blood" "$HERE/src" "$work/udon/"
target="$(target_of "$work/udon")"
if ! (cd "$work/udon" && "$blood" build -o "$work/built" >&2) || [[ ! -f "$work/built" ]]; then
  echo "udon was not built" >&2
  exit 3
fi
mkdir -p "$(dirname -- "$target")"
new="$target.new.$$"
cp "$work/built" "$new"
chmod 755 "$new"
mv "$new" "$target"
echo "$target"
