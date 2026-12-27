#!/usr/bin/env bash
set -euo pipefail

# Starts check.yml on main after GitHub's Auto-merge merged a pull request, for
# .github/workflows/main-tests.yml. The gate turns Auto-merge on with
# GITHUB_TOKEN, and GitHub starts no push workflow for a merge made with it.
# workflow_dispatch is an event that token may start.
#
# When main's head has a run already, it starts no second one, so running it
# again is safe, but two at once are not: main-tests.yml runs one at a time.
#
# It fails when it cannot start the run, and when no run shows on main after it
# asked for one.
#
#   REPO=o/r .github/scripts/start-main-tests.sh

: "${REPO:?}"
WAIT_TRIES="${WAIT_TRIES:-36}"
WAIT_SECONDS="${WAIT_SECONDS:-5}"

main_run() {
  local head
  head="$(gh api "repos/$REPO/commits/main" --jq .sha)" || return 1
  gh api "repos/$REPO/actions/workflows/check.yml/runs?branch=main&head_sha=$head&per_page=1" \
    --jq '.workflow_runs[].html_url'
}

run="$(main_run)"
if [[ -n "$run" ]]; then
  echo "::notice::main's head has a run already: $run"
  exit 0
fi

if ! gh api --method POST "repos/$REPO/actions/workflows/check.yml/dispatches" -f ref=main --silent; then
  echo "::error::check.yml did not start on main. Run this job again, or: gh workflow run check.yml --ref main"
  exit 1
fi

# The run shows in the list a moment later. The next run of this script must
# see it, or it would start a second one.
tries=0
until run="$(main_run)" && [[ -n "$run" ]]; do
  tries=$((tries + 1))
  if [[ "$tries" -ge "$WAIT_TRIES" ]]; then
    echo "::error::GitHub took the request, but no check.yml run shows on main."
    exit 1
  fi
  sleep "$WAIT_SECONDS"
done
echo "::notice::Every test runs on main: $run"
