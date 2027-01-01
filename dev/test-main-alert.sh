#!/usr/bin/env bash
set -euo pipefail

# Tests .github/scripts/main-alert.sh against a fake gh that keeps issues, their
# creation times, and their comments: a failed or unfinished test job on main, on
# Linux or macOS, opens one issue that names it and the commits since the last
# run that passed, a failure while it is open comments on it instead of opening
# another, and a pass, or a failure that a newer run passed after, does nothing.
# The text of the issue links a run of each workflow that failed. macOS
# shards that only got no runner open an issue with another title once every
# shard last ran more than 3 days ago. At the limit of issues per hour or per 24
# hours, the alert comments on the bot's newest issue, once, instead of opening
# one. Another workflow that fails on main opens an issue of its own, under the
# same limits, and at a limit each of its failed runs gets a comment. Also checks
# that check.yml and main-macos.yml run the alert on main only, with the result of
# every test job main runs and the limits, that main-alert.yml runs it for the
# other workflows, and that all of them run one at a time and wait.
#
#   ./dev/test-main-alert.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/lib/system-bash.sh"
if ! command -v jq >/dev/null; then
  echo "test-main-alert: the stand-in for gh needs jq. Install it." >&2
  exit 1
fi
ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)"
ALERT="$ROOT/.github/scripts/main-alert.sh"
SANDBOX="$(mktemp -d)"
trap 'rm -rf "${SANDBOX:?}"' EXIT
export HOME="$SANDBOX/home"
mkdir -p "$HOME" "$SANDBOX/bin"
export PATH="$SANDBOX/bin:$PATH" REPO=o/r RUN_URL=https://example.invalid/run/50 SHA=abc123
unset ISSUES_PER_HOUR ISSUES_PER_DAY
FAILURES=0

# The fake gh keeps the bot's issues in FAKE/issues, one
# "<number> <open|closed> <created> <updated> <issue|other|pull> <title>" line
# each, with tabs between and the times in epoch seconds, where "other" is an issue
# without the alert's mark in its text, the text of each issue the alert opened in
# FAKE/body-<number>, and each comment in
# FAKE/comments/<number>-<count>-<bot|person>. FAKE/next is the next issue number
# and FAKE/head is main's head. It answers as gh does after --jq, and leaves out
# only what the request or its filter leaves out. It appends every call to
# FAKE/asked and every write to FAKE/calls, and puts the last text written in
# FAKE/text. A read whose path has the text in FAKE/down fails. FAKE/jobs-<run
# id> holds one "<conclusion> <runner id> <end in epoch seconds> <end>" line per
# macOS shard of that run, and FAKE/runs-<workflow file> one
# "<run id> <event> <conclusion> <sha>" line per run of that workflow on a branch
# called main, the newest first, which go through the real filter. FAKE/jobs-<run id>-<attempt> holds one
# "<conclusion><tab><name>" line per job of a run of another workflow. A read of a
# file that is missing fails, and so does any other call, such as gh issue close.
FAKE="$SANDBOX/fake"
export FAKE
cat > "$SANDBOX/bin/gh" <<'GH'
#!/usr/bin/env bash
set -euo pipefail
echo "$*" >> "$FAKE/asked"
fail() { echo "fake gh: $*" >&2; exit 1; }
if [[ "$1" == api && -f "$FAKE/down" && "$2 $3" == *"$(cat "$FAKE/down")"* ]]; then fail "HTTP 502"; fi
bot="creator=github-actions%5Bbot%5D"
case "$1 $2 $3" in
  "api repos/o/r/commits/main --jq") cat "$FAKE/head" ;;
  "api repos/o/r/actions/runs/"*"/attempts/"*"/jobs?per_page=100 --jq")
    [[ "$4" == '.jobs[] | [.conclusion // "none", .name] | @tsv' ]] || fail "unexpected filter $4"
    id="${2#repos/o/r/actions/runs/}"
    id="${id%/jobs*}"
    cat "$FAKE/jobs-${id/\/attempts\//-}" ;;
  "api repos/o/r/actions/runs/"*"/jobs?per_page=100 --jq")
    id="${2#repos/o/r/actions/runs/}"
    tr ' ' '\t' < "$FAKE/jobs-${id%%/*}" ;;
  "api repos/o/r/actions/workflows/"*"/runs?branch=main&per_page=100 --jq" | \
  "api repos/o/r/actions/workflows/"*"/runs?branch=main&status=success&per_page=100 --jq")
    file="${2#repos/o/r/actions/workflows/}"
    only=""
    if [[ "$2" == *"&status=success&"* ]]; then only=success; fi
    jq -Rn --arg only "$only" '{workflow_runs: [inputs / " "
      | {id: (.[0] | tonumber), event: .[1], conclusion: .[2], head_sha: .[3], html_url: "https://example.invalid/run/\(.[0])"}
      | select($only == "" or .conclusion == $only)]}' < "$FAKE/runs-${file%%/*}" | jq -r "$4" ;;
  "api repos/o/r/issues/"*" --jq")
    [[ "$4" == '.body // ""' ]] || fail "unexpected filter $4"
    cat "$FAKE/body-${2##*/}" ;;
  "api --paginate repos/o/r/issues?state=open&$bot&per_page=100")
    title="$(sed -n 's/.*\.title == "\([^"]*\)".*/\1/p' <<<"$5")"
    awk -F'\t' -v title="$title" '$2 == "open" && $6 == title { print $1 }' "$FAKE/issues" ;;
  "api --paginate repos/o/r/issues?state=all&$bot&since="*"&per_page=100")
    [[ "$5" == *"[.number, (.created_at | fromdate)] | @tsv" ]] || fail "unexpected filter $5"
    since="${3#*&since=}"
    since="${since%%&*}"
    while IFS=$'\t' read -r number _ created updated kind _; do
      [[ "$kind" != pull || "$5" != *".pull_request == null"* ]] || continue
      [[ "$kind" != other || "$5" != *'(.body // "" | contains("<!-- main-alert -->"))'* ]] || continue
      updated="$(perl -MPOSIX=strftime -e 'print strftime("%Y-%m-%dT%H:%M:%SZ", gmtime(shift))' "$updated")"
      [[ "$updated" < "$since" ]] || printf '%s\t%s\n' "$number" "$created"
    done < "$FAKE/issues" ;;
  "api --paginate repos/o/r/issues/"*"/comments?per_page=100")
    [[ "$5" == *"| .body" ]] || fail "unexpected filter $5"
    number="${3#repos/o/r/issues/}"
    for comment in "$FAKE/comments/${number%%/*}"-*; do
      [[ -f "$comment" ]] || continue
      [[ "$comment" == *-bot || "$5" != *'select(.user.login == "github-actions[bot]")'* ]] || continue
      cat "$comment"
    done ;;
  "issue create --repo")
    [[ $# -eq 8 && "$4 $5 $7" == "o/r --title --body" ]] || fail "unexpected $*"
    number="$(cat "$FAKE/next")"
    echo "$((number + 1))" > "$FAKE/next"
    kind=other
    if [[ "$8" == *"<!-- main-alert -->"* ]]; then kind=issue; fi
    printf '%s\topen\t%s\t%s\t%s\t%s\n' "$number" "$(date +%s)" "$(date +%s)" "$kind" "$6" >> "$FAKE/issues"
    echo "create $number" >> "$FAKE/calls"
    echo "$8" > "$FAKE/text"
    echo "$8" > "$FAKE/body-$number" ;;
  "issue edit "*)
    [[ $# -eq 7 && "$4 $5 $6" == "--repo o/r --body" ]] || fail "unexpected $*"
    [[ -f "$FAKE/body-$3" ]] || fail "no issue $3"
    echo "edit $3" >> "$FAKE/calls"
    echo "$7" > "$FAKE/body-$3" ;;
  "issue comment "*)
    [[ $# -eq 7 && "$4 $5 $6" == "--repo o/r --body" ]] || fail "unexpected $*"
    grep "^$3"$'\t' "$FAKE/issues" > /dev/null || fail "no issue $3"
    echo "comment $3" >> "$FAKE/calls"
    echo "$7" > "$FAKE/text"
    echo "$7" > "$FAKE/comments/$3-$(grep -c . "$FAKE/calls")-bot" ;;
  *) fail "unexpected $*" ;;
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

# RESULTS as check.yml and main-macos.yml pass it.
PASS="select=success test-ubuntu=success"
LINUX="select=success test-ubuntu=failure"
MACOS="select=success test-macos=failure"

DAY=86400
HOUR_AGO=3700
NOW="$(date +%s)"
# shard <conclusion> <runner id> [<seconds ago it ended>]
shard() { echo "$1 $2 $((NOW - ${3:-0})) ended-${3:-0}-ago"; }

# shards: the macOS shards of the run, for the test-macos result in $1. In a run
# that GitHub reports as abandoned, one shard passed and one got no runner.
shards() {
  case "$1" in
    *test-macos=failure) shard failure 11; shard success 12 ;;
    *test-macos=cancelled) shard cancelled 11; shard success 12 ;;
    *test-macos=abandoned) shard cancelled 0; shard success 12 ;;
    *test-macos=skipped) shard skipped 0 ;;
  esac
}

# history: the runs before this one, and a newer one of a fork's pull request that
# passed. The last run of check.yml that passed is 40, and none of main-macos.yml
# did. The newer of its two has a shard that got no runner, so the older, which
# ended LAST seconds ago, is the last one that ran them all. Without LAST no run
# did.
history() {
  printf '%s\n' "90 pull_request success f0f0f0" "50 workflow_dispatch null abc123" "41 workflow_dispatch failure e2e2e2" \
    "40 workflow_dispatch success d1d1d1" "39 workflow_dispatch success c0c0c0" > "$FAKE/runs-check.yml"
  printf '%s\n' "90 pull_request success f0f0f0" "50 schedule null abc123" "6 schedule cancelled b6b6b6" \
    "5 schedule failure a5a5a5" > "$FAKE/runs-main-macos.yml"
  { shard cancelled 0 60; shard success 12 60; } > "$FAKE/jobs-6"
  { shard failure 11 "${LAST:-0}"; shard success 12 "$((${LAST:-0} + 60))"; } > "$FAKE/jobs-5"
  [[ -n "${LAST:-}" ]] || shard cancelled 11 60 > "$FAKE/jobs-5"
}

# fresh: a GitHub whose bot opened one issue, with another title and 2 days ago.
fresh() {
  rm -rf "${SANDBOX:?}/fake"
  mkdir -p "$FAKE/comments"
  : > "$FAKE/issues"
  : > "$FAKE/calls"
  : > "$FAKE/asked"
  echo 7 > "$FAKE/next"
  echo "$SHA" > "$FAKE/head"
  add 3 open $((2 * DAY)) issue Something else
  history
}

# What happens on GitHub between two runs.
# add <number> <open|closed> <seconds ago> <issue|other|pull> <title>: the bot opened it.
add() { printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$1" "$2" "$((NOW - $3))" "$((NOW - $3))" "$4" "${*:5}" >> "$FAKE/issues"; }
# set_field <number> <field> <value>
set_field() {
  awk -F'\t' -v OFS='\t' -v n="$1" -v f="$2" -v v="$3" '$1 == n { $f = v } { print }' "$FAKE/issues" > "$FAKE/issues.new"
  mv "$FAKE/issues.new" "$FAKE/issues"
}
close() { set_field "$1" 2 closed; }
# age <number> <seconds>: the issue was created that long ago. Its last update
# stays a moment ago.
age() { set_field "$1" 3 "$((NOW - $2))"; }
# ran <workflow file> <run id> <conclusion> <sha>: a run of it on main ended.
ran() {
  echo "$2 workflow_dispatch $3 $4" | cat - "$FAKE/runs-$1" > "$FAKE/runs.new"
  mv "$FAKE/runs.new" "$FAKE/runs-$1"
}
# down <text>: every read whose path has the text fails from now on.
down() { echo "$*" > "$FAKE/down"; }
# set_head <sha>: main moved on to that commit.
set_head() { echo "$1" > "$FAKE/head"; }
# by_person <number>: a person, not the bot, wrote the comments on the issue.
by_person() {
  local comment
  for comment in "$FAKE/comments/$1"-*-bot; do mv "$comment" "${comment%-bot}-person"; done
}

# alert <RESULTS>: runs the alert for a run with these results of check.yml, or
# of main-macos.yml when they name its job.
alert() {
  local workflow=check.yml
  if [[ "$1" == *test-macos=* ]]; then workflow=main-macos.yml; fi
  RESULTS="$1" TESTS_WORKFLOW="$workflow" "$ALERT"
}

# run <step>...: starts from fresh. Runs the alert for each step that is a
# RESULTS, and any other step as one of the commands above. Prints the writes the
# alert made, and "exit <code>" for a run that failed, then the issues left open.
# SHARDS replaces the macOS shards of every run.
run() {
  fresh
  local step words
  for step in "$@"; do
    if [[ "$step" != select=* ]]; then
      read -ra words <<<"$step"
      "${words[@]}"
      continue
    fi
    printf '%s\n' "${SHARDS:-$(shards "$step")}" > "$FAKE/jobs-50"
    alert "$step" > "$FAKE/out" || echo "exit $?" >> "$FAKE/calls"
  done
  result
}
result() {
  tr '\n' ';' < "$FAKE/calls"
  echo "| open: $(awk -F'\t' '$2 == "open" && $1 != 3 { printf "%s ", $1 }' "$FAKE/issues")"
}
# titles: the issues the last run left open, by title.
titles() { awk -F'\t' '$2 == "open" && $1 != 3 { printf "%s;", $6 }' "$FAKE/issues"; }
text_has() { if grep -qF -- "$1" "$FAKE/text"; then echo yes; else echo no; fi; }
body_has() { if grep -qF -- "$1" "$FAKE/body-7"; then echo yes; else echo no; fi; }

check "a Linux failure opens an issue" "create 7;| open: 7 " "$(run "$LINUX")"
check "its title says that the tests fail" "Tests fail on main;" "$(titles)"
check "the issue names the failed job, and only that one" yes "$(text_has "abc123: test-ubuntu (failure). Run: ")"
check "the issue links the run" yes "$(text_has "$RUN_URL")"
check "the issue says that CI does not close it, and how the fix does" yes \
  "$(text_has "CI does not close this issue. The pull request that fixes the failure closes it, with \`Closes #N\`")"
check "and that a person closes it when no pull request fixes it, and why" yes \
  "$(text_has "If the work ends with no pull request that fixes it, close this issue by hand. While it stays open, the next failure only adds a comment here, and nobody starts to fix it.")"
check "a macOS failure opens an issue" "create 7;| open: 7 " "$(run "$MACOS")"
check "the issue names the job and its workflow" yes \
  "$(text_has "These jobs of main-macos.yml did not pass on main at abc123: test-macos (failure). Run: ")"
check "a macOS shard cut off after it started opens an issue" "create 7;| open: 7 " "$(run "select=success test-macos=cancelled")"
check "the issue says cancelled" yes "$(text_has "test-macos (cancelled)")"
for result in cancelled abandoned; do
  check "a Linux job GitHub reports as $result opens an issue" "create 7;| open: 7 " "$(run "select=success test-ubuntu=$result")"
done
check "a failed selection, which skips macOS, opens an issue" "create 7;| open: 7 " "$(run "select=failure test-macos=skipped")"
check "the issue names both jobs" yes "$(text_has "abc123: select (failure), test-macos (skipped). Run: ")"
check "a failure while the issue is open comments on it" "create 7;comment 7;comment 7;| open: 7 " \
  "$(run "$LINUX" "$LINUX" "$LINUX")"
check "the comment names the failed job and links the run" yes "$(text_has "abc123: test-ubuntu (failure). Run: $RUN_URL")"

# The range of commits: from the newest run of the same workflow that passed,
# wherever main is by now.
run "$LINUX" > /dev/null
check "the issue links the commits since the last run that passed, which is no fork's" yes \
  "$(text_has "Run: $RUN_URL. Changes since the last run that passed: https://github.com/o/r/compare/d1d1d1...abc123.")"
check "a failure after main has moved on opens an issue" "create 7;| open: 7 " "$(run "set_head def456" "$LINUX")"
check "and comments on an open one" "create 7;comment 7;| open: 7 " "$(run "$LINUX" "set_head def456" "$LINUX")"
check "the comment links the commits too" yes "$(text_has "https://github.com/o/r/compare/d1d1d1...abc123.")"
check "a newer run that passed silences an older failure" "| open: " "$(run "ran check.yml 60 success def456" "$LINUX")"
check "also while the issue is open" "create 7;| open: 7 " "$(run "$LINUX" "ran check.yml 60 success def456" "$LINUX")"
check "and the log links that run" yes "$(grep -qF "passed on main: https://example.invalid/run/60" "$FAKE/out" && echo yes || echo no)"
check "a newer run that failed does not" "create 7;| open: 7 " "$(run "ran check.yml 60 failure def456" "$LINUX")"
check "nor one of the other workflow that passed" "create 7;| open: 7 " "$(run "ran check.yml 60 success def456" "$MACOS")"
check "with no run that passed, the issue says so" yes "$(text_has "GitHub has no run of main-macos.yml on main that passed.")"
run "ran main-macos.yml 45 success d5d5d5" "$MACOS" > /dev/null
check "a macOS failure links the commits since the last run of main-macos.yml that passed" yes \
  "$(text_has "https://github.com/o/r/compare/d5d5d5...abc123.")"
run "ran check.yml 45 success abc123" "$LINUX" > /dev/null
check "when the same commit passed before, the issue says so and links that run" yes \
  "$(text_has "The same commit passed before: https://example.invalid/run/45.")"
check "and links no commits" no "$(text_has /compare/)"

# The two workflows share one issue, whose text links a failed run of each.
check "a macOS failure while the issue of Linux is open changes its text and comments, and changes the text once" \
  "create 7;edit 7;comment 7;comment 7;comment 7;| open: 7 " "$(run "$LINUX" "$MACOS" "$MACOS" "$LINUX")"
check "the text links the macOS run" yes "$(body_has "main-macos.yml did not pass on main either, at abc123. Run: $RUN_URL.")"
check "and keeps what it had" "yes yes" \
  "$(body_has "These jobs of check.yml did not pass on main at abc123: test-ubuntu (failure).") $(body_has "<!-- main-alert -->")"
check "the other way around too" "create 7;edit 7;comment 7;| open: 7 " "$(run "$MACOS" "$LINUX")"
check "a failed read of the text fails the alert, before its comment" "create 7;exit 1;| open: 7 " "$(run "$LINUX" "down issues/7" "$MACOS")"

# macOS shards that got no runner.
NO_RUNNER="select=success test-macos=abandoned"
NONE="$(shard cancelled 0; shard cancelled 0)"
LAST=$((2 * DAY))
check "one macOS shard with no runner opens nothing" "| open: " "$(run "$NO_RUNNER")"
check "no macOS shard with a runner opens nothing" "| open: " "$(SHARDS="$NONE" run "$NO_RUNNER")"
check "nor when GitHub reports the job as cancelled" "| open: " "$(SHARDS="$NONE" run "select=success test-macos=cancelled")"
LAST=$((3 * DAY - 600))
check "nor just under 3 days after every shard last ran" "| open: " "$(run "$NO_RUNNER")"
check "a run with no runner leaves an open issue open and silent" "create 7;| open: 7 " "$(run "$LINUX" "$NO_RUNNER")"
check "a macOS shard that failed beside one with no runner opens an issue" "create 7;| open: 7 " \
  "$(SHARDS="$(shard failure 11; shard cancelled 0)" run "$NO_RUNNER")"
check "a macOS shard cut off beside one with no runner opens an issue" "create 7;| open: 7 " \
  "$(SHARDS="$(shard cancelled 11; shard cancelled 0)" run "$NO_RUNNER")"
LAST=$((3 * DAY + 600))
check "more than 3 days after every shard last ran, it opens one issue" "create 7;comment 7;| open: 7 " "$(run "$NO_RUNNER" "$NO_RUNNER")"
check "a comment on an open issue does not say that CI held one back" no "$(text_has "CI did not open")"
run "$NO_RUNNER" > /dev/null
check "the issue says to close it by hand" yes \
  "$(text_has "CI does not close this issue. Close it by hand once the macOS tests have run again.")"
check "its title says that there is no runner, not that the tests fail" "No macOS runner for the tests on main;" "$(titles)"
check "the text says when they last ran and links that run" yes \
  "$(text_has "Every macOS shard last ran at ended-$LAST-ago: https://example.invalid/run/5.")"
check "the text counts the shards of this run with no runner" yes "$(text_has "had no runner for 1 macOS shard(s) either: $RUN_URL.")"
for r in "$LINUX" "$MACOS"; do
  check "a failure while it is open opens an issue of its own ($r)" "create 7;create 8;| open: 7 8 " "$(run "$NO_RUNNER" "age 7 $HOUR_AGO" "$r")"
  check "which has the title of a failure" "No macOS runner for the tests on main;Tests fail on main;" "$(titles)"
done
check "no runner while a failure is open opens one beside it" "create 7;create 8;comment 8;| open: 7 8 " \
  "$(run "$LINUX" "age 7 $HOUR_AGO" "$NO_RUNNER" "$NO_RUNNER")"
LAST=""
check "with no run that ran every shard, it opens an issue" "create 7;| open: 7 " "$(run "$NO_RUNNER")"
check "the issue says that it found none" yes "$(text_has "None of the newest 100 runs on main ran every macOS shard.")"
check "a macOS job that is skipped opens an issue" "create 7;| open: 7 " "$(run "select=success test-macos=skipped")"

LAST=$((3 * DAY + 600))
check "a pass leaves the open issues alone" "create 7;create 8;| open: 7 8 " \
  "$(run "$LINUX" "age 7 $HOUR_AGO" "$NO_RUNNER" "$PASS")"
check "a pass with no open issue does nothing" "| open: " "$(run "$PASS")"
check "a pass asks GitHub nothing" "" "$(cat "$FAKE/asked")"

# The limits: 1 issue an hour and 3 in 24 hours, unless the variables are set.
HOUR_TEXT="CI did not open the issue \"Tests fail on main\". It has opened 1 issue(s) in the last hour, and the limit is 1 (the repository variable \`CI_ISSUES_PER_HOUR\`)."
check "a second failure within the hour, after the issue was closed, opens none and says so on that issue" \
  "create 7;comment 7;| open: " "$(run "$LINUX" "close 7" "$LINUX")"
check "the comment names the issue held back, the limit, and the variable" yes "$(text_has "$HOUR_TEXT")"
check "the comment has the failure and its run" yes \
  "$(text_has "These jobs of check.yml did not pass on main at abc123: test-ubuntu (failure). Run: $RUN_URL. Changes since")"
check "the comment says when the issue opens" yes \
  "$(text_has "The next run on main that fails after the count is below the limit opens it.")"
check "a third failure does not repeat the comment" "create 7;comment 7;| open: " \
  "$(run "$LINUX" "close 7" "$LINUX" "$LINUX")"
check "but the log says it" yes "$(grep -q '^::notice::CI_ISSUES_PER_HOUR holds back the issue "Tests fail on main"' "$FAKE/out" && echo yes || echo no)"
check "a person's comment with the same text does not silence it" "create 7;comment 7;comment 7;| open: " \
  "$(run "$LINUX" "close 7" "$LINUX" "by_person 7" "$LINUX")"
check "an hour later the failure opens an issue" "create 7;comment 7;create 8;| open: 8 " \
  "$(run "$LINUX" "close 7" "$LINUX" "age 7 $HOUR_AGO" "$LINUX")"
check "an issue with another title counts, and gets the comment" "comment 4;| open: 4 " \
  "$(run "add 4 open 3000 issue Another title" "$LINUX")"
check "an open issue about the runner holds back the one about a failure" "create 7;comment 7;| open: 7 " \
  "$(run "$NO_RUNNER" "$LINUX")"
check "each title held back gets a comment of its own" "comment 4;comment 4;| open: " \
  "$(run "add 4 closed 3000 issue Another title" "$LINUX" "$NO_RUNNER" "$LINUX" "$NO_RUNNER")"
check "so does each of the two workflows, which share a title" "comment 4;comment 4;| open: " \
  "$(run "add 4 closed 3000 issue Another title" "$LINUX" "$MACOS" "$LINUX" "$MACOS")"
check "a pull request of the bot does not count" "create 7;| open: 7 " \
  "$(run "add 4 closed 3000 pull Another title" "$LINUX")"

check "an open issue that other CI opened does not count, and gets no comment" "create 7;comment 7;| open: 4 7 " \
  "$(ISSUES_PER_DAY=1 run "add 4 open 60 other A model is behind its code" "$LINUX" "$LINUX")"

TWO="add 4 closed 80000 issue A;add 5 closed $HOUR_AGO issue B"
DAY_TEXT="It has opened 3 issue(s) in the last 24 hours, and the limit is 3 (the repository variable \`CI_ISSUES_PER_DAY\`)."
check "a third issue in 24 hours opens" "create 7;| open: 7 " "$(run "${TWO%;*}" "${TWO#*;}" "$LINUX")"
check "a fourth does not, and the newest issue says so once" "comment 6;| open: " \
  "$(run "${TWO%;*}" "add 6 closed $HOUR_AGO issue C" "${TWO#*;}" "$LINUX" "$LINUX")"
check "the comment names the limit for 24 hours" yes "$(text_has "$DAY_TEXT")"
check "an issue opened more than 24 hours ago does not count, though updated since" "create 7;| open: 7 " \
  "$(run "${TWO%;*}" "${TWO#*;}" "add 6 closed 60 issue C" "age 6 $((DAY + 100))" "$LINUX")"
check "with both limits reached, one comment" "comment 6;| open: " \
  "$(run "${TWO%;*}" "${TWO#*;}" "add 6 closed 60 issue C" "$LINUX")"
check "which names the limit for 24 hours" yes "$(text_has "$DAY_TEXT")"
check "and not the one for an hour" no "$(text_has CI_ISSUES_PER_HOUR)"
check "reaching the second limit later gets a comment of its own" "comment 6;comment 6;| open: " \
  "$(run "${TWO%;*}" "add 6 closed 60 issue C" "$LINUX" "${TWO#*;}" "$LINUX")"

check "a higher limit per hour lets a second issue open" "create 7;create 8;comment 8;| open: " \
  "$(ISSUES_PER_HOUR=2 run "$LINUX" "close 7" "$LINUX" "close 8" "$LINUX")"
check "a lower limit per day holds on its own" "create 7;comment 7;| open: " \
  "$(ISSUES_PER_HOUR=9999 ISSUES_PER_DAY=1 run "$LINUX" "age 7 $HOUR_AGO" "close 7" "$LINUX")"
check "a higher limit per day leaves the one per hour" "comment 6;| open: " \
  "$(ISSUES_PER_DAY=9999 run "${TWO%;*}" "${TWO#*;}" "add 6 closed 60 issue C" "$LINUX")"
check "an empty limit, as check.yml passes one that is not set, is the default" \
  "create 7;comment 7;create 8;comment 8;create 9;comment 9;| open: " \
  "$(ISSUES_PER_HOUR="" ISSUES_PER_DAY="" run "$LINUX" "close 7" "$LINUX" "age 7 $HOUR_AGO" "$LINUX" \
    "close 8" "$LINUX" "age 8 $HOUR_AGO" "$LINUX" "close 9" "age 9 $HOUR_AGO" "$LINUX")"
check "an open issue gets its comments whatever the limits" "create 7;comment 7;| open: 7 " \
  "$(ISSUES_PER_DAY=1 run "$LINUX" "$LINUX")"

# A limit that is not a whole number from 1 to 9999 fails every run, before it
# asks GitHub anything.
for name in ISSUES_PER_HOUR ISSUES_PER_DAY; do
  for value in many 0 -1 1.5 " " "1 2" 10000; do
    for r in "$PASS" "$LINUX"; do
      fresh
      rc=0; env "$name=$value" RESULTS="$r" TESTS_WORKFLOW=check.yml "$ALERT" > /dev/null 2> "$FAKE/err" || rc=$?
      check "$name=\"$value\" fails the alert (${r#* })" "1 1 " \
        "$rc $(grep -cF "The repository variable CI_$name is \"$value\"." "$FAKE/err") $(cat "$FAKE/asked")"
    done
  done
done

# A failed read of the issues or of the comments fails the job, instead of
# opening a second issue or one too many.
for read in "issues?state=open" "issues?state=all" "/comments?" "runs?branch=main&status=success"; do
  fresh
  add 4 closed 60 issue Another title
  down "$read"
  rc=0; alert "$LINUX" > /dev/null 2>&1 || rc=$?
  check "a failed read of $read fails the alert" "1 | open: " "$rc $(result)"
done

# A failed read of the shards or of the history fails the job too.
for gone in jobs-50 runs-main-macos.yml jobs-6; do
  fresh
  shards "$NO_RUNNER" > "$FAKE/jobs-50"
  rm "$FAKE/$gone"
  rc=0; alert "$NO_RUNNER" > /dev/null 2>&1 || rc=$?
  check "a failed read of $gone fails the alert" "1 " "$rc $(tr '\n' ';' < "$FAKE/calls")"
done

# The other workflows. workflow <name> <job>=<conclusion>...: run RUN_ID of it
# ended on main, in its second attempt.
RUN_ID=9
workflow() {
  local job url="https://example.invalid/o/r/actions/runs/$RUN_ID/attempts/2"
  for job in "${@:2}"; do printf '%s\t%s\n' "${job#*=}" "${job%%=*}"; done > "$FAKE/jobs-$RUN_ID-2"
  RESULTS="" WORKFLOW="$1" RUN_URL="$url" "$ALERT" > "$FAKE/out" 2>&1 || echo "exit $?" >> "$FAKE/calls"
}
secrets() { workflow security "Workflow audit (zizmor)=success" "Secret scan (gitleaks)=failure"; }
deploy() { workflow "Deploy bot-network" "Test bot-network=failure" "Deploy bot-network=skipped"; }
desk() { workflow review-desk "Extension (review-desk)=cancelled"; }
# push <run id> <sha>: another push to main, whose runs the next steps report.
push() {
  RUN_ID="$1" RUN_URL="https://example.invalid/run/$1" SHA="$2"
  set_head "$SHA"
}
# reported <number>: the commit and the run that each comment on the issue names.
reported() { sed -n 's/^.* on main at \([^:]*\): .* Run: \([^ ]*\)\. .*$/\1 \2/p' "$FAKE/comments/$1"-*; }

check "a failed secret scan on main opens an issue" "create 7;| open: 7 " "$(run secrets)"
check "its title names the workflow" "The security workflow fails on main;" "$(titles)"
check "its text is the job, the run, and how to close it, and nothing else" \
  "These jobs did not pass on main at abc123: Secret scan (gitleaks) (failure). Run: https://example.invalid/o/r/actions/runs/9/attempts/2. CI does not close this issue. The pull request that fixes the failure closes it, with \`Closes #N\` in its description, where N is the number of this issue. Close it by hand when the fix needs no pull request.

<!-- main-alert -->" \
  "$(cat "$FAKE/text")"
check "a failed deploy opens an issue" "create 7;| open: 7 " "$(run deploy)"
check "its title names the workflow" "The Deploy bot-network workflow fails on main;" "$(titles)"
check "a skipped job is not named" yes "$(text_has "abc123: Test bot-network (failure). Run: ")"
check "a review-desk build that did not finish opens an issue" "create 7;| open: 7 " "$(run desk)"
check "its title names the workflow" "The review-desk workflow fails on main;" "$(titles)"
check "a run canceled before any job started opens an issue" "create 7;| open: 7 " "$(run "workflow review-desk")"
check "which says so" yes "$(text_has "abc123: none started. Run: ")"
check "a second failure comments on the open issue" "create 7;comment 7;| open: 7 " "$(run secrets secrets)"
check "a failure counts after main has moved on" "create 7;| open: 7 " "$(run "set_head def456" secrets)"
check "the limits count the issues of every workflow" "create 7;comment 7;comment 7;comment 7;| open: 7 " \
  "$(run "$LINUX" secrets deploy desk secrets)"
check "the comment names the issue held back" yes "$(text_has "CI did not open the issue \"The review-desk workflow fails on main\".")"
check "at a limit, the failed secret scan of each push gets a comment, and a repeat of one run does not" \
  "create 7;comment 7;comment 7;| open: 7 " \
  "$(run "$LINUX" "push 10 def456" secrets "push 11 fed789" secrets secrets)"
check "and each comment has the commit and the run of its own push" \
  "def456 https://example.invalid/o/r/actions/runs/10/attempts/2
fed789 https://example.invalid/o/r/actions/runs/11/attempts/2" "$(reported 7)"
check "but the failed tests of several pushes get one comment" "comment 4;| open: " \
  "$(run "add 4 closed 3000 issue Another title" "push 60 def456" "$LINUX" "push 61 fed789" "$LINUX")"
check "which has the commit and the run of the first" "def456 https://example.invalid/run/60" "$(reported 4)"
check "an issue of another workflow holds back the one about the tests" "create 7;comment 7;| open: 7 " "$(run secrets "$LINUX")"
check "after the hour each opens its own" "create 7;create 8;| open: 7 8 " "$(run "$LINUX" "age 7 $HOUR_AGO" secrets)"
check "a failed read of the jobs fails the alert" "exit 1;| open: " "$(run "down /attempts/" secrets)"

# The workflows that test main. The Bash 3.2 jobs run only in a pull request.
has() { if grep -qxF -- "$1" <<<"$job"; then echo yes; else echo no; fi; }
groups=""
for WF in "$ROOT/.github/workflows/check.yml" "$ROOT/.github/workflows/main-macos.yml"; do
  file="${WF##*/}"
  job="$(awk '/^  main-alert:/ { on = 1; print; next } on && /^  [a-z]/ { exit } on' "$WF")"
  jobs="select $(sed -n 's/^  \(test-[a-z0-9-]*\):$/\1/p' "$WF" | grep -vx test-bash32 | tr '\n' ' ' | sed 's/ $//')"
  want=""
  for j in $jobs; do want="$want $j=\${{ needs.$j.result }}"; done
  check "$file: the alert waits for every test job main runs" yes "$(has "    needs: [${jobs// /, }]")"
  check "$file: the alert gets the result of each" yes "$(has "          RESULTS:$want")"
  check "$file: the alert gets the name of the file" yes "$(has "          TESTS_WORKFLOW: $file")"
  check "$file: the alert runs whatever they did, on main only, so never for a pull request" yes \
    "$(has "    if: always() && github.ref == 'refs/heads/main'")"
  for name in ISSUES_PER_HOUR ISSUES_PER_DAY; do
    check "$file: the alert gets the repository variable CI_$name" yes "$(has "          $name: \${{ vars.CI_$name }}")"
  done
  # Two alerts at once would both count before either opens an issue. A group with
  # an expression in it could differ between two runs.
  group="$(sed -n 's/^      group: //p' <<<"$job")"
  groups="$groups$group;"
  check "$file: none cancels another" yes "$(has "      cancel-in-progress: false")"
  check "$file: nor takes the place of one that waits" yes "$(has "      queue: max")"
  check "$file: the alert runs this script" yes "$(has '        run: .github/scripts/main-alert.sh')"
  check "$file: the alert may read the runs" yes "$(grep -q '^      actions: read' <<<"$job" && echo yes || echo no)"
  check "$file: only the alert job may write issues" "1" "$(grep -c 'issues: write' "$WF" | tr -d ' ')"
done
check "every alert is in one concurrency group" yes \
  "$([[ -n "$group" && "$group" != *"{{"* && "$groups" == "$group;$group;" ]] && echo yes || echo no)"
prefix="$(sed -n 's/.*startswith("\([^"]*\)").*/\1/p' "$ALERT")"
check "the alert finds the macOS shards by the name main-macos.yml gives them" yes \
  "$(grep -qF "    name: $prefix \${{ matrix.shard }})" "$ROOT/.github/workflows/main-macos.yml" && echo yes || echo no)"

OTHERS="$ROOT/.github/workflows/main-alert.yml"
job="$(cat "$OTHERS")"
names=""
for file in "$ROOT/.github/workflows/security.yml" "$ROOT/.github/workflows/deploy-bot-network.yml" \
  "$ROOT/.github/workflows/review-desk.yml"; do
  names="${names:+$names, }$(sed -n 's/^name: //p' "$file")"
done
check "main-alert.yml waits for the three other workflows by their names" yes "$(has "    workflows: [$names]")"
check "on main only" yes "$(has "    branches: [main]")"
check "and never for a pull request or a pass" yes \
  "$(has "    if: github.event.workflow_run.event != 'pull_request' && github.event.workflow_run.conclusion != 'success'")"
check "it is in the concurrency group of the tests' alert" yes "$(has "      group: $group")"
check "and cancels none" yes "$(has "      cancel-in-progress: false")"
check "nor takes the place of one that waits" yes "$(has "      queue: max")"
check "it gives the script the name of the workflow" yes "$(has "          WORKFLOW: \${{ github.event.workflow_run.name }}")"
check "and the attempt that ended" yes \
  "$(has "          RUN_URL: \${{ github.event.workflow_run.html_url }}/attempts/\${{ github.event.workflow_run.run_attempt }}")"
for name in ISSUES_PER_HOUR ISSUES_PER_DAY; do
  check "and the repository variable CI_$name" yes "$(has "          $name: \${{ vars.CI_$name }}")"
done
check "it runs this script" yes "$(has '        run: .github/scripts/main-alert.sh')"

if [[ "$FAILURES" -gt 0 ]]; then
  echo "test-main-alert: $FAILURES failure(s)." >&2
  exit 1
fi
echo "test-main-alert: all passed."
