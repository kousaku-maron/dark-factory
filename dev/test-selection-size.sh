#!/usr/bin/env bash
set -euo pipefail

# Tests that dev/select-tests.sh picks, in this repository as it is, only the
# tests that a few common changes need. dev/test-select-tests.sh tests the rules
# in a made-up repository, and there nobody sees that one new line here, such as
# an import of a module by a computed name, makes every change run every test.
# Any file can hold that line, so this runs in every pull request.
#
#   ./dev/test-selection-size.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/lib/system-bash.sh"
ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)"
SANDBOX="$(mktemp -d)"
trap 'rm -rf "$SANDBOX"' EXIT
export HOME="$SANDBOX/home"
mkdir -p "$HOME"
FAILURES=0

# picks <changed path> [<entry point>...]: checks what a change to the path runs
# beyond the two that every change runs.
picks() {
  local path="$1" want why got
  shift
  want="$(printf '%s\n' "$@")"
  # A folder that is gone would pick every test under orca/, or none.
  if [[ ! -f "$ROOT/$path" ]]; then
    echo "FAIL - $path is not here any more. Name another file of its kind in dev/test-selection-size.sh."
    FAILURES=$((FAILURES + 1))
    return
  fi
  why="$(echo "$path" | "$ROOT/dev/select-tests.sh" --changed --why)"
  got="$(cut -f1 <<<"$why" | grep -vxE 'dev/(check-repo|test-selection-size)\.sh' || true)"
  if [[ "$got" == "$want" ]]; then
    echo "ok   - $path"
    return
  fi
  FAILURES=$((FAILURES + 1))
  echo "FAIL - a change to $path runs other tests than this file lists (< listed, > picked):"
  diff <(echo "$want") <(echo "$got") | grep '^[<>] .' || true
  echo "  Why each is picked:"
  sed 's/^/    /' <<<"$why"
}

A=orca/automations
# What loads the settings of every bot, and so the code of each, and what runs
# the precheck of each.
SETTINGS="$A/tests/test-bot-config-forms.sh $A/tests/test-precheck-crashes.sh orca/lib/tests/test-orca-lib.sh orca/plugins/bot-config/tests/test-bot-config-plugin.sh"
# shellcheck disable=SC2086 # entry points hold no spaces
{
  picks $A/harvest/scripts/harvest.py $A/harvest/tests/test-harvest.sh $SETTINGS
  picks $A/hierophant-green/scripts/hierophant.py $A/hierophant-green/tests/test-hierophant-green.sh $SETTINGS
  picks $A/crazy-diamond/scripts/round_counts.py $A/crazy-diamond/tests/test-crazy-diamond.sh ${SETTINGS/ orca\/lib/ $A/tests/test-stack-order-of-both-bots.sh orca/lib}
  picks $A/moody-blues/scripts/reviews.py $A/moody-blues/tests/test-blood.sh $A/moody-blues/tests/test-moody-blues.sh ${SETTINGS/ orca\/lib/ $A/tests/test-stack-order-of-both-bots.sh orca/lib}
}
picks $A/harvest/skills/harvest/SKILL.md $A/harvest/tests/test-harvest.sh $A/tests/test-owner-contact.sh orca/lib/tests/test-orca-lib.sh
picks $A/harvest/README.md $A/tests/test-owner-contact.sh
picks $A/crazy-diamond/README.md $A/tests/test-bot-config-forms.sh $A/tests/test-owner-contact.sh
picks $A/harvest/assets/flow.svg
picks README.md
picks apps/bot-network/README.md
# Every test of dark-factory, read from its folder: a list of names here goes
# stale without a conflict when another pull request adds a test there, and then
# this test fails in every pull request.
FACTORY="$(cd "$ROOT" && LC_ALL=C && echo apps/dark-factory/tests/test-*.sh)"
# shellcheck disable=SC2086 # entry points hold no spaces
{
  picks apps/dark-factory/src/commands/main.blood $FACTORY
  picks apps/dark-factory/VERSION $FACTORY dev/test-release-dark-factory.sh
}
picks apps/dark-factory/README.md dev/test-release-dark-factory.sh
picks dev/flow-picture.mjs
picks dev/flow-picture/harvest.mjs
picks .github/scripts/auto-merge-gate.sh dev/test-auto-merge.sh
picks dev/lib/check-state-writers.py dev/test-check-repo.sh $A/tests/test-new-automation.sh
picks dev/test-main-alert.sh dev/test-main-alert.sh
picks dev/station-template/scripts/jobs.py apps/dark-factory/tests/test-station.sh apps/dark-factory/tests/test-visit.sh

# A new file that no test names runs every test. A copy of the repository holds
# it, because a file that is not there counts as deleted.
. "$ROOT/dev/lib/repo-files.sh"
mkdir "$SANDBOX/repo"
(cd "$ROOT" && repo_files | tar -cf - -T -) | (cd "$SANDBOX/repo" && tar -xf -)
ROOT="$SANDBOX/repo"
all="$("$ROOT/dev/run-all.sh" --list | grep -vxE 'dev/(check-repo|test-selection-size)\.sh')"
for path in dev/new-tool.sh .github/new.yml newfolder/a; do
  mkdir -p "$(dirname "$ROOT/$path")"
  echo x >"$ROOT/$path"
  # shellcheck disable=SC2086 # entry points hold no spaces
  picks "$path" $all
done

if [[ "$FAILURES" -gt 0 ]]; then
  echo "test-selection-size: $FAILURES failure(s). When a new test does read the changed file, list it here. When it does not, tell dev/select-tests.sh with a comment \"test-reads:\", as the top of dev/lib/test-users.awk says." >&2
  exit 1
fi
echo "test-selection-size: all passed."
