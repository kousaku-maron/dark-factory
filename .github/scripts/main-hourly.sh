#!/usr/bin/env bash
set -euo pipefail

# Starts check.yml on main when main's head has no run of it yet, for
# .github/workflows/main-hourly.yml. A run that waits, runs, passed, or failed
# counts. A canceled one does not, because it says nothing about the commit, and
# neither does one of a pull request, because a fork's branch may be called main.
#
# It keeps nothing between two runs and does not wait for the run it starts: when
# that one gets lost, main's head still has none an hour later. A read or a start
# that fails fails the script.
#
#   REPO=o/r .github/scripts/main-hourly.sh

: "${REPO:?}"

head="$(gh api "repos/$REPO/commits/main" --jq .sha)"
run="$(gh api "repos/$REPO/actions/workflows/check.yml/runs?branch=main&head_sha=$head&per_page=100" \
  --jq '[.workflow_runs[] | select(.event != "pull_request" and .conclusion != "cancelled")][0].html_url // empty')"
if [[ -n "$run" ]]; then
  echo "::notice::main's head has a run already: $run"
  exit 0
fi

if ! gh api --method POST "repos/$REPO/actions/workflows/check.yml/dispatches" -f ref=main --silent; then
  echo "::error::check.yml did not start on main. The next hour tries again. To start it now: gh workflow run check.yml --ref main"
  exit 1
fi
echo "::notice::Every test runs on main at $head, on Ubuntu."
