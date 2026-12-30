#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C # the same order of the files in the hash on every machine

# Builds the decision of moody-blues that is written in Blood (src/) for this machine, when nothing built from the same
# source is there yet, and prints the path of the command:
# ${MOODY_BLUES_BUILT:-~/.local/share/moody-blues}/<hash of the source and the machine type>/decide
#
#   build.sh           builds
#   build.sh --blood   only prints which Blood it takes, there or not
#
# MOODY_BLUES_BLOOD names another Blood than ~/.blood/toolchains/v<version>/blood.
# Exit 2: Blood is missing or of another version. Exit 3: the build failed. Nothing is left half built.

HERE="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
if [[ $# -gt 1 || ( $# -eq 1 && "$1" != --blood ) ]]; then echo "usage: build.sh [--blood]" >&2; exit 1; fi
want="$(sed -n 's/^ *toolchain: "\(.*\)"$/\1/p' "$HERE/package.blood")"
blood="${MOODY_BLUES_BLOOD:-$HOME/.blood/toolchains/v$want/blood}"
if [[ $# -eq 1 ]]; then echo "$blood"; exit 0; fi

sha() { if command -v sha256sum >/dev/null; then sha256sum; else shasum -a 256; fi | cut -d' ' -f1; }
target_of() (
  cd "$1"
  key="$({ uname -sm; for f in package.blood src/*.blood; do echo "$f"; cat "$f"; done; } | sha | cut -c1-16)"
  echo "${MOODY_BLUES_BUILT:-$HOME/.local/share/moody-blues}/$key/decide"
)
target="$(target_of "$HERE")"
if [[ -x "$target" ]]; then echo "$target"; exit 0; fi

have="$("$blood" --version 2>/dev/null | cut -d' ' -f2 || true)"
if [[ "$have" != "$want" ]]; then
  echo "build.sh needs Blood $want at $blood and found ${have:-none}. Nothing was built." >&2
  exit 2
fi

# A copy, so that the hash names exactly what was built.
work="$(mktemp -d)"
new=""
trap 'rm -rf "${work:?}"; if [[ -n "$new" ]]; then rm -f "$new"; fi' EXIT
mkdir "$work/package"
cp -R "$HERE/package.blood" "$HERE/src" "$work/package/"
target="$(target_of "$work/package")"
if ! (cd "$work/package" && "$blood" build -o "$work/built" >&2) || [[ ! -f "$work/built" ]]; then
  echo "The build of the decision failed." >&2
  exit 3
fi
mkdir -p "$(dirname -- "$target")"
new="$target.new.$$"
cp "$work/built" "$new"
chmod 755 "$new"
mv "$new" "$target"
echo "$target"
