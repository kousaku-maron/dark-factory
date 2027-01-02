#!/usr/bin/env bash
set -euo pipefail

# Installs the Blood that apps/dark-factory/workspace.blood names into ~/.blood/toolchains/, where build.sh looks for it,
# on a machine of GitHub Actions. The checksums are pinned, because what this compiler builds is what people install.
# After a change of the version, take the new ones from SHA256SUMS.txt of that release of Blood.

VERSION=0.0.30
case "$(uname -s)" in
  Linux) SYSTEM=linux-x86_64 SHA256=634709a5df3dcea0b6922ad6d48c426cfe92987f1457c4a13e678ab4915cf1ab ;;
  Darwin) SYSTEM=macos-arm64 SHA256=302e8fa1c7cdf15822870f8c4577eb7fd1f4796f06beedba6f545f2ac55007ed ;;
esac

ROOT="$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)"
wanted="$(sed -n 's/^ *toolchain: "\(.*\)"$/\1/p' "$ROOT/apps/dark-factory/workspace.blood")"
if [[ "$wanted" != "$VERSION" ]]; then
  echo "::error::apps/dark-factory/workspace.blood names Blood $wanted, and .github/scripts/install-blood.sh installs $VERSION. Change VERSION and SHA256 there."
  exit 1
fi
archive="$RUNNER_TEMP/blood.tar.gz"
curl --fail --no-progress-meter --show-error --location --retry 3 \
  "https://github.com/anomalyco/blood/releases/download/v$VERSION/blood-$VERSION-$SYSTEM.tar.gz" \
  --output "$archive"
printf '%s  %s\n' "$SHA256" "$archive" | shasum -a 256 --check
folder="$HOME/.blood/toolchains/v$VERSION"
mkdir -p "$folder"
tar -xzf "$archive" -C "$folder"
echo "$folder" >> "$GITHUB_PATH"
"$folder/blood" --version
