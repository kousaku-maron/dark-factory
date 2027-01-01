#!/usr/bin/env bash
set -euo pipefail

# Prints the folder of the Blood that this repository uses, ~/.blood/toolchains/v<version>. It holds the compiler, `blood`,
# and the official skill of that version, share/skill/SKILL.md, which .agents/skills/blood/SKILL.md tells agents to read.
# dev/check-repo.sh runs this, so a change of the version cannot leave that skill pointing at nothing.
#
#   ./dev/blood-toolchain.sh [<repo-root>]
#
# Exit 1: the packages name no version or different ones, or the installed one has no official skill there.
# Exit 2: the version is not installed.

CDPATH='' cd -- "${1:-"$(dirname -- "$0")/.."}"

# One line "<file>: <version>" for each package or workspace that names a version.
pins="$(find apps orca -name node_modules -prune -o \( -name workspace.blood -o -name package.blood \) \
  -exec awk -F'"' '/^ *toolchain: "/ { print FILENAME ": " $2 }' {} +)"
version="$(sed 's/.*: //' <<<"$pins" | LC_ALL=C sort -u)"
if [[ -z "$version" || "$version" == *$'\n'* ]]; then
  printf '%s\n' "Every 'toolchain:' of this repository has to name one version of Blood. Found:" "${pins:-none}" >&2
  exit 1
fi

folder="$HOME/.blood/toolchains/v$version"
if [[ ! -x "$folder/blood" ]]; then
  {
    echo "Blood $version is not installed at $folder."
    echo "With another version installed: blood toolchain install $version"
    echo "Without any: install Blood as https://github.com/anomalyco/blood says, then run that command."
  } >&2
  exit 2
fi
if [[ ! -f "$folder/share/skill/SKILL.md" ]]; then
  echo "Blood $version has no official skill at $folder/share/skill/SKILL.md. Find where it is now, and change the path in dev/blood-toolchain.sh and .agents/skills/blood/SKILL.md" >&2
  exit 1
fi
echo "$folder"
