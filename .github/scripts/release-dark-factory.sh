#!/usr/bin/env bash
set -euo pipefail

# Decides about the version in apps/dark-factory/VERSION, and releases it. For .github/workflows/release-dark-factory.yml,
# and dev/test-release-dark-factory.sh tests it.
#
#   release-dark-factory.sh check            fails when this commit lowers the version, compared with its first parent
#   release-dark-factory.sh publish FOLDER   releases the files in FOLDER as v<version>, from this commit
#
# publish fails, and releases nothing, when the version is not higher than every released one. It needs the whole history
# with its tags, GH_REPO, and a login for gh, such as GH_TOKEN. When gh fails, the error names the section of the README that
# says how the owner releases the same files by hand.

cd "$(dirname -- "$0")/../.."
FILE=apps/dark-factory/VERSION

stop() { echo "::error file=$FILE::$*"; exit 1; }
is_version() { [[ "$1" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]; }
highest() { sort -t. -k1,1n -k2,2n -k3,3n | tail -n 1; }
# The pull requests that changed what the archive is made of since the tag $1, or all when it is empty. The body of the
# merge commit of a pull request is its title.
notes() {
  echo "## Changes"
  echo
  git log --first-parent --format='%x1e%s%x1f%b' "${1:+$1..}HEAD" -- apps/dark-factory orca/automations orca/lib | awk '
    BEGIN { RS = "\036"; FS = "\037" }
    NR > 1 {
      split($2, body, "\n")
      sub(/\n+$/, "", $1)
      if ($1 ~ /^Merge pull request #[0-9]+ /) { split($1, word, " "); print "- " body[1] " (" word[4] ")" } else print "- " $1
    }'
  echo
  echo "How to install it and change to it: https://github.com/$GH_REPO/blob/v$version/apps/dark-factory/README.md"
}

version="$(cat "$FILE")"
is_version "$version" || stop "\"$version\" is not a version. Write it as 0.0.2."

case "$*" in
  check)
    before="$(git show "HEAD^1:$FILE" 2>/dev/null || true)"
    if [[ -n "$before" && "$before" != "$version" && "$(printf '%s\n' "$before" "$version" | highest)" != "$version" ]]; then
      stop "This lowers the version from $before to $version. To go back, a user runs: dark-factory update $version"
    fi
    echo "dark-factory ${before:-without a version} -> $version"
    ;;
  "publish ${2:-}")
    newest="$(git tag --list 'v*' | sed 's/^v//' | while IFS= read -r tag; do if is_version "$tag"; then echo "$tag"; fi; done | highest)"
    if [[ "$newest" == "$version" || "$(printf '%s\n' "$newest" "$version" | highest)" != "$version" ]]; then
      stop "dark-factory $newest is released already, so $version is not. Nothing was changed. Raise the version above $newest."
    fi
    notes "${newest:+v$newest}" >"${RUNNER_TEMP:?}/notes.md"
    gh release create "v$version" "$2"/* --target "$(git rev-parse HEAD)" --latest --title "dark-factory $version" --notes-file "$RUNNER_TEMP/notes.md" ||
      stop "gh could not release dark-factory $version. Its message is above. With 403, 404, or \"workflow scope may be required\", the likely cause is that .github/workflows/ on main changed after this commit, and then the same run fails again. Do not raise the version. Follow \"Release a version when the workflow fails with 403 or 404\" in apps/dark-factory/README.md."
    ;;
  *)
    echo "usage: release-dark-factory.sh check | publish FOLDER" >&2
    exit 2
    ;;
esac
