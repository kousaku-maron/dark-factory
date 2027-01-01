#!/usr/bin/env bash
set -euo pipefail

# Puts gitleaks 8.30.1 in <dir>, for the gitleaks job in
# .github/workflows/security.yml and dev/test-scan-secrets.sh, so the test runs
# the release CI runs. The version and checksums are pinned so a replaced
# release fails instead of running. A <dir> that has it already stays as it is.
#
#   .github/scripts/install-gitleaks.sh <dir>

[[ $# -eq 1 ]] || { echo "usage: $0 <dir>" >&2; exit 2; }
VERSION=8.30.1
[[ "$("$1/gitleaks" version 2>/dev/null || true)" != "$VERSION" ]] || exit 0
case "$(uname -s)-$(uname -m)" in
  Linux-x86_64) platform=linux_x64 sha256=551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb ;;
  Linux-aarch64) platform=linux_arm64 sha256=e4a487ee7ccd7d3a7f7ec08657610aa3606637dab924210b3aee62570fb4b080 ;;
  Darwin-x86_64) platform=darwin_x64 sha256=dfe101a4db2255fc85120ac7f3d25e4342c3c20cf749f2c20a18081af1952709 ;;
  Darwin-arm64) platform=darwin_arm64 sha256=b40ab0ae55c505963e365f271a8d3846efbc170aa17f2607f13df610a9aeb6a5 ;;
  *) echo "No pinned gitleaks for $(uname -s)-$(uname -m)." >&2; exit 1 ;;
esac
mkdir -p "$1"
# Runs that start together never share a file, and none finds a half written one.
work="$(mktemp -d "$1/new.XXXXXX")"
trap 'rm -rf "${work:?}"' EXIT
archive="$work/gitleaks.tar.gz"
curl --fail --no-progress-meter --show-error --location --retry 3 \
  "https://github.com/gitleaks/gitleaks/releases/download/v$VERSION/gitleaks_${VERSION}_$platform.tar.gz" \
  --output "$archive"
# macOS has no sha256sum before 15, and Alpine has no shasum. The one in macOS
# reads stdin only when "-" names it.
if command -v sha256sum >/dev/null 2>&1; then sum=(sha256sum); else sum=(shasum -a 256); fi
printf '%s  %s\n' "$sha256" "$archive" | "${sum[@]}" -c -
tar -xzf "$archive" -C "$work" gitleaks
mv -f "$work/gitleaks" "$1/gitleaks"
