#!/usr/bin/env bash
set -euo pipefail

# Tests .github/scripts/main-hourly.sh against a fake gh that keeps main's head
# and the runs of check.yml: it starts one run when main's head has none that
# waits, runs, passed, or failed, and nothing otherwise, and a read or a start that
# fails fails it. Also checks when check.yml, main-hourly.yml, and main-macos.yml
# run, and that check.yml has no macOS job.
#
#   ./dev/test-main-hourly.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/lib/system-bash.sh"
if ! command -v jq >/dev/null; then
  echo "test-main-hourly: the stand-in for gh needs jq. Install it." >&2
  exit 1
fi
ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)"
HOURLY="$ROOT/.github/scripts/main-hourly.sh"
SANDBOX="$(mktemp -d)"
trap 'rm -rf "${SANDBOX:?}"' EXIT
export HOME="$SANDBOX/home"
mkdir -p "$HOME" "$SANDBOX/bin"
export PATH="$SANDBOX/bin:$PATH" REPO=o/r
FAILURES=0

# main's head is "abc123". FAKE/runs holds one "<event> <status> <conclusion>
# <sha>" line per run of check.yml on a branch called main, the newest first,
# and the script's filter reads them as GitHub's JSON. A start adds a run that
# waits, and a line to FAKE/calls. A call that has the text in FAKE/down fails,
# and so does any other call.
FAKE="$SANDBOX/fake"
export FAKE
cat > "$SANDBOX/bin/gh" <<'GH'
#!/usr/bin/env bash
set -euo pipefail
if [[ -f "$FAKE/down" && "$*" == *"$(cat "$FAKE/down")"* ]]; then
  echo '{"message":"HTTP 502"}'
  exit 1
fi
case "$*" in
  "api repos/o/r/commits/main --jq .sha") echo abc123 ;;
  "api repos/o/r/actions/workflows/check.yml/runs?branch=main&head_sha="*"&per_page=100 --jq "*)
    sha="${2#*&head_sha=}"
    jq -Rn --arg sha "${sha%%&*}" '{workflow_runs: [inputs / " "
      | {event: .[0], status: .[1], conclusion: (if .[2] == "-" then null else .[2] end), head_sha: .[3],
         html_url: "https://example.invalid/\(.[1])/\(.[2])"}
      | select(.head_sha == $sha)]}' < "$FAKE/runs" | jq -r "$4" ;;
  "api --method POST repos/o/r/actions/workflows/check.yml/dispatches -f ref=main --silent")
    echo start >> "$FAKE/calls"
    echo "workflow_dispatch queued - abc123" | cat - "$FAKE/runs" > "$FAKE/runs.new"
    mv "$FAKE/runs.new" "$FAKE/runs" ;;
  *) echo "fake gh: unexpected: $*" >&2; exit 2 ;;
esac
GH
chmod +x "$SANDBOX/bin/gh"

check() {
  if [[ "$2" == "$3" ]]; then
    echo "ok   - $1"
  else
    printf 'FAIL - %s\n  want: %s\n  got:  %s\n' "$1" "$2" "$3"
    FAILURES=$((FAILURES + 1))
  fi
}

# fresh [<run>...]: a GitHub with these runs, and one that passed on an older
# commit.
fresh() {
  rm -rf "${SANDBOX:?}/fake"
  mkdir -p "$FAKE"
  : > "$FAKE/calls"
  printf '%s\n' "$@" "workflow_dispatch completed success 0ld123" | grep . > "$FAKE/runs"
}
# hourly: runs the script, and prints its exit code and the number of runs started
# on this fake so far. Its output goes to OUT.
OUT="$SANDBOX/out"
hourly() {
  local rc=0
  "$HOURLY" > "$OUT" 2>&1 || rc=$?
  echo "exit $rc, started $(grep -c . "$FAKE/calls" || true)"
}
says() { if grep -q "$1" "$OUT"; then echo yes; else echo no; fi; }

fresh
check "a head of main with no run, after an older commit's run, starts one" "exit 0, started 1" "$(hourly)"
check "an hour later, the same head starts none" "exit 0, started 1" "$(hourly)"
for run in "queued -" "in_progress -" "completed success" "completed failure"; do
  fresh "workflow_dispatch $run abc123"
  check "a head with a run ($run) starts none" "exit 0, started 0" "$(hourly)"
  check "and the log links that run" yes "$(says "^::notice::.*https://example.invalid/${run/ //}$")"
done
fresh "workflow_dispatch completed cancelled abc123"
check "a head whose only run was canceled starts one" "exit 0, started 1" "$(hourly)"
fresh "workflow_dispatch completed cancelled abc123" "workflow_dispatch completed failure abc123"
check "a head with a canceled run and one that failed starts none" "exit 0, started 0" "$(hourly)"
fresh "pull_request completed success abc123"
check "a run of a fork's pull request from a branch called main does not count" "exit 0, started 1" "$(hourly)"

for read in commits/main "runs?branch=main"; do
  fresh
  echo "$read" > "$FAKE/down"
  check "a failed read of $read fails, and starts none" "exit 1, started 0" "$(hourly)"
done
fresh
echo dispatches > "$FAKE/down"
check "a start GitHub refuses fails" "exit 1, started 0" "$(hourly)"
check "and says so in an error annotation" yes "$(says '^::error::check.yml did not start')"
rm "$FAKE/down"
check "the next hour starts it" "exit 0, started 1" "$(hourly)"

# triggers <workflow>: its triggers, one word each, and crons <workflow>: when it
# runs on its own.
CHECK="$ROOT/.github/workflows/check.yml"
HOUR="$ROOT/.github/workflows/main-hourly.yml"
DAY="$ROOT/.github/workflows/main-macos.yml"
triggers() { awk '/^on:/ { on = 1; next } on && /^[a-z]/ { exit } on' "$1" | sed -n 's/^  \([a-z_]*\):.*$/\1/p' | tr '\n' ' '; }
crons() { sed -n 's/^    - cron: "\(.*\)"$/\1/p' "$1"; }
check "check.yml runs in pull requests and when it is started, and not for a push" "pull_request workflow_dispatch " "$(triggers "$CHECK")"
check "main-hourly.yml runs only on its schedule" "schedule " "$(triggers "$HOUR")"
check "which is once an hour, not at minute 0" yes "$([[ "$(crons "$HOUR")" =~ ^[1-9][0-9]?\ \*\ \*\ \*\ \*$ ]] && echo yes || echo no)"
check "main-macos.yml runs on its schedule and when it is started" "schedule workflow_dispatch " "$(triggers "$DAY")"
check "which is once a day" yes "$([[ "$(crons "$DAY")" =~ ^[0-9]+\ [0-9]+\ \*\ \*\ \*$ ]] && echo yes || echo no)"
check "check.yml has no macOS job" 0 "$(grep -c 'runs-on: macos' "$CHECK" || true)"
check "main-macos.yml has one" 1 "$(grep -c 'runs-on: macos' "$DAY")"
lines() { grep -cxF -- "$1" "$HOUR" || true; }
check "main-hourly.yml runs this script" 1 "$(lines '        run: .github/scripts/main-hourly.sh')"
check "and may start a run" 1 "$(grep -c '^      actions: write' "$HOUR")"
check "two at once do not run" "1 1" "$(lines '  group: main-hourly') $(lines '  cancel-in-progress: false')"

if [[ "$FAILURES" -gt 0 ]]; then
  echo "test-main-hourly: $FAILURES failure(s)." >&2
  exit 1
fi
echo "test-main-hourly: all passed."
