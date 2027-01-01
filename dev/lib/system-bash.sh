# shellcheck shell=bash
# Sourced by every test-*.sh right after it sets SCRIPT_DIR (dev/check-repo.sh
# enforces it).
#
# - Runs the test, and every `#!/usr/bin/env bash` script it starts, under
#   /bin/bash: Bash 3.2 on macOS, the bash users get, even where a newer bash
#   comes first on PATH (CI's macOS runners, Homebrew).
# - Waits for a turn on this machine before a test that costs much
#   (dev/lib/take-turn.sh). The test then starts again from its first line, so
#   nothing may come before this but SCRIPT_DIR.
if [[ -x /bin/bash && "$BASH" != /bin/bash ]]; then
  exec /bin/bash "$0" "$@"
fi

. "$(dirname -- "${BASH_SOURCE[0]}")/take-turn.sh"
# shellcheck disable=SC2154 # the test sets SCRIPT_DIR
take_turn "$(
  root="$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
  cost_of_part "${SCRIPT_DIR#"$root"/}/${0##*/}" "${TEST_PART:-}"
)" "" "$BASH" "$0" "$@"

if [[ -x /bin/bash ]]; then
  PATH="$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../bin" && pwd):$PATH"
  export PATH
fi
