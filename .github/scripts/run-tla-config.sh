#!/usr/bin/env bash
set -euo pipefail

# Runs .agents/skills/<skill>/check.sh <config> for one job of
# .github/workflows/remote-run.yml, and exits with its code.
#
# GitHub ends a job at 6 hours, and a job it ends says nothing about how far TLC
# came. So this stops TLC itself before that, at LIMIT_MINUTES, and exits 124.
# check.sh prints a rule when it is done with it, which can take hours, so in
# between this prints TLC's newest progress line every PROGRESS_SECONDS.
#
#   .github/scripts/run-tla-config.sh <skill>/<config>

[[ $# -eq 1 && "$1" == */* ]] || { echo "usage: $0 <skill>/<config>" >&2; exit 2; }
LIMIT_SECONDS="${LIMIT_SECONDS:-$((${LIMIT_MINUTES:-345} * 60))}"
PROGRESS_SECONDS="${PROGRESS_SECONDS:-600}"
ROOT="$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)"
WORK="$(mktemp -d)"
CHECK="" WATCHER=""

# stop <process group>: ends all of it, java included. KILL, because nothing in
# it has anything to save.
stop() { [[ -z "$1" ]] || kill -KILL -- "-$1" 2>/dev/null || true; }
# Bash 3.2 reports each job that a signal ended on stderr, also from here.
trap 'exec 2>/dev/null; stop "$WATCHER"; stop "$CHECK"; rm -rf "$WORK" || true' EXIT
trap 'exit 130' INT TERM HUP

# progress: prints the newest progress line of the TLC run that wrote last.
progress() {
  local out line
  # check.sh writes TLC's output to <its own mktemp -d>/<name>.out.
  out="$(find "$WORK/tmp" -maxdepth 2 -name '*.out' -exec ls -t {} + | sed -n 1p)"
  [[ -n "$out" ]] || return 0
  line="$(grep -F 'Progress(' "$out" | tail -n 1 || true)"
  [[ -z "$line" ]] || echo "$(basename "$out" .out): $line"
}

# watch_over <process group>: prints the progress, and stops the group at the limit.
watch_over() {
  local left="$LIMIT_SECONDS"
  while [[ "$left" -gt "$PROGRESS_SECONDS" ]]; do
    sleep "$PROGRESS_SECONDS"
    left=$((left - PROGRESS_SECONDS))
    progress || true
  done
  sleep "$left"
  progress || true
  : > "$WORK/stopped"
  stop "$1"
}

mkdir "$WORK/tmp"
# With job control each background job is a process group of its own. macOS has
# no timeout command, and it would not end java with check.sh.
set -m
TMPDIR="$WORK/tmp" "$ROOT/.agents/skills/${1%%/*}/check.sh" "${1#*/}" < /dev/null &
CHECK=$!
watch_over "$CHECK" < /dev/null &
WATCHER=$!
set +m

rc=0
# bash reports a job that a signal ended on stderr.
wait "$CHECK" 2>/dev/null || rc=$?
# check.sh may have ended by itself just before the limit.
if [[ "$rc" -gt 128 && -e "$WORK/stopped" ]]; then
  echo "stopped after $((LIMIT_SECONDS / 60)) minutes; the rules named above are done"
  rc=124
fi
exit "$rc"
