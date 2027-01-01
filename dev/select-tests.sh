#!/usr/bin/env bash
set -euo pipefail

# Decides which entry points a change needs, for the test jobs in
# .github/workflows/check.yml and main-macos.yml, and for run-all.sh --changed. It
# prints GitHub step outputs: the entry points each kind of job runs, and the
# shards its jobs split them into, as run-all.sh --shard takes them:
#
#   ubuntu_tests=<entry points>
#   ubuntu_shards=["1/<n>",...]
#   macos_tests=<entry points, or nothing when macOS does not run>
#   macos_shards=["1/<n>",...], or [] when macOS does not run
#   bash32_tests=<entry points, or nothing when the Bash 3.2 jobs do not run>
#   bash32_shards=["1/<n>",...], or [] when the Bash 3.2 jobs do not run
#
#   ./dev/select-tests.sh --event <event>  # CI: pull_request reads the diff
#   ./dev/select-tests.sh --changed        # reads changed paths on stdin
#   ./dev/select-tests.sh --branch         # local: this branch against origin/main
#
# --branch reads what the branch changes since it left origin/main, with
# uncommitted and untracked files. It does not fetch. Without a commit shared
# with origin/main it picks every entry point.
#
# With --why after any of these, it prints one "<entry point><TAB><reason>"
# line for each entry point ubuntu runs.
#
# With --ubuntu-shard <k> after any of these, it prints what the k-th of the
# UBUNTU_MAX ubuntu jobs runs, so those jobs start without waiting for a
# select job:
#
#   shard=<k>/<n>, or nothing when the selection needs fewer than k shards
#   tests=<the ubuntu entry points>
#   needs=<what the job fetches before the tests, as needs_of names it>
#
#   ./dev/select-tests.sh --needs <k>/<n> <entry point>...
#
# prints that needs= line for a shard of any kind of job.
#
# A pull_request run checks out the merge commit, so HEAD^1..HEAD is what the
# pull request changes, and --changed reads a pull request's paths too. Any
# other event selects every entry point for ubuntu, which check.yml runs, and for
# macOS, which main-macos.yml runs. A pull request whose diff cannot be read runs
# every entry point on ubuntu and in the Bash 3.2 jobs.
#
# A pull request runs dev/check-repo.sh and the tests of the components its
# files belong to or that use its files (scope_of, and dev/lib/test-users.awk),
# and never runs macOS. When a file needs a check under the Bash 3.2 that macOS
# ships, the Bash 3.2 jobs run the same tests in a bash:3.2 container on ubuntu:
# for a shell script outside orca/, a file of a component users run on macOS, a
# file of dev/ or .github/ that a test uses, or a file scope_of does not place.
# Neither macOS nor the Bash 3.2 jobs run the tests under orca/, whose bots
# run only on Linux. The Bash 3.2 jobs skip those of apps/bot-network/ too:
# they start workerd, which has no build for the container's musl libc.
#
# Each kind of job gets one shard per BUDGET of cost (run-all.sh --cost), at
# most MAX shards and no more than the parts to run: a shard of
# ubuntu-latest's four CPUs takes about 15s for its budget. An account runs
# at most five macOS jobs at once, and with four shards macOS jobs waited for
# a runner until their 15-minute limit, so macOS gets two.
UBUNTU_BUDGET=60 UBUNTU_MAX=10
MACOS_BUDGET=60 MACOS_MAX=2
BASH32_BUDGET=60 BASH32_MAX=3

# scope_of <path>: prints "linux", or "bash32" for a change the Bash 3.2 jobs
# check too, then the prefixes of the entry points it runs: "all" for every one,
# "users" for those dev/lib/test-users.awk finds, or none when no entry point
# but dev/check-repo.sh, which always runs, reads the file.
scope_of() {
  case "$1" in
    # The jobs run every test through these.
    dev/run-all.sh | .github/workflows/check.yml | .github/scripts/run-bash32.sh | .github/scripts/install-shellcheck.sh)
      echo bash32 all
      ;;
    # People run the pictures' script by hand, and GitHub reads dependabot.yml.
    dev/flow-picture.mjs | dev/flow-picture/* | .github/dependabot.yml) echo linux ;;
    dev/automation-template/*) echo bash32 users ;;
    # dev/test-marketplace.sh checks how every plugin and skill is listed.
    plugins/*/*.md) echo linux "$(echo "$1" | cut -d/ -f1-2)/tests/" dev/test-marketplace.sh ;;
    plugins/mstack/*) echo bash32 plugins/mstack/tests/ dev/test-marketplace.sh ;;
    README.md | README.ja.md | */README.md | */README.ja.md | orca/* | apps/*/assets/*) echo linux users ;;
    # A project skill named <bot>-<what> models that bot, and its tests read it.
    # The add-formal-verification-oracle test checks the skill files it cites.
    .agents/skills/* | .claude/skills/*)
      echo linux plugins/mstack/tests/test-add-formal-verification-oracle.sh \
        "$(bot_tests_of_skill "$(echo "$1" | cut -d/ -f3)")"
      ;;
    # dev/test-check-repo.sh rewrites a line of it.
    apps/pstack-out-of-tree/scripts/lib/cleanliness.sh) echo bash32 apps/pstack-out-of-tree/tests/ dev/test-check-repo.sh ;;
    apps/pstack-out-of-tree/*.md) echo linux apps/pstack-out-of-tree/tests/ ;;
    apps/pstack-out-of-tree/*) echo bash32 apps/pstack-out-of-tree/tests/ ;;
    .claude-plugin/marketplace.json) echo linux dev/test-marketplace.sh ;;
    # .github/workflows/review-desk.yml builds and tests it.
    apps/vscode-extension-review-desk/*) echo linux ;;
    # dev/test-auto-merge.sh checks that it lists the relay's files that
    # auto-merge-gate.sh passes.
    apps/bot-network/scripts/deploy.ts) echo linux apps/bot-network/tests/ dev/test-auto-merge.sh ;;
    apps/bot-network/*) echo linux apps/bot-network/tests/ ;;
    # dev/test-release-dark-factory.sh tests the script that reads it.
    apps/dark-factory/VERSION) echo linux apps/dark-factory/tests/ dev/test-release-dark-factory.sh ;;
    apps/dark-factory/*) echo linux apps/dark-factory/tests/ ;;
    *.md | .agents/capture/*) echo linux ;;
    dev/* | .github/*) echo bash32 users ;;
    *) echo bash32 all ;;
  esac
}

# bot_tests_of_skill <skill>: prints orca/automations/<bot>/tests/ for the bot
# whose name is <skill> or begins it before a "-", or nothing.
bot_tests_of_skill() {
  local dir bot
  for dir in orca/automations/*/tests; do
    bot="${dir#orca/automations/}"
    bot="${bot%/tests}"
    if [[ "$1" == "$bot" || "$1" == "$bot"-* ]]; then echo "$dir/"; fi
  done
}

# needs_of <entry point>: prints what CI fetches for it in a step of its own, so
# that a failed download fails that step and not the tests:
#
#   node shellcheck        programs that the entry point runs
#   gitleaks tla2tools bot-network
#                          what the entry point downloads itself when it is not
#                          there, as on a developer's machine
#
# check.yml has a "Fetch" step for each, and main-macos.yml for each that macOS
# needs. A new component gets Node, and a new test that needs something else gets
# a line here. Blood has none: the shards depend on whether it is there, so
# check.yml installs it in every shard or in none, before it asks for this list.
needs_of() {
  case "$1" in
    dev/check-repo.sh | dev/test-check-repo.sh | orca/automations/tests/test-new-automation.sh) echo shellcheck ;;
    dev/test-scan-secrets.sh) echo gitleaks ;;
    orca/automations/harvest/tests/*) echo tla2tools ;;
    apps/bot-network/tests/*) echo node bot-network ;;
    dev/test-marketplace.sh) echo node ;;
    # Bash, Python, and Blood.
    dev/* | apps/dark-factory/tests/* | orca/automations/*/tests/* | orca/lib/tests/*) ;;
    *) echo node ;;
  esac
}

# needs <k>/<n> <entry point>...: prints the needs= line of that shard.
needs() {
  local plan t tool list=""
  plan="$(./dev/run-all.sh --plan "$@")" || return 1
  while read -r t _; do
    for tool in $(needs_of "$t"); do
      [[ " $list " == *" $tool "* ]] || list="$list${list:+ }$tool"
    done
  done <<<"$plan"
  echo "needs=$list"
}

usage() {
  echo "usage: $0 (--event <event> | --changed | --branch) [--ubuntu-shard <k> | --why]" >&2
  echo "       $0 --needs <k>/<n> <entry point>..." >&2
  exit 2
}

ubuntu_shard="" why=""
if [[ $# -ge 2 && "${*: -2:1}" == --ubuntu-shard ]]; then
  ubuntu_shard="${*: -1}"
  [[ "$ubuntu_shard" =~ ^[1-9][0-9]*$ ]] || usage
  set -- "${@:1:$(($# - 2))}"
elif [[ $# -ge 2 && "${*: -1}" == --why ]]; then
  why=1
  set -- "${@:1:$(($# - 1))}"
fi

cd "$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)"
if [[ "${1:-}" == --needs ]]; then
  [[ $# -ge 3 && -z "$ubuntu_shard$why" ]] || usage
  needs "${@:2}"
  exit 0
fi
. dev/lib/repo-files.sh

# PICKS: one line "<prefix><TAB><reason>" per prefix of the entry points to
# run, where "all" is a prefix of every entry point.
PICKS=""

# pick <reason> <prefix>...: adds the prefixes PICKS does not have yet.
pick() {
  local reason="$1" prefix
  shift
  for prefix in "$@"; do
    [[ $'\n'"$PICKS" == *$'\n'"$prefix"$'\t'* ]] || PICKS="$PICKS$prefix"$'\t'"$reason"$'\n'
  done
}

# macos: every entry point but orca/'s runs on macOS. bash32: the selection
# runs in the Bash 3.2 jobs too, without the entry points they skip. The diffs
# take --no-renames to list both names of a rename.
changed="" macos="" bash32=""
case "${1:-}" in
  --event)
    [[ $# -eq 2 ]] || usage
    if [[ "$2" != pull_request ]]; then
      macos=1
      pick "a $2 run takes every entry point" all
    elif ! changed=$(git -c core.quotePath=false diff --name-only --no-renames HEAD^1 HEAD); then
      bash32=1
      pick "the pull request's diff cannot be read" all
    fi
    ;;
  --changed)
    [[ $# -eq 1 ]] || usage
    changed=$(cat)
    ;;
  --branch)
    [[ $# -eq 1 ]] || usage
    if base=$(git merge-base origin/main HEAD 2>/dev/null); then
      changed=$(
        set -e
        git -c core.quotePath=false diff --name-only --no-renames "$base"
        git -c core.quotePath=false ls-files --others --exclude-standard
      )
    else
      bash32=1
      echo "select-tests: no commit shared with origin/main, so every entry point runs. Run git fetch origin main." >&2
      pick "no commit shared with origin/main" all
    fi
    ;;
  *) usage ;;
esac

find_users=""
while IFS= read -r path; do
  [[ -n "$path" ]] || continue
  scope="$(scope_of "$path") "
  if [[ "$scope" == *" users "* ]]; then
    find_users="$find_users$path"$'\n'
  else
    # shellcheck disable=SC2086 # prefixes hold no spaces
    pick "changed $path" ${scope#* }
  fi
  # The gate's test and the oracle skill's check that the files they look up are
  # here, and dev/test-check-repo.sh changes files it names in a copy.
  if [[ ! -e "$path" && ! -L "$path" ]]; then
    pick "deleted $path" dev/test-auto-merge.sh
    if [[ "$path" == orca/* ]]; then pick "deleted $path" plugins/mstack/tests/test-add-formal-verification-oracle.sh; fi
    if grep -qF -- "${path##*/}" dev/test-check-repo.sh; then pick "deleted $path" dev/test-check-repo.sh; fi
  fi
  if [[ "$scope" == bash32* ]] || { [[ "$path" != orca/* ]] && is_shell_file "$path"; }; then bash32=1; fi
done <<EOF
$changed
EOF

if [[ -n "$find_users" ]]; then
  users_picks="$({ printf '%s\n' "$find_users"; repo_files; } | LC_ALL=C awk -f dev/lib/test-users.awk)"
  while IFS=$'\t' read -r prefix reason; do
    [[ -z "$prefix" ]] || pick "$reason" "$prefix"
  done <<EOF
$users_picks
EOF
fi

tests="" macos_all="" bash32_all="" reasons=""
while IFS= read -r t; do
  picked=""
  # Both read every file, the second one to find what makes this pick too much.
  if [[ "$t" == dev/check-repo.sh || "$t" == dev/test-selection-size.sh ]]; then picked="it always runs"; fi
  while [[ -z "$picked" ]] && IFS=$'\t' read -r prefix reason; do
    if [[ -n "$prefix" ]] && [[ "$prefix" == all || "$t" == "$prefix"* ]]; then picked="$reason"; fi
  done <<<"$PICKS"
  [[ -n "$picked" ]] || continue
  reasons="$reasons$t"$'\t'"$picked"$'\n'
  tests="${tests:+$tests }$t"
  [[ "$t" != orca/* ]] || continue
  macos_all="${macos_all:+$macos_all }$t"
  [[ "$t" == apps/bot-network/* ]] || bash32_all="${bash32_all:+$bash32_all }$t"
done <<EOF
$(./dev/run-all.sh --list)
EOF

if [[ -n "$why" ]]; then
  printf '%s' "$reasons"
  exit 0
fi

# shards <budget> <max> [<entry point>...]: prints the JSON list of shards.
shards() {
  local budget="$1" max="$2" cost parts n k list=""
  shift 2
  if [[ $# -eq 0 ]]; then
    echo "[]"
    return
  fi
  cost="$(./dev/run-all.sh --cost "$@")" || return 1
  read -r cost parts <<<"$cost"
  n=$(((cost + budget - 1) / budget))
  if [[ "$n" -gt "$max" ]]; then n="$max"; fi
  if [[ "$n" -gt "$parts" ]]; then n="$parts"; fi
  if [[ "$n" -lt 1 ]]; then n=1; fi
  k=1
  while [[ "$k" -le "$n" ]]; do
    list="$list${list:+,}\"$k/$n\""
    k=$((k + 1))
  done
  echo "[$list]"
}

mac_tests="" bash32_tests=""
[[ -z "$macos" ]] || mac_tests="$macos_all"
[[ -z "$bash32" ]] || bash32_tests="$bash32_all"
# Each list is taken before it is printed, so a failed cost fails the run.
# shellcheck disable=SC2086 # entry points hold no spaces
ubuntu_shards="$(shards "$UBUNTU_BUDGET" "$UBUNTU_MAX" $tests)"
# shellcheck disable=SC2086 # entry points hold no spaces
macos_shards="$(shards "$MACOS_BUDGET" "$MACOS_MAX" $mac_tests)"
# shellcheck disable=SC2086 # entry points hold no spaces
bash32_shards="$(shards "$BASH32_BUDGET" "$BASH32_MAX" $bash32_tests)"
if [[ -n "$ubuntu_shard" ]]; then
  shard="$(grep -o "\"$ubuntu_shard/[0-9]*\"" <<<"$ubuntu_shards" | tr -d '"' || true)"
  needs="needs="
  # shellcheck disable=SC2086 # entry points hold no spaces
  if [[ -n "$shard" ]]; then needs="$(needs "$shard" $tests)"; fi
  echo "shard=$shard"
  echo "tests=$tests"
  echo "$needs"
  exit 0
fi
echo "ubuntu_tests=$tests"
echo "ubuntu_shards=$ubuntu_shards"
echo "macos_tests=$mac_tests"
echo "macos_shards=$macos_shards"
echo "bash32_tests=$bash32_tests"
echo "bash32_shards=$bash32_shards"
