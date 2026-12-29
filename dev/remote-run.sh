#!/usr/bin/env bash
set -euo pipefail

# Runs tests or TLA+ configs of this repository on GitHub's machines instead of
# this one, waits, and brings the result and the logs back.
#
#   ./dev/remote-run.sh tests <entry point>...      # these tests
#   ./dev/remote-run.sh tests --changed             # what this branch needs, as run-all.sh --changed picks
#   ./dev/remote-run.sh tla <skill>[/<config>]...   # TLA+ configs, one job each; a skill alone is all of its own
#   ./dev/remote-run.sh watch <run id>              # waits for a run again, or fetches the result of an ended one
#   ./dev/remote-run.sh --list                      # the names tests and tla take
#   ./dev/remote-run.sh --help
#
#   --wait <minutes>   goes before tests, tla, or watch: how long to wait
#                      (default: 60 for tests, 420 for tla and watch)
#
# It runs a commit that is the head of a branch on origin, so commit and push
# first; it never pushes. What is pushed is public, and so are the run and its
# logs. Use GitHub's machines only for computing that belongs to developing this
# repository.
#
# Each job is reported once, when it ends, and its log is saved as
# .cache/remote-run/<run id>/<job name>.log. A failed job's log is printed too:
# the lines of the tests that failed, or else its last 100 lines.
#
# Exit codes:
#   0    everything passed
#   1    the run failed or was cancelled, or a job hit its limit
#   2    refused, and nothing started
#   3    the run did not start, runs another commit, or GitHub cannot be read
#   124  the wait is over, and the run goes on
#   130  Ctrl-C, or a TERM or HUP signal; a started run goes on

# Needs gh 2.97.0 or later, logged in. .github/workflows/remote-run.yml is the
# run itself.

POLL_SECONDS="${POLL_SECONDS:-30}"
LOG_RETRY_SECONDS="${LOG_RETRY_SECONDS:-5}"
MAX_FAILED_READS=10
WORKFLOW=remote-run.yml

ROOT="$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)"
cd "$ROOT"

# What this process knows of its run. RUN_ID stays empty until GitHub's answer
# names it, and ASKED says that GitHub may have been asked for one. REPORTED
# holds the ids of the jobs it has reported, each between spaces.
RUN_ID="" ASKED="" REPORTED=" "
# The commit the run must have, or nothing for watch, and find_branch's answer.
WANT_SHA="" BRANCH=""
# read_run sets these.
STATUS="" CONCLUSION="" RUN_SHA="" RUN_URL=""

say() { echo "remote-run: $*"; }
refuse() {
  say "$*" >&2
  exit 2
}
usage() { sed -n '4,/^$/{s/^# \{0,1\}//p;}' "$ROOT/dev/remote-run.sh"; }

WORK="$(mktemp -d)"
cleanup() {
  local child
  for child in $(jobs -p); do kill "$child" 2>/dev/null || true; done
  rm -rf "$WORK"
}
trap cleanup EXIT

# in_background <file> <command>...: runs the command with its output in the file
# and its errors in WORK/error, and returns its exit code. bash handles a signal
# only after a command in the foreground ends, but interrupts wait. So a signal to
# this process alone works at once, and cleanup ends the command. The files are
# not redirected around the call, or they would take what interrupted says.
in_background() {
  "${@:2}" < /dev/null > "$1" 2> "$WORK/error" &
  wait "$!"
}

interrupted() {
  trap '' INT TERM HUP
  if [[ -n "$RUN_ID" ]]; then
    say "interrupted. The run goes on." >&2
    how_to_come_back >&2
    echo "  To cancel it: gh run cancel $RUN_ID --repo $REPO" >&2
  elif [[ -n "$ASKED" ]]; then
    say "interrupted while GitHub was asked for a run, so one may have started." >&2
    where_to_look >&2
  else
    say "interrupted. Nothing started." >&2
  fi
  exit 130
}
trap interrupted INT TERM HUP

how_to_come_back() { echo "  To wait for it again: ./dev/remote-run.sh watch $RUN_ID"; }
where_to_look() { echo "  Look for it here: https://github.com/$REPO/actions/workflows/$WORKFLOW"; }

# gh_error: what gh said when its last call failed, in one line.
gh_error() { tr -s '\r\n' ' ' < "$WORK/error"; }

# repo_of <remote url>: prints owner/name for a repository on GitHub.
repo_of() {
  local re='github\.com[^/:]*(:[0-9]+)?[/:]([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)$' url="${1%/}"
  if [[ "${url%.git}" =~ $re ]]; then echo "${BASH_REMATCH[2]}"; fi
}

# find_branch: sets BRANCH to a branch on origin whose head is WANT_SHA, the
# current branch when it is one of them, or to nothing.
find_branch() {
  if ! in_background "$WORK/heads" git ls-remote --heads origin; then
    say "origin cannot be read, so nothing started: $(gh_error)" >&2
    exit 3
  fi
  BRANCH="$(awk -v sha="$WANT_SHA" -v current="$(git symbolic-ref --quiet --short HEAD || true)" '
    $1 "" == sha { name = substr($2, length("refs/heads/") + 1); if (found == "" || name == current) found = name }
    END { print found }' "$WORK/heads")"
}

# start <kind> <names>: starts the run on BRANCH and sets RUN_ID. The id in the
# answer is the only way to know which run is its own: several may start on one
# commit at once, so it never looks for the newest.
start() {
  ASKED=1
  if in_background "$WORK/started" gh api --method POST "repos/$REPO/actions/workflows/$WORKFLOW/dispatches" \
    -f "ref=$BRANCH" -f "inputs[kind]=$1" -f "inputs[names]=$2" -F return_run_details=true \
    --jq .workflow_run_id \
    && grep -qxE '[0-9]+' "$WORK/started"; then
    RUN_ID="$(cat "$WORK/started")"
    return
  fi
  {
    say "GitHub named no run that it started: $(gh_error) $(tr -s '\r\n' ' ' < "$WORK/started")"
    if grep -q 'HTTP 404' "$WORK/error"; then
      echo "  GitHub can start $WORKFLOW only once it is on main or has run once."
    fi
    echo "  When only the answer was lost, a run may have started anyway."
    where_to_look
  } >&2
  exit 3
}

read_run() {
  in_background "$WORK/run" gh api "repos/$REPO/actions/runs/$RUN_ID" \
    --jq '[.status, .conclusion // "-", .head_sha, .html_url] | @tsv' || return 1
  IFS=$'\t' read -r STATUS CONCLUSION RUN_SHA RUN_URL < "$WORK/run"
}

# read_jobs: writes a line "<id> <conclusion> <minutes> <url> <name>", with tabs,
# for each job that has ended.
read_jobs() {
  in_background "$WORK/jobs" gh api --paginate "repos/$REPO/actions/runs/$RUN_ID/jobs?per_page=100" \
    --jq '.jobs[] | select(.status == "completed")
      | [.id, .conclusion, ((((.completed_at // .started_at) | fromdate) - (.started_at | fromdate)) / 60 | round), .html_url, .name]
      | @tsv'
}

# save_log <job id> <file>: saves the job's log without the time each line
# starts with and without colors. A log can come a moment after its job ends.
save_log() {
  local try=1 bom=$'\xef\xbb\xbf' esc=$'\033'
  # gh refuses to print a log with colors in it without this flag, which it has
  # since 2.97.0.
  until in_background "$WORK/log" gh api --allow-escape-sequences "repos/$REPO/actions/jobs/$1/logs"; do
    [[ "$try" -lt 3 ]] || return 1
    try=$((try + 1))
    in_background /dev/null sleep "$LOG_RETRY_SECONDS"
  done
  mkdir -p "$(dirname "$2")" || return 1
  LC_ALL=C sed -E -e "s/^($bom)?[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+Z //" -e "s/$esc\\[[0-9;]*[A-Za-z]//g" "$WORK/log" \
    | LC_ALL=C tr -d '\033' > "$2"
}

# print_failure <log>: prints what the tests that failed wrote, when the log has
# the line in which run-all.sh names them, or else the end of the log.
print_failure() {
  local summary
  summary="$(LC_ALL=C grep -E '^run-all: failed: .* \([0-9]+s\)$' "$1" | tail -n 1 || true)"
  if [[ -z "$summary" ]]; then
    tail -n 100 "$1"
    return
  fi
  summary="$summary" LC_ALL=C awk '
    BEGIN {
      labels = ENVIRON["summary"]
      sub(/^run-all: failed: /, "", labels)
      sub(/ \([0-9]+s\)$/, "", labels)
      n = split(labels, label, ", ")
    }
    { for (i = 1; i <= n; i++) if (index($0, "[" label[i] "] ") == 1) { print; next } }
    END { print ENVIRON["summary"] }' "$1"
}

report_job() {
  local id="$1" conclusion="$2" minutes="$3" url="$4" name="$5" log reason result=ok
  log="$ROOT/.cache/remote-run/$RUN_ID/$(printf '%s' "$name" | LC_ALL=C tr -c 'A-Za-z0-9._-' '-').log"
  [[ "$conclusion" == success ]] || result="FAILED ($conclusion)"
  echo "$result - $name, $minutes min"
  if ! save_log "$id" "$log"; then
    # Only the first line: after an unknown flag, gh prints its whole usage.
    reason="$(head -n 1 "$WORK/error")"
    echo "  Its log cannot be read${reason:+: $reason}. See $url"
    if [[ "$reason" == "unknown flag"* ]]; then echo "  Reading a log needs gh 2.97.0 or later."; fi
    return
  fi
  echo "  log: $log"
  if [[ "$conclusion" != success ]]; then print_failure "$log"; fi
}

report_new_jobs() {
  local id conclusion minutes url name
  while IFS=$'\t' read -r id conclusion minutes url name; do
    if [[ "$conclusion" == skipped || "$REPORTED" == *" $id "* ]]; then continue; fi
    report_job "$id" "$conclusion" "$minutes" "$url" "$name"
    REPORTED="$REPORTED$id "
  done < "$WORK/jobs"
}

# leave_wrong_run: somebody pushed to the branch between the check and the
# start, so the run is of a commit nobody asked about.
leave_wrong_run() {
  say "the branch moved on, and the run is of $RUN_SHA, not of $WANT_SHA. $RUN_URL" >&2
  if in_background /dev/null gh api --method POST "repos/$REPO/actions/runs/$RUN_ID/cancel" --silent; then
    say "cancelled it. Pull, or push again, and start over." >&2
  else
    say "it could not be cancelled: $(gh_error)" >&2
    echo "  To cancel it: gh run cancel $RUN_ID --repo $REPO" >&2
  fi
  exit 3
}

# poll: reads the run and reports the jobs that ended since the last time. The
# jobs come after the run, so once the run is completed it has seen all of them.
poll() {
  read_run || return 1
  [[ -z "$WANT_SHA" || "$RUN_SHA" == "$WANT_SHA" ]] || leave_wrong_run
  read_jobs || return 1
  report_new_jobs
}

finish() {
  if [[ "$CONCLUSION" == success ]]; then
    say "everything passed. $RUN_URL"
    exit 0
  fi
  say "the run ended as $CONCLUSION. $RUN_URL" >&2
  exit 1
}

# wait_for_run <minutes>: polls until the run ends or the time is over, and exits.
wait_for_run() {
  local deadline=$((SECONDS + $1 * 60)) failed=0
  while :; do
    if poll; then
      failed=0
      if [[ "$STATUS" == completed ]]; then finish; fi
    else
      failed=$((failed + 1))
      say "GitHub cannot be read ($failed of $MAX_FAILED_READS): $(gh_error)" >&2
      if [[ "$failed" -ge "$MAX_FAILED_READS" ]]; then
        say "gave up. The run may still go on." >&2
        how_to_come_back >&2
        exit 3
      fi
    fi
    if [[ "$SECONDS" -ge "$deadline" ]]; then
      say "the wait of $1 minutes is over. The run goes on." >&2
      how_to_come_back >&2
      exit 124
    fi
    in_background /dev/null sleep "$POLL_SECONDS"
  done
}

minutes=""
if [[ "${1:-}" == --wait ]]; then
  [[ "${2:-}" =~ ^(0|[1-9][0-9]{0,5})$ ]] || refuse "--wait takes a number of minutes."
  minutes="$2"
  shift 2
fi

kind="${1:-}"
case "$kind" in
  --help)
    usage
    exit 0
    ;;
  --list)
    .github/scripts/plan-remote-run.sh --list
    exit 0
    ;;
  tests | tla) ;;
  watch) [[ $# -eq 2 && "$2" =~ ^[1-9][0-9]*$ ]] || refuse "watch takes the id of one run." ;;
  *)
    usage >&2
    exit 2
    ;;
esac

command -v gh > /dev/null || refuse "gh is not on PATH. Install the GitHub CLI, 2.97.0 or later, and run gh auth login."
REPO="$(repo_of "$(git config --get remote.origin.url || true)")"
[[ -n "$REPO" ]] || refuse "origin is not a repository on GitHub."

if [[ "$kind" == watch ]]; then
  RUN_ID="$2"
  wait_for_run "${minutes:-420}"
fi

if [[ "$kind" == tests && $# -eq 2 && "$2" == --changed ]]; then
  picked="$(./dev/select-tests.sh --branch --why | cut -f1)" || refuse "dev/select-tests.sh failed."
  # shellcheck disable=SC2086 # entry points hold no spaces
  set -- tests $picked
fi
.github/scripts/plan-remote-run.sh "$@" > /dev/null || exit 2
shift

if [[ -n "$(git status --porcelain --untracked-files=normal)" ]]; then
  refuse "there are uncommitted changes, or files git does not track, and GitHub would not see them. Commit and push them first. What is pushed is public."
fi
WANT_SHA="$(git rev-parse HEAD)"
find_branch
[[ -n "$BRANCH" ]] || refuse "$WANT_SHA is not the head of a branch on origin, and GitHub starts a run only there. Push it, or pull when the branch has moved on. What is pushed is public."

start "$kind" "$*"
say "started https://github.com/$REPO/actions/runs/$RUN_ID"
how_to_come_back
if [[ "$kind" == tests ]]; then default=60; else default=420; fi
wait_for_run "${minutes:-$default}"
