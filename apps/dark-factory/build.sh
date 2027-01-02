#!/usr/bin/env bash
set -euo pipefail

# Builds what one version of dark-factory consists of on a system like this one: the archive, its checksum, and install.sh.
#
#   build.sh FOLDER [VERSION]   writes them to FOLDER
#
# Without VERSION it is the one in the file VERSION, the only place that says which version this is.
#
# DARK_FACTORY_BLOOD names another Blood than ~/.blood/toolchains/v<version>/blood.
# Exit 1: wrong usage, or a system that install.sh does not know. Exit 2: Blood is missing or of another version.
# Exit 3: the build failed, or the stations could not be copied.

case "$(uname -s) $(uname -m)" in
  "Linux x86_64") ARCHIVE=dark-factory-linux-x86_64.tar.gz sum=(sha256sum) ;;
  "Darwin arm64") ARCHIVE=dark-factory-macos-arm64.tar.gz sum=(shasum -a 256) ;;
  *)
    echo "dark-factory runs on Linux with x86-64 and on macOS with Apple silicon only." >&2
    exit 1
    ;;
esac

HERE="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
if [[ $# -lt 1 || $# -gt 2 || -z "$1" ]]; then
  echo "usage: build.sh FOLDER [VERSION]" >&2
  exit 1
fi
version="${2:-$(cat "$HERE/VERSION")}"

want="$(sed -n 's/^ *toolchain: "\(.*\)"$/\1/p' "$HERE/workspace.blood")"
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
mkdir "$work/package" "$work/version"
cp -R "$HERE/workspace.blood" "$HERE/package.lock" "$HERE/src" "$work/package/"
# The program has to run on older machines than this one. Without BLOOD_CPU Blood builds for a newer CPU, and without
# BLOOD_NO_RELR for glibc 2.36 or newer. Blood documents only the first. release-dark-factory.yml tries the result on glibc 2.35.
if ! (cd "$work/package" && BLOOD_CPU=generic BLOOD_NO_RELR=1 "$blood" build dark_factory.main -o "$work/version/dark-factory" >&2) || [[ ! -f "$work/version/dark-factory" ]]; then
  echo "The build of dark-factory failed." >&2
  exit 3
fi
cp "$HERE/install.sh" "$work/version/"
echo "$version" >"$work/version/VERSION"
"$HERE/copy-stations.sh" "$work/version" || exit 3

mkdir -p "$1"
# Without COPYFILE_DISABLE the tar of macOS adds a ._ file for each file with extended attributes.
COPYFILE_DISABLE=1 tar -czf "$1/$ARCHIVE" -C "$work/version" dark-factory install.sh VERSION stations lib
(cd "$1" && "${sum[@]}" "$ARCHIVE" >"$ARCHIVE.sha256")
cp "$HERE/install.sh" "$1/"
