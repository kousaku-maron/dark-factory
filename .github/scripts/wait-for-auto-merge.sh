#!/usr/bin/env bash
set -euo pipefail

# Says whether GitHub's Auto-merge merged the pull request at HEAD_SHA, for
# .github/workflows/main-tests.yml: prints "merged=true", and appends it to
# GITHUB_OUTPUT.
#
# It runs each time a workflow of the pull request completes, or a commit status
# on its head turns to success. The merge comes seconds after the last of them,
# so it waits WAIT_TRIES times WAIT_SECONDS for it. It says nothing about a pull
# request that did not merge or that a person merged, whose push starts check.yml.
#
# It fails when GitHub could merge but did not while it waited.
#
#   REPO=o/r HEAD_SHA=<sha> [GITHUB_OUTPUT=<file>] .github/scripts/wait-for-auto-merge.sh

: "${REPO:?}" "${HEAD_SHA:?}"
WAIT_TRIES="${WAIT_TRIES:-36}"
WAIT_SECONDS="${WAIT_SECONDS:-5}"
BOT="github-actions[bot]"

pr="$(gh api "repos/$REPO/commits/$HEAD_SHA/pulls" \
  --jq "[.[] | select(.base.ref == \"main\" and .head.sha == \"$HEAD_SHA\") | .number][0] // empty")"
if [[ -z "$pr" ]]; then
  echo "::notice::No pull request to main has the head $HEAD_SHA."
  exit 0
fi

tries=0
while :; do
  # A failed read counts as not merged yet.
  state="$(gh api "repos/$REPO/pulls/$pr" \
    --jq '[.state, .merged_by.login // "-", .auto_merge != null, .mergeable_state, .head.sha] | @tsv')" \
    || state=$'open\t-\ttrue\tunread\t'"$HEAD_SHA"
  IFS=$'\t' read -r open merged_by auto mergeable head_sha <<<"$state"
  if [[ "$head_sha" != "$HEAD_SHA" ]]; then
    echo "::notice::The head of #$pr moved to $head_sha, whose own checks look for the merge."
    exit 0
  fi
  [[ "$merged_by" != "$BOT" ]] || break
  if [[ "$open" != open || "$auto" != true ]]; then
    echo "::notice::Auto-merge did not merge #$pr (state $open, merged by $merged_by, Auto-merge on: $auto)."
    exit 0
  fi
  tries=$((tries + 1))
  if [[ "$tries" -ge "$WAIT_TRIES" ]]; then
    case "$mergeable" in
      blocked | behind | dirty)
        echo "::notice::#$pr is not ready to merge ($mergeable). The next workflow of #$pr that completes, or status that turns to success, looks again."
        exit 0
        ;;
    esac
    echo "::error::GitHub has not merged #$pr, whose merge state is $mergeable. If it merges later, start the tests with: gh workflow run check.yml --ref main"
    exit 1
  fi
  sleep "$WAIT_SECONDS"
done

echo "::notice::Auto-merge merged #$pr."
echo "merged=true" | tee -a "${GITHUB_OUTPUT:-/dev/null}"
