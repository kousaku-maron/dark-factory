#!/usr/bin/env bash
set -euo pipefail

# Tests with real processes that ./dev/run-all.sh waits for its turn on this
# machine and always gives it back: two runs at once, runs and waiters that
# die, a program a test leaves behind, a test that hangs, a run inside a run,
# and a gate that is broken. orca/lib/tests/test_machine_gate.py tests what the
# gate decides at which load and time.
#
#   ./dev/test-run-queue.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/lib/system-bash.sh"
SANDBOX="$(mktemp -d)"
trap 'touch "$SANDBOX/go"; rm -rf "$SANDBOX"' EXIT
export HOME="$SANDBOX/home"
mkdir -p "$HOME"
# This test itself runs in CI and inside a run that has its turn.
unset DARK_FACTORY_GATE GITHUB_ACTIONS
export DARK_FACTORY_GATE_DIR="$SANDBOX/gate"
FAILURES=0

check() {
  if [[ "$2" == "$3" ]]; then
    echo "ok   - $1"
  else
    printf 'FAIL - %s\n  want: %s\n  got:  %s\n' "$1" "$2" "$3"
    FAILURES=$((FAILURES + 1))
  fi
}

# until_true <command>...: waits up to 60 seconds for the command to succeed.
until_true() {
  local i=0
  until "$@" 2>/dev/null; do
    i=$((i + 1))
    if [[ "$i" -gt 600 ]]; then
      echo "test-run-queue: gave up waiting for: $*" >&2
      return 1
    fi
    sleep 0.1
  done
}

gone() { ! kill -0 "$1" 2>/dev/null; }
has() { [[ "$(cat "$2" 2>/dev/null)" == *"$1"* ]]; }

# A sandbox repository whose dev/test-a.sh does what $DOES says. dev/test-b.sh
# runs after it.
REPO="$SANDBOX/repo"
mkdir -p "$REPO/dev/lib" "$REPO/orca/lib"
cp "$SCRIPT_DIR/run-all.sh" "$REPO/dev/"
cp "$SCRIPT_DIR/lib/repo-files.sh" "$REPO/dev/lib/"
GATE="$REPO/orca/lib/machine_gate.py"
cp "$SCRIPT_DIR/../orca/lib/machine_gate.py" "$GATE" # test-reads: orca/lib/machine_gate.py
printf '#!/bin/sh\n' > "$REPO/dev/check-repo.sh"
cat > "$REPO/dev/test-a.sh" <<'TEST'
#!/usr/bin/env bash
echo "runs $NAME"
echo "start $NAME" >> "$RAN"
case "${DOES:-}" in
  wait) while [[ ! -e "$GO" ]]; do sleep 0.1; done ;;
  # Until the other of two runs says that it waits.
  overlap) until grep -q "waited 0s" "$OUTS"/[ab].out; do sleep 0.1; done ;;
  fail) exit 1 ;;
  leave)
    sleep 300 > /dev/null 2>&1 &
    echo "$!" > "$LEFT"
    ;;
  hang)
    # One program in a session of its own that ignores SIGTERM, one it lost.
    python3 -c 'import os, signal, time
os.setsid()
signal.signal(signal.SIGTERM, signal.SIG_IGN)
open(os.environ["LEFT"], "w").write(str(os.getpid()))
time.sleep(300)' &
    (sleep 300 & echo "$!" > "$LEFT.lost")
    sleep 300
    ;;
  tidy)
    trap 'sleep 1; touch "$LEFT.tidy"' EXIT
    sleep 300
    ;;
  look) echo "LC_CTYPE: ${LC_CTYPE-not set}"; echo "fd three" >&3 ;;
  nest) DOES="" NAME=inner ./dev/run-all.sh ;;
esac
echo "end $NAME" >> "$RAN"
TEST
cat > "$REPO/dev/test-b.sh" <<'TEST'
#!/usr/bin/env bash
echo "$NAME" >> "$RAN.b"
TEST
chmod +x "$REPO"/dev/*.sh
export RAN="$SANDBOX/ran" GO="$SANDBOX/go" LEFT="$SANDBOX/left" OUTS="$SANDBOX"
# The limits of the gate are minutes, so some tests call it with shorter ones.
cat > "$REPO/quick.py" <<'QUICK'
import dataclasses, os, sys
sys.path.insert(0, "orca/lib")
import machine_gate as gate
sys.exit(gate.main(dataclasses.replace(gate.LIMITS, longest_run=float(os.environ["LONGEST"]), stop_grace=3)))
QUICK

# begin <name> <what the test does>: starts a run in the background, sets PID.
begin() {
  NAME="$1" DOES="$2" "$REPO/dev/run-all.sh" > "$SANDBOX/$1.out" 2>&1 &
  PID=$!
}
# begin_quick <name> <what the test does> <longest run>: the same with short limits.
begin_quick() {
  (cd "$REPO" && NAME="$1" DOES="$2" LONGEST="$3" exec python3 quick.py run ./dev/run-all.sh) > "$SANDBOX/$1.out" 2>&1 &
  PID=$!
}
fresh() { rm -rf "$DARK_FACTORY_GATE_DIR" "$RAN"* "$GO" "$LEFT"* "$SANDBOX"/*.out; }
report() { python3 "$GATE" report; }
locked() { grep -l . "$DARK_FACTORY_GATE_DIR"/running/* 2>/dev/null | grep -c . || true; }

begin a overlap; a=$PID
begin b overlap; b=$PID
rc=0; wait "$a" || rc=$?; wait "$b" || rc=$?
check "two runs at once both pass" 0 "$rc"
check "two runs at once take turns" "start end start end" "$(cut -d' ' -f1 "$RAN" | tr '\n' ' ' | sed 's/ $//')"
check "one of them says what it waits for" 1 "$(grep -h 'machine-gate: waited 0s: ' "$SANDBOX"/[ab].out | grep -c .)"
check "the log has both, and what the machine was like" "2 2" \
  "$(grep -c '"outcome": "passed"' "$DARK_FACTORY_GATE_DIR/log.jsonl") $(grep -cE '"load": \{"source": "(psi|loadavg)"' "$DARK_FACTORY_GATE_DIR/log.jsonl")"
check "no run keeps a lock file" 0 "$(locked)"

fresh
begin holder wait; holder=$PID
until_true has "start holder" "$RAN"
begin killed ""; killed=$PID
begin stopped ""; stopped=$PID
begin next ""; next=$PID
until_true has "waited 0s" "$SANDBOX/killed.out"
until_true has "waited 0s" "$SANDBOX/stopped.out"
until_true has "waited 0s" "$SANDBOX/next.out"
kill -KILL "$killed"
kill -TERM "$stopped"
rc=0; wait "$killed" 2>/dev/null || true; wait "$stopped" || rc=$?
check "SIGTERM ends a waiting run as it ends any program" 143 "$rc"
kill -KILL "$holder"
wait "$holder" 2>/dev/null || true
rc=0; wait "$next" || rc=$?
check "after kill -9 of the running one and of a waiting one the next one runs" "0 yes" "$rc $(has "end next" "$RAN" && echo yes)"
check "the runs that stopped waiting ran nothing" "start holder,start next,end next" "$(grep -v 'end holder' "$RAN" | paste -s -d, -)"
check "none of them leaves a lock file" 0 "$(locked)"
check "the report counts the runs without an end" yes "$(has "no end in the log 2, interrupted 1" <(report) && echo yes || echo no)"
check "the report suspects no lock" yes "$(has "may have kept after its run: 0" <(report) && echo yes || echo no)"
touch "$GO"
until_true has "stops before dev/test-b.sh" "$SANDBOX/holder.out"
check "the killed run starts no more tests" next "$(cat "$RAN.b")"

fresh
rc=0; NAME=a DOES=leave "$REPO/dev/run-all.sh" > "$SANDBOX/a.out" 2>&1 || rc=$?
rc2=0; NAME=b DOES="" "$REPO/dev/run-all.sh" > "$SANDBOX/b.out" 2>&1 || rc2=$?
check "a program that a test left behind goes on and holds no turn" "0 0 alive no" \
  "$rc $rc2 $(gone "$(cat "$LEFT")" && echo gone || echo alive) $(has "waited 0s" "$SANDBOX/b.out" && echo yes || echo no)"
kill "$(cat "$LEFT")"

fresh
rc=0; NAME=outer DOES=nest "$REPO/dev/run-all.sh" > "$SANDBOX/a.out" 2>&1 || rc=$?
check "a run inside a run takes no turn of its own" "0 start outer,start inner,end inner,end outer 1" \
  "$rc $(paste -s -d, "$RAN") $(grep -c '"event": "start"' "$DARK_FACTORY_GATE_DIR/log.jsonl")"
rc=0; NAME=a DOES=fail "$REPO/dev/run-all.sh" > "$SANDBOX/a.out" 2>&1 || rc=$?
check "a run that fails keeps its exit code" 1 "$rc"

# hang_is_gone: waits until all that the test "hang" started is gone. Only Linux
# tells which process the lost one came from.
hang_is_gone() {
  until_true gone "$(cat "$LEFT")"
  if [[ -d /proc/self ]]; then until_true gone "$(cat "$LEFT.lost")"; else kill "$(cat "$LEFT.lost")"; fi
}
fresh
begin_quick a hang 4
rc=0; wait "$PID" || rc=$?
check "a run that hangs ends with 124 and says so" "124 yes" "$rc $(has "stopped the command" "$SANDBOX/a.out" && echo yes)"
hang_is_gone
check "all that the hanging test started is gone, and so is its lock" 0 "$(locked)"
check "the report counts it" yes "$(has "exceptions: timeout 1" <(report) && echo yes || echo no)"

fresh
begin_quick a hang 300; a=$PID
until_true test -s "$LEFT.lost" -a -s "$LEFT"
kill -TERM "$a"
rc=0; wait "$a" || rc=$?
hang_is_gone
check "SIGTERM during the tests ends all of them and gives the turn back" "143 0" "$rc $(locked)"

# On Linux only, for the reason above.
if [[ -d /proc/self ]]; then
  fresh
  begin_quick a hang 300; a=$PID
  until_true test -s "$LEFT.lost" -a -s "$LEFT"
  kill -TERM "$(pgrep -P "$a")"
  rc=0; wait "$a" || rc=$?
  hang_is_gone
  check "when run-all.sh alone gets SIGTERM, its tests end too, and the log says interrupted" "143 yes" \
    "$rc $(has '"outcome": "interrupted"' "$DARK_FACTORY_GATE_DIR/log.jsonl" && echo yes)"
fi

fresh
begin_quick a tidy 300; a=$PID
until_true has "start a" "$RAN"
kill -TERM "$a"
wait "$a" 2>/dev/null || true
check "a test that is stopped cleans up after itself" yes "$([[ -e "$LEFT.tidy" ]] && echo yes || echo no)"

fresh
(unset LANG LC_ALL LC_CTYPE; NAME=a DOES=look "$REPO/dev/run-all.sh" > "$SANDBOX/a.out" 2>&1 3> "$SANDBOX/three") || true
check "the tests get the locale and the open files of the caller" "LC_CTYPE: not set fd three" \
  "$(grep LC_CTYPE: "$SANDBOX/a.out") $(cat "$SANDBOX/three")"

if [[ -e /dev/full ]]; then
  fresh
  echo "not a folder" > "$DARK_FACTORY_GATE_DIR"
  rc=0; NAME=a DOES="" "$REPO/dev/run-all.sh" > /dev/null 2> /dev/full || rc=$?
  check "a warning nobody can read stops nothing" "0 start a,end a" "$rc $(paste -s -d, "$RAN")"
fi

# broken <what is broken>: the tests run all the same, and pass and fail as ever.
broken() {
  local rc=0 rc2=0
  : > "$RAN"
  NAME=a DOES="" "$REPO/dev/run-all.sh" > "$SANDBOX/a.out" 2>&1 || rc=$?
  NAME=b DOES=fail "$REPO/dev/run-all.sh" > "$SANDBOX/b.out" 2>&1 || rc2=$?
  check "with $1 the tests run once, and pass and fail as ever" "0 1 start a,end a,start b" "$rc $rc2 $(paste -s -d, "$RAN")"
}
fresh
echo "not a folder" > "$DARK_FACTORY_GATE_DIR"
broken "a file in place of the gate's folder"
check "the run warns" yes "$(has "machine-gate: gate-failed" "$SANDBOX/a.out" && echo yes || echo no)"
fresh
mkdir -p "$DARK_FACTORY_GATE_DIR/gate.lock"
broken "a gate.lock that cannot be opened"
check "the log says so" yes "$(has "gate-failed 2" <(report) && echo yes || echo no)"
fresh
mkdir "$SANDBOX/no-python"
printf '#!/bin/sh\nexit 127\n' > "$SANDBOX/no-python/python3"
chmod +x "$SANDBOX/no-python/python3"
with_python="$PATH"
PATH="$SANDBOX/no-python:$PATH"
broken "no python3"
PATH="$with_python"
check "the run warns, and the log says so" "yes yes" \
  "$(has "does not start" "$SANDBOX/a.out" && echo yes) $(has "gate-does-not-start 2" <(report) && echo yes)"

fresh
"$REPO/dev/run-all.sh" --list > /dev/null
"$REPO/dev/run-all.sh" --cost > /dev/null
"$REPO/dev/run-all.sh" --plan 1/2 > /dev/null
rc=0; "$REPO/dev/run-all.sh" dev/test-missing.sh > /dev/null 2>&1 || rc=$?
check "what runs no test asks for no turn" "2 no" "$rc $([[ -e "$DARK_FACTORY_GATE_DIR" ]] && echo yes || echo no)"
NAME=a DARK_FACTORY_GATE=off "$REPO/dev/run-all.sh" > /dev/null
NAME=a GITHUB_ACTIONS=true "$REPO/dev/run-all.sh" > /dev/null
check "DARK_FACTORY_GATE=off and CI skip the gate" "no 2" "$([[ -e "$DARK_FACTORY_GATE_DIR" ]] && echo yes || echo no) $(grep -c end "$RAN")"
NAME=a "$REPO/dev/run-all.sh" --shard 1/1 > "$SANDBOX/a.out" 2>&1
NAME=b "$REPO/dev/run-all.sh" --parallel > "$SANDBOX/b.out" 2>&1
check "--shard and --parallel keep their mode" "yes yes" \
  "$(has "shard 1/1 passed" "$SANDBOX/a.out" && echo yes) $(has "[dev/test-a.sh] runs b" "$SANDBOX/b.out" && echo yes)"

if [[ "$FAILURES" -gt 0 ]]; then
  echo "test-run-queue: $FAILURES failure(s)." >&2
  exit 1
fi
echo "test-run-queue: all passed."
