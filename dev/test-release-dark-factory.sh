#!/usr/bin/env bash
set -euo pipefail

# Tests .github/scripts/release-dark-factory.sh in a repository of its own with a stand-in for gh, and that
# .github/workflows/release-dark-factory.yml releases only from a change of the version on main.
#
#   ./dev/test-release-dark-factory.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/lib/system-bash.sh"
ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)"
WORKFLOW="$ROOT/.github/workflows/release-dark-factory.yml"
SANDBOX="$(mktemp -d)"
trap 'rm -rf "${SANDBOX:?}"' EXIT
export HOME="$SANDBOX/home" SANDBOX RUNNER_TEMP="$SANDBOX/temp" GH_REPO=o/r
export GIT_AUTHOR_NAME=a GIT_AUTHOR_EMAIL=a@example.com GIT_COMMITTER_NAME=a GIT_COMMITTER_EMAIL=a@example.com
mkdir -p "$HOME" "$RUNNER_TEMP" "$SANDBOX/bin" "$SANDBOX/files" "$SANDBOX/repo/.github/scripts" "$SANDBOX/repo/apps/dark-factory" \
  "$SANDBOX/repo/orca/automations" "$SANDBOX/repo/orca/lib"
touch "$SANDBOX/files/archive" "$SANDBOX/files/install.sh"
cat >"$SANDBOX/bin/gh" <<'GH'
#!/bin/sh
echo "$*" >>"$SANDBOX/calls"
[ -z "${GH_FAILS:-}" ] || { echo "$GH_FAILS" >&2; exit 1; }
GH
chmod +x "$SANDBOX/bin/gh"
export PATH="$SANDBOX/bin:$PATH"

fail() { echo "FAIL: $*" >&2; exit 1; }
equal() { [[ "$2" == "$3" ]] || fail "$1: expected '$3', got '$2'"; }
says() { grep -qF -- "$1" "$SANDBOX/said" || fail "expected '$1' in: $(cat "$SANDBOX/said")"; }

cd "$SANDBOX/repo"
cp "$ROOT/.github/scripts/release-dark-factory.sh" .github/scripts/
git init -q -b main
git add .
git commit -q -m "Start"
merge() { # merge NUMBER TITLE FILE TEXT: a pull request that writes TEXT into FILE
  git checkout -q -b "pr-$1"
  echo "$4" >"$3"
  git add .
  git commit -q -m "A commit of $1"
  git checkout -q main
  git merge -q --no-ff -m "Merge pull request #$1 from o/pr-$1" -m "$2" "pr-$1"
}
run() { # run EXIT ARGUMENT...
  local want="$1" got=0
  shift
  : >"$SANDBOX/calls"
  .github/scripts/release-dark-factory.sh "$@" >"$SANDBOX/said" 2>&1 || got=$?
  [[ "$got" -eq "$want" ]] || fail "$*: expected exit $want, got $got: $(cat "$SANDBOX/said")"
}
VERSION=apps/dark-factory/VERSION

merge 1 "最初の版" "$VERSION" 0.0.1
run 0 check
run 0 publish "$SANDBOX/files"
equal "the call of gh" "$(cat "$SANDBOX/calls")" "release create v0.0.1 $SANDBOX/files/archive $SANDBOX/files/install.sh --target $(git rev-parse HEAD) --latest --title dark-factory 0.0.1 --notes-file $RUNNER_TEMP/notes.md"
grep -qxF -- "- 最初の版 (#1)" "$RUNNER_TEMP/notes.md" || fail "the notes of the first release: $(cat "$RUNNER_TEMP/notes.md")"
git tag v0.0.1

merge 2 "Fix the server" apps/dark-factory/main.blood x
merge 3 "Change something else" other.txt x
merge 11 "Change a station" orca/automations/station.py x
merge 12 "Change what they share" orca/lib/part.py x
run 0 check
run 1 publish "$SANDBOX/files"
says "dark-factory 0.0.1 is released already, so 0.0.1 is not."
equal "what a released version calls" "$(cat "$SANDBOX/calls")" ""

echo y >apps/dark-factory/main.blood
git commit -q -a -m "Change it without a merge (#4)"
merge 5 "0.0.9 を出す" "$VERSION" 0.0.9
git tag v0.0.9
git tag v1
merge 6 "0.0.10 を出す" "$VERSION" 0.0.10
run 0 check
run 0 publish "$SANDBOX/files"
equal "the changes since 0.0.9" "$(grep '^- ' "$RUNNER_TEMP/notes.md")" "- 0.0.10 を出す (#6)"
section="Release a version when the workflow fails with 403 or 404"
GH_FAILS="HTTP 403: Resource not accessible by integration" run 1 publish "$SANDBOX/files"
says "HTTP 403: Resource not accessible by integration"
says "::error file=$VERSION::gh could not release dark-factory 0.0.10."
says "\"$section\" in apps/dark-factory/README.md"
grep -qxF "### $section" "$ROOT/apps/dark-factory/README.md" || fail "apps/dark-factory/README.md has no section \"$section\", which the error names"
git tag -d v0.0.9 >/dev/null
run 0 publish "$SANDBOX/files"
equal "the changes since 0.0.1" "$(grep '^- ' "$RUNNER_TEMP/notes.md")" "- 0.0.10 を出す (#6)
- 0.0.9 を出す (#5)
- Change it without a merge (#4)
- Change what they share (#12)
- Change a station (#11)
- Fix the server (#2)"
git tag v0.0.10

merge 7 "Lower it" "$VERSION" 0.0.9
run 1 check
says "This lowers the version from 0.0.10 to 0.0.9."
run 1 publish "$SANDBOX/files"
says "dark-factory 0.0.10 is released already, so 0.0.9 is not."
merge 8 "Write it wrong" "$VERSION" v0.0.11
run 1 check
says "is not a version"

equal "what starts the workflow on main" "$(awk '/^  push:/ { on = 1; next } /^  [a-z]/ { on = 0 } on' "$WORKFLOW")" "    branches: [main]
    paths:
      - $VERSION"
equal "the jobs that may write" "$(awk '/^  [a-z]+:$/ { job = $1 } /: write/ { print job, $1, $2 }' "$WORKFLOW")" "publish: contents: write"
grep -qxF "    if: github.event_name == 'push' && github.ref == 'refs/heads/main'" "$WORKFLOW" || fail "the job publish does not name its event and branch"
echo "test-release-dark-factory: all passed."
