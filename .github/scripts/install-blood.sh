#!/usr/bin/env bash
set -euo pipefail

# Installs the Blood that apps/dark-factory/workspace.blood names into ~/.blood/toolchains/, where build.sh looks for it,
# for .github/workflows/release-dark-factory.yml. The checksum is pinned, because what this compiler builds is what
# people install. After a change of the version, take the new one from SHA256SUMS.txt of that release of Blood.

VERSION=0.0.26
SHA256=48d8559540831112ae35d5699db990eec5176566eee8e3ac29505fd34e62c1e6

ROOT="$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)"
wanted="$(sed -n 's/^ *toolchain: "\(.*\)"$/\1/p' "$ROOT/apps/dark-factory/workspace.blood")"
if [[ "$wanted" != "$VERSION" ]]; then
  echo "::error::apps/dark-factory/workspace.blood names Blood $wanted, and .github/scripts/install-blood.sh installs $VERSION. Change VERSION and SHA256 there."
  exit 1
fi
archive="$RUNNER_TEMP/blood.tar.gz"
curl --fail --no-progress-meter --show-error --location --retry 3 \
  "https://github.com/anomalyco/blood/releases/download/v$VERSION/blood-$VERSION-linux-x86_64.tar.gz" \
  --output "$archive"
printf '%s  %s\n' "$SHA256" "$archive" | sha256sum --check
folder="$HOME/.blood/toolchains/v$VERSION"
mkdir -p "$folder"
tar -xzf "$archive" -C "$folder"
echo "$folder" >> "$GITHUB_PATH"
"$folder/blood" --version
