#!/usr/bin/env bash
set -euo pipefail

# For the people who develop dark-factory: builds this clone and installs it, as install.sh does with a release.
#
#   setup.sh
#
# The version names the commit, as in 0.0.1-dev+1a2b3c4, and after it the time when something is not committed, so that
# `serve --supervise` changes to it. build.sh and install.sh say what the exit codes mean.

HERE="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
if [[ $# -ne 0 ]]; then
  echo "usage: setup.sh" >&2
  exit 1
fi
version="$(cat "$HERE/VERSION")-dev+$(git -C "$HERE" rev-parse --short HEAD)"
if [[ -n "$(git -C "$HERE" status --porcelain -- "$HERE" "$HERE/../../orca/automations" "$HERE/../../orca/lib")" ]]; then version="$version.$(date +%Y%m%d%H%M%S)"; fi
releases="$(mktemp -d)"
trap 'rm -rf "${releases:?}"' EXIT
"$HERE/build.sh" "$releases/latest/download" "$version"
DARK_FACTORY_RELEASES="file://$releases" sh "$HERE/install.sh"
