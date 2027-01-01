#!/usr/bin/env bash
set -euo pipefail

# Runs dev/check-repo.sh and every test entry point, locally and in CI, and
# fails when any of them fails: dev/test-*.sh for the whole repository and
# <component>/tests/test-*.sh for each component. A new test-*.sh in either
# place runs here without an edit.
#
#   ./dev/run-all.sh --changed          # what this branch needs, several at once
#   ./dev/run-all.sh                    # every entry point, one at a time
#   ./dev/run-all.sh --parallel         # every entry point, several at once
#   ./dev/run-all.sh --shard <k>/<n>    # the k-th of n shards, its parts at once
#   ./dev/run-all.sh --plan <k>/<n>     # prints the parts of that shard, runs none
#   ./dev/run-all.sh --cost             # prints the cost and the parts, runs none
#   ./dev/run-all.sh --list             # prints entry points, runs none
#   ./dev/run-all.sh [<mode>] <entry point>...  # only the entry points named
#
# --changed runs the entry points dev/select-tests.sh --branch picks, the same
# choice CI makes for a pull request, prints the reason for each, and takes no
# entry points. It and --parallel run one entry point per two CPUs at once,
# because many entry points start a process per CPU themselves.
#
# CI splits the entry points dev/select-tests.sh picks into shards, one job
# each, and runs --shard in every job. An entry point that cost_of in
# dev/lib/take-turn.sh splits into parts runs once per part with
# TEST_PART=<i>/<parts>, and each part goes to a shard on its own. Each test
# works in its own mktemp -d, so the parts share no files.
#
# Tests that together cost more than LIGHT in dev/lib/take-turn.sh start only
# when no other run goes on or waits on this machine and its CPU and memory have
# room. Otherwise this ends at once and says how to run them on GitHub. A
# test-*.sh that is started directly waits for its turn instead.
#
# Exit codes:
#   0    everything passed
#   1    a test failed
#   2    wrong arguments
#   75   no test ran, because this machine is busy: neither passed nor failed
#   124  stopped after the 90 minutes that dev/lib/take-turn.sh allows

usage() {
  echo "usage: $0 [--changed | --parallel | --shard <k>/<n> | --plan <k>/<n> | --cost | --list] [<entry point>...]" >&2
  exit 2
}

ARGS=("$@")
mode="" shard="" only=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --changed | --parallel | --cost | --list)
      [[ -z "$mode" ]] || usage
      mode="${1#--}"
      shift
      ;;
    --shard | --plan)
      [[ -z "$mode" && $# -ge 2 && "$2" =~ ^[1-9][0-9]*/[1-9][0-9]*$ ]] || usage
      mode="${1#--}" shard="$2"
      shift 2
      [[ "${shard%/*}" -le "${shard#*/}" ]] || usage
      ;;
    -*) usage ;;
    *)
      only="$only $1 "
      shift
      ;;
  esac
done
[[ "$mode" != changed || -z "$only" ]] || usage

cd "$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)"
. dev/lib/take-turn.sh

# turn_lost: whether the gate this run came from is gone, as after kill -9.
# Its turn is free then, so this run must start no more tests.
turn_lost() {
  [[ "${DARK_FACTORY_GATE:-}" =~ ^([0-9]+)\. ]] || return 1
  ! kill -0 "${BASH_REMATCH[1]}" 2>/dev/null
}

if [[ "$mode" == changed ]]; then
  picked="$(./dev/select-tests.sh --branch --why)"
  while IFS=$'\t' read -r t reason; do only="$only $t "; done <<<"$picked"
fi

. dev/lib/repo-files.sh
ALL=$(echo dev/check-repo.sh; repo_files | grep -E "$TEST_ENTRY_RE")
for t in $only; do
  # A here-string, not a pipe: grep -q stops reading at the first match, and
  # under pipefail the writer's SIGPIPE would fail the check.
  if ! grep -qxF "$t" <<<"$ALL"; then
    echo "run-all: '$t' is not a test entry point. ./dev/run-all.sh --list prints them." >&2
    exit 2
  fi
done
ENTRIES=()
while IFS= read -r t; do
  if [[ -z "$only" || "$only" == *" $t "* ]]; then ENTRIES+=("$t"); fi
done <<EOF
$ALL
EOF

if [[ "$mode" == list ]]; then
  printf '%s\n' "${ENTRIES[@]}"
  exit 0
fi

# units split|whole: prints one line "<cost> <entry point> <part>" per part,
# the costliest first, where <part> is <i>/<parts>, or "-" for an entry point
# that does not split. With "whole" none splits.
units() {
  local t cost parts i
  for t in "${ENTRIES[@]}"; do
    read -r cost parts <<<"$(cost_of "$t")"
    if [[ "$1" == whole || "$parts" -eq 1 ]]; then
      echo "$cost $t -"
    else
      i=1
      while [[ "$i" -le "$parts" ]]; do
        echo "$(cost_of_part "$t" "$i/$parts") $t $i/$parts"
        i=$((i + 1))
      done
    fi
  done | LC_ALL=C sort -k1,1nr -k2,2 -k3,3
}

if [[ "$mode" == cost ]]; then
  units split | awk '{ cost += $1; n++ } END { print cost + 0, n + 0 }'
  exit 0
fi

# start_or_refuse <unit lines>: returns when this run may run these units now. It
# can be a new process then, which has read the arguments again. Otherwise it
# prints the advice and ends this run with 75.
start_or_refuse() {
  take_turn "$(awk '{ cost += $1 } END { print cost + 0 }' <<<"$1")" "$(advice "$1")" ./dev/run-all.sh ${ARGS[@]+"${ARGS[@]}"}
}

# advice <unit lines>: prints what to do when these units do not run here. It is
# for whoever started this run, often an AI that reads nothing else.
advice() {
  local names tests t
  names="$(awk '!seen[$2]++ { print $2 }' <<<"$1")"
  if [[ "$mode" == changed ]]; then
    tests=--changed
  elif [[ -z "$only" && "$mode" != shard ]]; then
    # shellcheck disable=SC2016 # for the shell of the reader
    tests='$(./dev/run-all.sh --list)'
  else
    tests="$(paste -s -d' ' - <<<"$names")"
  fi
  echo "No test ran. Exit code 75 means that they neither passed nor failed."
  echo "Do not wait and do not try again on this machine. Run them on GitHub:"
  echo "  1. Commit, and push the branch. This repository is public, so what you push, the run, and its logs are public."
  echo "  2. ./dev/remote-run.sh tests $tests"
  # A test that needs Blood has a line that sets where it is.
  # shellcheck disable=SC2086 # the names hold no spaces
  names="$(grep -l '^BLOOD=' $names || true)"
  [[ -n "$names" ]] || return 0
  echo "GitHub does not have the compiler Blood, so these tests skip some or all of their work there."
  echo "Run them here too, one after another. Each waits for its turn by itself:"
  for t in $names; do echo "  ./$t"; done
}

# run_units <jobs> <unit lines>: runs every unit, at most <jobs> at once, in
# the order of the lines. Prefixes each line of output with
# [<entry point> <part>] as it comes, and fails if any unit failed.
run_units() {
  local jobs="$1" lines="$2" status cost t part i=0 failed=""
  status="$(mktemp -d)"
  # Background workers ignore Ctrl-C, but claim nothing once <status> is gone.
  trap 'rm -rf "$status"; exit 130' INT TERM
  while [[ "$i" -lt "$jobs" ]]; do
    i=$((i + 1))
    work "$status" <<<"$lines" &
  done
  wait
  i=0
  while read -r cost t part; do
    i=$((i + 1))
    [[ "$(cat "$status/$i" 2>/dev/null)" == 0 ]] || failed="$failed$(label "$t" "$part"), "
  done <<<"$lines"
  rm -rf "$status"
  if [[ -n "$failed" ]]; then
    echo "run-all: failed: ${failed%, } (${SECONDS}s)" >&2
    return 1
  fi
}

# work <status dir>: one worker of run_units. Runs each unit on stdin that no
# other worker has claimed, and writes its exit code to <status dir>/<line>.
work() {
  local status="$1" cost t part i=0
  while read -r cost t part; do
    i=$((i + 1))
    ! turn_lost || return 0
    # Not mkdir: with the mkdir of uutils (Ubuntu's), two workers can both succeed.
    (set -C; : > "$status/$i.claim") 2>/dev/null || continue
    {
      rc=0
      if [[ "$part" == - ]]; then "./$t" 2>&1 || rc=$?; else TEST_PART="$part" "./$t" 2>&1 || rc=$?; fi
      echo "$rc" > "$status/$i"
    } < /dev/null | awk -v p="[$(label "$t" "$part")] " '{ print p $0; fflush() }'
  done
}

# label <entry point> <part>
label() {
  if [[ "$2" == - ]]; then echo "$1"; else echo "$1 $2"; fi
}

if [[ "$mode" == parallel || "$mode" == changed ]]; then
  start_or_refuse "$(units whole)"
  if [[ "$mode" == changed ]]; then
    echo "run-all: this branch needs:"
    while IFS=$'\t' read -r t reason; do echo "  $t: $reason"; done <<<"$picked"
  fi
  cpus="$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 2)"
  jobs=$((cpus / 2))
  if [[ "$jobs" -lt 1 ]]; then jobs=1; fi
  run_units "$jobs" "$(units whole)"
  echo "run-all: all ${#ENTRIES[@]} passed in ${SECONDS}s."
  exit 0
fi

if [[ "$mode" == shard || "$mode" == plan ]]; then
  # Longest processing time first: each unit, costliest first, goes to the
  # shard with the least cost so far, the lowest numbered on a tie.
  k="${shard%/*}" n="${shard#*/}"
  LOAD=()
  j=1
  while [[ "$j" -le "$n" ]]; do LOAD[j]=0; j=$((j + 1)); done
  MINE=""
  while read -r cost t part; do
    [[ -n "$t" ]] || continue
    best=1 j=2
    while [[ "$j" -le "$n" ]]; do
      if [[ "${LOAD[j]}" -lt "${LOAD[best]}" ]]; then best="$j"; fi
      j=$((j + 1))
    done
    LOAD[best]=$((LOAD[best] + cost))
    if [[ "$best" -eq "$k" ]]; then MINE="$MINE$cost $t $part"$'\n'; fi
  done <<EOF
$(units split)
EOF
  if [[ "$mode" == plan ]]; then
    printf '%s' "$MINE" | cut -d' ' -f2-
    exit 0
  fi
  if [[ -z "$MINE" ]]; then
    echo "run-all: shard $shard has nothing to run."
    exit 0
  fi
  start_or_refuse "$MINE"
  run_units "$(grep -c . <<<"$MINE")" "${MINE%$'\n'}"
  echo "run-all: shard $shard passed in ${SECONDS}s."
  exit 0
fi

start_or_refuse "$(units whole)"
failed=""
for t in "${ENTRIES[@]}"; do
  if turn_lost; then
    echo "run-all: stops before $t, because the process that held its turn is gone." >&2
    exit 1
  fi
  echo "== $t"
  "./$t" || failed="$failed $t"
done
if [[ -n "$failed" ]]; then
  echo "run-all: failed:$failed (${SECONDS}s)" >&2
  exit 1
fi
echo "run-all: all ${#ENTRIES[@]} passed in ${SECONDS}s."
