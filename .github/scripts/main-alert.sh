#!/usr/bin/env bash
set -euo pipefail

# Opens an issue when the tests fail on main, and another when GitHub has had no
# macOS runner for them, for the main-alert jobs in .github/workflows/check.yml,
# which tests on Ubuntu, and .github/workflows/main-macos.yml.
# Their titles tell the two apart, because only the first asks for a fix. Opens
# one for each other workflow that fails on main, for
# .github/workflows/main-alert.yml. It never closes an issue.
#
# For the tests, TESTS_WORKFLOW is the file name of the workflow that ran them,
# and RESULTS holds one "<job>=<result>" word per job main-alert needs.
# - Every result is success: does nothing.
# - Any other result: opens the issue FAILED_TITLE, or comments on the one
#   already open. Both workflows share it. A failure counts also when main has
#   moved on, and the text says which commits came since the last run of
#   TESTS_WORKFLOW that passed. When a newer run passed: does nothing, because
#   main has the fix by now.
# - Only test-macos is not success, and each of its shards that did not pass
#   never got a runner: does nothing, because GitHub often has no macOS runner
#   free. Once every macOS shard last ran to its end more than MACOS_DAYS ago,
#   passed or failed, it opens the issue NO_RUNNER_TITLE, or comments on the one
#   already open.
#
# For another workflow, WORKFLOW is its name, and the run at RUN_URL did not
# pass. It opens the issue "The <WORKFLOW> workflow fails on main", or comments on
# the one already open, with only the names and results of the jobs that did not
# pass, because one of them looks for secrets. Every failed run counts, also when
# main has moved on: no run may follow for main's head, and a secret scan that
# passes says nothing about the commits of an earlier push.
#
# github-actions[bot] opens at most ISSUES_PER_HOUR issues in an hour and
# ISSUES_PER_DAY in 24 hours through this script. Every one counts, whatever its
# title, closed ones included, and no issue that another script opened. At a
# limit, the script comments on the newest of them instead of opening one. For the
# tests it does so once for each limit, title, and TESTS_WORKFLOW. For another
# workflow it does so for each failed run, because a later run may say nothing
# about its commits. The workflows fill both from the repository variables
# CI_ISSUES_PER_HOUR and CI_ISSUES_PER_DAY, empty when not set.
#
# The shards come from the jobs of RUN_URL's run and of main's earlier runs. A
# read that fails fails the script.
#
#   REPO=o/r TESTS_WORKFLOW=check.yml RESULTS="select=success test-ubuntu=failure" RUN_URL=<url>/<run id> SHA=<sha> .github/scripts/main-alert.sh
#   REPO=o/r WORKFLOW=security RUN_URL=<url>/actions/runs/<run id>/attempts/<n> SHA=<sha> .github/scripts/main-alert.sh

WORKFLOW="${WORKFLOW:-}"
: "${REPO:?}" "${RUN_URL:?}" "${SHA:?}"
[[ -n "$WORKFLOW" ]] || : "${RESULTS:?}" "${TESTS_WORKFLOW:?}"
FAILED_TITLE="Tests fail on main"
NO_RUNNER_TITLE="No macOS runner for the tests on main"
ALERT_MARKER="<!-- main-alert -->" # in the text of every issue it opens
MACOS_DAYS=3
HISTORY=100
ISSUES_PER_HOUR="${ISSUES_PER_HOUR:-1}"
ISSUES_PER_DAY="${ISSUES_PER_DAY:-3}"

# check_limit <repository variable> <value>: 0 is refused, because the script
# would then have no issue to say on that it held one back.
check_limit() {
  [[ ! "$2" =~ ^[1-9][0-9]{0,3}$ ]] || return 0
  echo "::error::The repository variable $1 is \"$2\". Set it to a whole number from 1 to 9999, or delete it to use the default." >&2
  exit 1
}
check_limit CI_ISSUES_PER_HOUR "$ISSUES_PER_HOUR"
check_limit CI_ISSUES_PER_DAY "$ISSUES_PER_DAY"

# open_issue <title>: prints the number of the bot's open issue with that title.
# The REST list, unlike search, includes an issue opened a moment ago.
open_issue() {
  local found
  found="$(gh api --paginate "repos/$REPO/issues?state=open&creator=github-actions%5Bbot%5D&per_page=100" \
    --jq ".[] | select(.pull_request == null and .title == \"$1\") | .number")" || return 1
  echo "${found%%$'\n'*}"
}

# count_recent: counts the issues with ALERT_MARKER that the bot opened in the
# last hour and in the last 24 hours, and sets newest to the number of the newest,
# or 0. GitHub's since compares the last update, so it also lists older issues.
count_recent() {
  local now since issues number created
  in_hour=0 in_day=0 newest=0
  now="$(date +%s)"
  # perl, because no flag of date prints a past time on both Linux and macOS.
  since="$(perl -MPOSIX=strftime -e 'print strftime("%Y-%m-%dT%H:%M:%SZ", gmtime(shift))' "$((now - 86400))")"
  issues="$(gh api --paginate "repos/$REPO/issues?state=all&creator=github-actions%5Bbot%5D&since=$since&per_page=100" \
    --jq ".[] | select(.pull_request == null and (.body // \"\" | contains(\"$ALERT_MARKER\"))) | [.number, (.created_at | fromdate)] | @tsv")"
  while IFS=$'\t' read -r number created; do
    [[ -n "$number" && $((now - created)) -lt 86400 ]] || continue
    in_day=$((in_day + 1))
    if [[ $((now - created)) -lt 3600 ]]; then in_hour=$((in_hour + 1)); fi
    if [[ "$number" -gt "$newest" ]]; then newest="$number"; fi
  done <<<"$issues"
}

# read_macos <run id>: counts the macOS shards of the run: passed, failed,
# no_runner (never got one, whose runner_id is 0), and other (such as one that
# hit its time limit after it started). Sets ended and ended_at to when the last
# one ended, in epoch seconds and as GitHub writes it.
read_macos() {
  local shards conclusion runner epoch at
  passed=0 failed=0 no_runner=0 other=0 ended=0 ended_at=""
  shards="$(gh api "repos/$REPO/actions/runs/$1/jobs?per_page=100" \
    --jq '.jobs[] | select(.name | startswith("test (macos-latest,")) | [.conclusion // "none", .runner_id // 0, (.completed_at // "1970-01-01T00:00:00Z" | fromdate, .)] | @tsv')" || return 1
  while IFS=$'\t' read -r conclusion runner epoch at; do
    case "$conclusion/$runner" in
      /) continue ;;
      skipped/*) other=$((other + 1)) ;;
      */0) no_runner=$((no_runner + 1)) ;;
      success/*) passed=$((passed + 1)) ;;
      failure/*) failed=$((failed + 1)) ;;
      *) other=$((other + 1)) ;;
    esac
    if [[ "$epoch" -gt "$ended" ]]; then ended="$epoch" ended_at="$at"; fi
  done <<<"$shards"
}

# last_macos_run: finds main's newest run whose macOS shards all ran to their
# end, and sets last_url, ended and ended_at, or an empty last_url when none of
# the newest HISTORY runs did.
last_macos_run() {
  local runs id url
  last_url=""
  runs="$(gh api "repos/$REPO/actions/workflows/$TESTS_WORKFLOW/runs?branch=main&per_page=$HISTORY" \
    --jq '.workflow_runs[] | select(.event != "pull_request") | [.id, .html_url] | @tsv')" || return 1
  while IFS=$'\t' read -r id url; do
    [[ -n "$id" ]] || continue
    read_macos "$id" || return 1
    if [[ $((passed + failed)) -gt 0 && $((no_runner + other)) -eq 0 ]]; then
      last_url="$url"
      return
    fi
  done <<<"$runs"
}

unpassed=""
add_unpassed() {
  local job="$1" result="$2"
  unpassed="${unpassed:+$unpassed, }$job ($result)"
}

hint="CI does not close this issue. The pull request that fixes the failure closes it, with \`Closes #N\` in its description, where N is the number of this issue."
if [[ -n "$WORKFLOW" ]]; then
  macos_only=no
  title="The $WORKFLOW workflow fails on main"
  hint="$hint Close it by hand when the fix needs no pull request."
  jobs="$(gh api "repos/$REPO/actions/runs/${RUN_URL#*/actions/runs/}/jobs?per_page=100" \
    --jq '.jobs[] | [.conclusion // "none", .name] | @tsv')"
  while IFS=$'\t' read -r conclusion job; do
    case "$conclusion" in "" | success | skipped) continue ;; esac
    add_unpassed "$job" "$conclusion"
  done <<<"$jobs"
  # A run canceled while it waited has no job.
  unpassed="${unpassed:-none started}"
  what="These jobs did not pass on main at $SHA: $unpassed. Run: $RUN_URL."
else
  macos_only=yes
  title="$FAILED_TITLE"
  hint="A pull request runs only the tests it needs, and never macOS, so a failure can show here first. $hint If the work ends with no pull request that fixes it, close this issue by hand. While it stays open, the next failure only adds a comment here, and nobody starts to fix it."
  for result in $RESULTS; do
    [[ "$result" != *=success ]] || continue
    add_unpassed "${result%%=*}" "${result#*=}"
    [[ "$result" == test-macos=* ]] || macos_only=no
  done
  [[ -n "$unpassed" ]] || exit 0

  # A fork's branch may be called main too.
  last_pass="$(gh api "repos/$REPO/actions/workflows/$TESTS_WORKFLOW/runs?branch=main&status=success&per_page=100" \
    --jq '[.workflow_runs[] | select(.event != "pull_request")][0] // empty | [.id, .head_sha, .html_url] | @tsv')"
  IFS=$'\t' read -r pass_id pass_sha pass_url <<<"$last_pass"
  # GitHub counts the IDs of runs up.
  if [[ -z "$pass_id" ]]; then
    since="GitHub has no run of $TESTS_WORKFLOW on main that passed."
  elif [[ "$pass_id" -gt "${RUN_URL##*/}" ]]; then
    echo "A newer run of $TESTS_WORKFLOW passed on main: $pass_url"
    exit 0
  elif [[ "$pass_sha" == "$SHA" ]]; then
    since="The same commit passed before: $pass_url."
  else
    since="Changes since the last run that passed: https://github.com/$REPO/compare/$pass_sha...$SHA."
  fi
  what="These jobs of $TESTS_WORKFLOW did not pass on main at $SHA: $unpassed. Run: $RUN_URL. $since"
fi

if [[ "$macos_only" == yes ]]; then
  read_macos "${RUN_URL##*/}"
  if [[ "$no_runner" -gt 0 && $((failed + other)) -eq 0 ]]; then
    idle="$no_runner"
    last_macos_run
    if [[ -n "$last_url" && $(($(date +%s) - ended)) -le $((MACOS_DAYS * 86400)) ]]; then
      echo "::notice::GitHub had no runner for $idle macOS shard(s). Every macOS shard last ran at $ended_at: $last_url"
      exit 0
    fi
    # No run found counts as too long ago: nothing shows that macOS ran.
    last="None of the newest $HISTORY runs on main ran every macOS shard."
    if [[ -n "$last_url" ]]; then last="Every macOS shard last ran at $ended_at: $last_url."; fi
    title="$NO_RUNNER_TITLE"
    hint="No test failed in that run. A failure gets an issue of its own, \"$FAILED_TITLE\". CI does not close this issue. Close it by hand once the macOS tests have run again."
    what="The macOS tests have not fully run on main for more than $MACOS_DAYS days, because GitHub had no runner for them. $last The run at $SHA had no runner for $idle macOS shard(s) either: $RUN_URL."
  fi
fi

issue="$(open_issue "$title")"
if [[ -n "$issue" ]]; then
  # dark-factory (tells_of in apps/dark-factory/src/commands/main_ci.blood) reads
  # only the bodies of issues, not the comments, and asks the owner about a red
  # workflow when no open issue links a failed run of it. So the body gets a link
  # for each of the workflows that share the issue.
  if [[ "$title" == "$FAILED_TITLE" ]]; then
    body="$(gh api "repos/$REPO/issues/$issue" --jq '.body // ""')"
    if [[ "$body" != *"$TESTS_WORKFLOW"* ]]; then
      gh issue edit "$issue" --repo "$REPO" --body "$body

$TESTS_WORKFLOW did not pass on main either, at $SHA. Run: $RUN_URL."
    fi
  fi
  gh issue comment "$issue" --repo "$REPO" --body "Still open. $what"
  exit 0
fi

count_recent
limit=""
if [[ "$in_hour" -ge "$ISSUES_PER_HOUR" ]]; then
  limit=CI_ISSUES_PER_HOUR
  reached="$in_hour issue(s) in the last hour, and the limit is $ISSUES_PER_HOUR"
fi
if [[ "$in_day" -ge "$ISSUES_PER_DAY" ]]; then
  limit=CI_ISSUES_PER_DAY
  reached="$in_day issue(s) in the last 24 hours, and the limit is $ISSUES_PER_DAY"
fi
if [[ -z "$limit" ]]; then
  gh issue create --repo "$REPO" --title "$title" --body "$what $hint

$ALERT_MARKER"
  exit 0
fi

marker="<!-- main-alert held back: $limit, $title, ${WORKFLOW:+$RUN_URL}${TESTS_WORKFLOW:-} -->"
comments="$(gh api --paginate "repos/$REPO/issues/$newest/comments?per_page=100" \
  --jq '.[] | select(.user.login == "github-actions[bot]") | .body')"
if [[ "$comments" == *"$marker"* ]]; then
  echo "::notice::$limit holds back the issue \"$title\", as a comment on #$newest already says. $what"
  exit 0
fi
gh issue comment "$newest" --repo "$REPO" --body "CI did not open the issue \"$title\". It has opened $reached (the repository variable \`$limit\`). $what The next run on main that fails after the count is below the limit opens it.

$marker"
