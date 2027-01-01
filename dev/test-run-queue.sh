#!/usr/bin/env bash
set -euo pipefail

# Tests with real processes that ./dev/run-all.sh, and a test that is started
# directly, take a turn on this machine and always give it back: two runs at
# once, runs and waiters that die, a program a test leaves behind, a test that
# hangs, a run inside a run, tests that cost little, and a gate that is broken.
# A test that is started directly waits for its turn. run-all.sh does not: when
# the machine is busy, it runs nothing and says how to run the tests on GitHub.
# orca/lib/tests/test_machine_gate.py tests what the gate decides at which load
# and time.
#
#   ./dev/test-run-queue.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/lib/system-bash.sh"
SANDBOX="$(mktemp -d)"
trap 'touch "$SANDBOX/go"; rm -rf "$SANDBOX"' EXIT
export HOME="$SANDBOX/home"
mkdir -p "$HOME"
# This test itself runs in CI and inside a run that has its turn.
unset DARK_FACTORY_GATE GITHUB_ACTIONS DARK_FACTORY_BLOOD
export DARK_FACTORY_GATE_DIR="$SANDBOX/gate" DARK_FACTORY_GATE_PROC="$SANDBOX/proc"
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

# machine <CPU> <memory>: makes up how busy this machine is, in percent of the
# time in which something waits for them.
machine() {
  mkdir -p "$DARK_FACTORY_GATE_PROC/pressure"
  echo "some avg10=$1.00 avg60=0.00 avg300=0.00 total=0" > "$DARK_FACTORY_GATE_PROC/pressure/cpu"
  echo "some avg10=$2.00 avg60=0.00 avg300=0.00 total=0" > "$DARK_FACTORY_GATE_PROC/pressure/memory"
}
machine 0 0

gone() { ! kill -0 "$1" 2>/dev/null; }
has() { [[ "$(cat "$2" 2>/dev/null)" == *"$1"* ]]; }

# A sandbox repository. HEAVY does what $DOES says and has the name of a test
# that costs much. LIGHT_TEST costs little and runs after it.
REPO="$SANDBOX/repo"
HEAVY=dev/test-check-repo.sh LIGHT_TEST=dev/test-z.sh
mkdir -p "$REPO/dev/lib" "$REPO/dev/bin" "$REPO/orca/lib" "$REPO/orca/automations/harvest/tests"
cp "$SCRIPT_DIR/run-all.sh" "$REPO/dev/"
cp "$SCRIPT_DIR/lib/repo-files.sh" "$SCRIPT_DIR/lib/take-turn.sh" "$SCRIPT_DIR/lib/system-bash.sh" \
  "$SCRIPT_DIR/lib/start_now.py" "$REPO/dev/lib/"
cp "$SCRIPT_DIR/bin/bash" "$REPO/dev/bin/"
GATE="$REPO/orca/lib/machine_gate.py"
cp "$SCRIPT_DIR/../orca/lib/machine_gate.py" "$GATE" # test-reads: orca/lib/machine_gate.py
cp "$SCRIPT_DIR/../orca/lib/gate_report.py" "$REPO/orca/lib/" # test-reads: orca/lib/gate_report.py
printf '#!/bin/sh\n' > "$REPO/dev/check-repo.sh"
cat > "$REPO/$HEAVY" <<'TEST'
#!/usr/bin/env bash
SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/lib/system-bash.sh"
echo "runs $NAME"
echo "start $NAME" >> "$RAN"
case "${DOES:-}" in
  wait) while [[ ! -e "$GO" ]]; do sleep 0.1; done ;;
  # Until the other of two runs says that it waits, but not for ever when it does not.
  overlap) for _ in $(seq 600); do ! grep -q "waited 0s" "$OUTS"/[ab].out || break; sleep 0.1; done ;;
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
    trap 'exit 143' TERM
    sleep 300
    ;;
  look) echo "LC_CTYPE: ${LC_CTYPE-not set}"; echo "fd three" >&3 ;;
  look-all)
    printf 'args:'; printf ' <%s>' "$@"
    echo " stdin: $(cat) part: ${TEST_PART:-} in: ${PWD##*/}"
    exit 7
    ;;
  nest) DOES="" NAME=inner ./dev/run-all.sh ;;
  nest-test) DOES="" NAME=inner ./dev/test-check-repo.sh ;;
esac
echo "end $NAME" >> "$RAN"
TEST
cat > "$REPO/$LIGHT_TEST" <<'TEST'
#!/usr/bin/env bash
SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/lib/system-bash.sh"
echo "$NAME" >> "$RAN.light"
TEST
sed 's|/lib/system-bash|/../../../../dev&|' "$REPO/$LIGHT_TEST" > "$REPO/orca/automations/harvest/tests/test-harvest.sh"
chmod +x "$REPO"/dev/*.sh "$REPO/orca/automations/harvest/tests/test-harvest.sh"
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
# begin_test <name> <what the test does>: the same for the test alone.
begin_test() {
  NAME="$1" DOES="$2" "$REPO/$HEAVY" > "$SANDBOX/$1.out" 2>&1 &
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

begin_test a overlap; a=$PID
begin_test b overlap; b=$PID
rc=0; wait "$a" || rc=$?; wait "$b" || rc=$?
check "two tests started directly at once both pass" 0 "$rc"
check "two tests started directly at once take turns" "start end start end" "$(cut -d' ' -f1 "$RAN" | tr '\n' ' ' | sed 's/ $//')"
check "one of them says what it waits for" 1 "$(grep -h 'machine-gate: waited 0s: ' "$SANDBOX"/[ab].out | grep -c .)"
check "the log has both, and what the machine was like" "2 2" \
  "$(grep -c '"outcome": "passed"' "$DARK_FACTORY_GATE_DIR/log.jsonl") $(grep -c '"load": {"source": "psi"' "$DARK_FACTORY_GATE_DIR/log.jsonl")"
check "no run keeps a lock file" 0 "$(locked)"

fresh
begin holder wait; holder=$PID
until_true has "start holder" "$RAN"
begin_test killed ""; killed=$PID
begin_test stopped ""; stopped=$PID
begin_test next ""; next=$PID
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
check "after kill -9 of the running run-all.sh and of a waiting test the next one runs" "0 yes" "$rc $(has "end next" "$RAN" && echo yes)"
check "the runs that stopped waiting ran nothing" "start holder,start next,end next" "$(grep -v 'end holder' "$RAN" | paste -s -d, -)"
check "none of them leaves a lock file" 0 "$(locked)"
check "the report counts the runs without an end" yes "$(has "no end in the log 2, interrupted 1" <(report) && echo yes || echo no)"
check "the report suspects no lock" yes "$(has "may have kept after its run: 0" <(report) && echo yes || echo no)"
touch "$GO"
until_true has "stops before $LIGHT_TEST" "$SANDBOX/holder.out"
check "the killed run starts no more tests" no "$([[ -e "$RAN.light" ]] && echo yes || echo no)"

fresh
begin holder wait; holder=$PID
until_true has "start holder" "$RAN"
NAME=direct "$REPO/$LIGHT_TEST" > "$SANDBOX/a.out" 2>&1
NAME=run-all "$REPO/dev/run-all.sh" --parallel "$LIGHT_TEST" > "$SANDBOX/b.out" 2>&1
(cd "$REPO/orca/automations/harvest/tests" && NAME=part TEST_PART=2/16 ./test-harvest.sh) >> "$SANDBOX/a.out" 2>&1
check "tests that cost little, and a small part of one that costs much, start while another run goes on" \
  "direct run-all part 1 0" "$(paste -s -d' ' "$RAN.light") $(grep -c '"event": "wait"' "$DARK_FACTORY_GATE_DIR/log.jsonl") $(grep -c machine-gate "$SANDBOX/a.out" "$SANDBOX/b.out" | cut -d: -f2 | sort -u)"
(cd "$REPO/orca/automations/harvest/tests" && NAME=whole exec ./test-harvest.sh) > "$SANDBOX/whole.out" 2>&1 & whole=$!
until_true has "waited 0s" "$SANDBOX/whole.out"
kill -TERM "$whole"
wait "$whole" || true
check "the whole of it, started in its own folder, waits" no "$(has whole "$RAN.light" && echo yes || echo no)"
kill -KILL "$holder"
wait "$holder" 2>/dev/null || true
touch "$GO"
until_true has "stops before" "$SANDBOX/holder.out"

fresh
begin_test holder wait; holder=$PID
until_true has "start holder" "$RAN"
kill -KILL "$holder"
wait "$holder" 2>/dev/null || true
rc=0; NAME=next DOES="" "$REPO/$HEAVY" > "$SANDBOX/next.out" 2>&1 || rc=$?
check "after kill -9 of a test that was started directly the next one starts at once" "0 yes no" \
  "$rc $(has "end next" "$RAN" && echo yes) $(has "waited" "$SANDBOX/next.out" && echo yes || echo no)"
touch "$GO"
until_true has "end holder" "$RAN"

fresh
begin_test holder wait; holder=$PID
until_true has "start holder" "$RAN"
begin_test one ""; until_true has "waited 0s" "$SANDBOX/one.out"
begin_test two ""; until_true has "waited 0s" "$SANDBOX/two.out"
begin_test three ""; until_true has "waited 0s" "$SANDBOX/three.out"
touch "$GO"
until_true has "end one" "$RAN" && until_true has "end two" "$RAN" && until_true has "end three" "$RAN"
check "runs start in the order they came" "holder one two three" "$(sed -n 's/^start //p' "$RAN" | paste -s -d' ' -)"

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
fresh
rc=0; (cd "$REPO" && NAME=outer DOES=nest-test "$HEAVY") > "$SANDBOX/a.out" 2>&1 || rc=$?
check "a test started by a test takes no turn of its own" "0 start outer,start inner,end inner,end outer 1" \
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
rm "$LEFT.tidy" "$RAN"
NAME=a DOES=tidy python3 -c 'import os, sys; os.setsid(); os.execv(sys.argv[1], sys.argv[1:])' "$REPO/$HEAVY" > "$SANDBOX/a.out" 2>&1 & a=$!
until_true has "start a" "$RAN"
kill -TERM -- "-$a"
rc=0; wait "$a" || rc=$?
check "a signal for a whole process group, as timeout sends it, does not cut the cleanup of a test short" "143 yes" \
  "$rc $([[ -e "$LEFT.tidy" ]] && echo yes || echo no)"

fresh
(unset LANG LC_ALL LC_CTYPE; NAME=a DOES=look "$REPO/dev/run-all.sh" > "$SANDBOX/a.out" 2>&1 3> "$SANDBOX/three") || true
check "the tests get the locale and the open files of the caller" "LC_CTYPE: not set fd three" \
  "$(grep LC_CTYPE: "$SANDBOX/a.out") $(cat "$SANDBOX/three")"
for ctype in "" C; do
  (
    unset LANG LC_ALL LC_CTYPE
    if [[ -n "$ctype" ]]; then export LC_CTYPE="$ctype"; fi
    NAME=a DOES=look "$REPO/$HEAVY" 2>/dev/null 3> "$SANDBOX/three"
  ) > "$SANDBOX/a.out"
  check "so does a test started directly, with LC_CTYPE=$ctype" "runs a LC_CTYPE: ${ctype:-not set} fd three" \
    "$(paste -s -d' ' "$SANDBOX/a.out") $(cat "$SANDBOX/three")"
done
for gate in "" off; do
  rc=0
  (cd "$REPO/orca" && echo input | DARK_FACTORY_GATE="$gate" TEST_PART=3/4 NAME=a DOES=look-all "../$HEAVY" "one  two" '*' "") > "$SANDBOX/a.out" 2>/dev/null || rc=$?
  check "it keeps its arguments, stdin, TEST_PART, folder, and exit code, and prints nothing more (gate: ${gate:-on})" \
    "7 runs a args: <one  two> <*> <> stdin: input part: 3/4 in: orca" "$rc $(paste -s -d' ' "$SANDBOX/a.out")"
done

fresh
rc=0
(mkdir "$SANDBOX/gone" && cd "$SANDBOX/gone" && rmdir "$SANDBOX/gone" && NAME=a DOES="" exec "$REPO/$HEAVY") > "$SANDBOX/a.out" 2>&1 || rc=$?
check "a test started in a deleted folder runs" "0 start a,end a" "$rc $(paste -s -d, "$RAN")"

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
  : > "$RAN"
  rc=0 rc2=0
  NAME=a DOES="" "$REPO/$HEAVY" > "$SANDBOX/c.out" 2>&1 || rc=$?
  NAME=b DOES=fail "$REPO/$HEAVY" > "$SANDBOX/c.out" 2>&1 || rc2=$?
  check "and so do tests started directly" "0 1 start a,end a,start b" "$rc $rc2 $(paste -s -d, "$RAN")"
}
fresh
echo "not a folder" > "$DARK_FACTORY_GATE_DIR"
broken "a file in place of the gate's folder"
check "the run warns" yes "$(has "machine-gate: gate-failed" "$SANDBOX/a.out" && echo yes || echo no)"
fresh
mkdir -p "$DARK_FACTORY_GATE_DIR/gate.lock"
broken "a gate.lock that cannot be opened"
check "the log says so" yes "$(has "gate-failed 4" <(report) && echo yes || echo no)"
fresh
mkdir "$SANDBOX/no-python"
printf '#!/bin/sh\nexit 127\n' > "$SANDBOX/no-python/python3"
chmod +x "$SANDBOX/no-python/python3"
with_python="$PATH"
PATH="$SANDBOX/no-python:$PATH"
broken "no python3"
NAME=a DOES="" "$REPO/$HEAVY" 2> /dev/null > "$SANDBOX/c.out"
check "the warning is not in the output of the test" "runs a" "$(cat "$SANDBOX/c.out")"
PATH="$with_python"
check "the run warns, and the log says so" "yes yes" \
  "$(has "does not start" "$SANDBOX/a.out" && echo yes) $(has "gate-does-not-start 5" <(report) && echo yes)"

fresh
"$REPO/dev/run-all.sh" --list > /dev/null
"$REPO/dev/run-all.sh" --cost > /dev/null
"$REPO/dev/run-all.sh" --plan 1/2 > /dev/null
rc=0; "$REPO/dev/run-all.sh" dev/test-missing.sh > /dev/null 2>&1 || rc=$?
check "what runs no test asks for no turn" "2 no" "$rc $([[ -e "$DARK_FACTORY_GATE_DIR" ]] && echo yes || echo no)"
NAME=a DARK_FACTORY_GATE=off "$REPO/dev/run-all.sh" > /dev/null
NAME=a GITHUB_ACTIONS=true "$REPO/dev/run-all.sh" > /dev/null
NAME=a DARK_FACTORY_GATE=off "$REPO/$HEAVY" > /dev/null
NAME=a GITHUB_ACTIONS=true "$REPO/$HEAVY" > /dev/null
check "DARK_FACTORY_GATE=off and CI skip the gate" "no 4" "$([[ -e "$DARK_FACTORY_GATE_DIR" ]] && echo yes || echo no) $(grep -c end "$RAN")"
NAME=a "$REPO/dev/run-all.sh" --shard 1/1 > "$SANDBOX/a.out" 2>&1
NAME=b "$REPO/dev/run-all.sh" --parallel > "$SANDBOX/b.out" 2>&1
check "--shard and --parallel keep their mode" "yes yes" \
  "$(has "shard 1/1 passed" "$SANDBOX/a.out" && echo yes) $(has "[$HEAVY] runs b" "$SANDBOX/b.out" && echo yes)"

# turns <command>...: prints how many turns the command took.
turns() {
  fresh
  NAME=a DOES="" "$@" > /dev/null 2>&1 || true
  grep -c '"event": "start"' "$DARK_FACTORY_GATE_DIR/log.jsonl" 2>/dev/null || true
}
check "--shard, --parallel, and a costly part take one turn each" "1 1 1" \
  "$(turns "$REPO/dev/run-all.sh" --shard 1/1) $(turns "$REPO/dev/run-all.sh" --parallel) $(TEST_PART=1/4 turns "$REPO/$HEAVY")"
# The tests of dark-factory do most of their work only where Blood is installed.
mkdir -p "$REPO/apps/dark-factory/tests" "$SANDBOX/with-blood/.blood/toolchains"
for t in test-stuck test-dark-factory test-github-read test-visit test-server; do
  sed 's|/lib/system-bash|/../../../dev&|' "$REPO/$LIGHT_TEST" > "$REPO/apps/dark-factory/tests/$t.sh"
  chmod +x "$REPO/apps/dark-factory/tests/$t.sh"
  check "$t.sh takes a turn with Blood, and none without it" "1 1 " \
    "$(HOME="$SANDBOX/with-blood" turns "$REPO/apps/dark-factory/tests/$t.sh") $(DARK_FACTORY_BLOOD=/blood turns "$REPO/apps/dark-factory/tests/$t.sh") $(turns "$REPO/apps/dark-factory/tests/$t.sh")"
done
# --changed takes its turn for what dev/select-tests.sh picks.
printf '#!/bin/sh\nprintf "%%s\\tbecause\\n" $PICK\n' > "$REPO/dev/select-tests.sh"
i=0 many=""
while [[ "$i" -lt 11 ]]; do
  i=$((i + 1)) many="$many dev/test-y$i.sh"
  printf '#!/bin/sh\n' > "$REPO/dev/test-y$i.sh"
done
chmod +x "$REPO"/dev/*.sh
check "--changed takes a turn for a costly test, and none for one that costs little" "1 " \
  "$(PICK="$HEAVY" turns "$REPO/dev/run-all.sh" --changed) $(PICK="$LIGHT_TEST" turns "$REPO/dev/run-all.sh" --changed)"
# shellcheck disable=SC2086 # the names hold no spaces
check "tests that each cost little take a turn when they cost much together" "1 " \
  "$(turns "$REPO/dev/run-all.sh" $many) $(turns "$REPO/dev/run-all.sh" ${many% dev/test-y11.sh})"

# From here on, run-all.sh on a busy machine.

# refuses <why> <when> <argument of run-all.sh>...: run-all.sh ends at once with
# 75, says why, runs no test, and leaves the queue and what runs as they were.
refuses() {
  local why="$1" when="$2" rc=0 before after began="$SECONDS"
  shift 2
  before="$(cat "$RAN" 2>/dev/null) $(queue)"
  NAME=refused DOES="" PICK="$HEAVY" "$REPO/dev/run-all.sh" "$@" > "$SANDBOX/refused.out" 2>&1 || rc=$?
  after="$(cat "$RAN" 2>/dev/null) $(queue)"
  check "run-all.sh${1:+ $*} $when is refused at once and changes nothing" "75 at once unchanged $why" \
    "$rc $([[ $((SECONDS - began)) -lt 30 ]] && ! has waited "$SANDBOX/refused.out" && echo at once) $([[ "$before" == "$after" && ! -e "$RAN.light" ]] && echo unchanged) $(sed -n 's/^machine-gate: does not start: \([^.]*\)\. Running: .*/\1/p' "$SANDBOX/refused.out")"
}
queue() { ls "$DARK_FACTORY_GATE_DIR"/waiting/* "$DARK_FACTORY_GATE_DIR"/running/* 2>/dev/null || true; }

fresh
begin_test holder wait; holder=$PID
until_true has "start holder" "$RAN"
refuses "another run goes on" "beside another run"
check "it says which run goes on, and not how to start all the same" "yes no" \
  "$(grep -qE 'Running: [^ ]+ for [0-9]+s\. CPU pressure 0%, memory pressure 0%\.$' "$SANDBOX/refused.out" && echo yes) $(has DARK_FACTORY_GATE "$SANDBOX/refused.out" && echo yes || echo no)"
refuses "another run goes on" "beside another run" --changed
refuses "another run goes on" "beside another run" --parallel
refuses "another run goes on" "beside another run" --shard 1/1
begin_test next ""; next=$PID
until_true has "waited 0s" "$SANDBOX/next.out"
# It stops as it is, first in the queue, so that nothing runs and one waits.
kill -STOP "$next"
touch "$GO"
rc=0; wait "$holder" || rc=$?
refuses "another run is first in the queue" "while another one only waits"
kill -CONT "$next"
rc2=0; wait "$next" || rc2=$?
check "the run that went on and the one that waited pass undisturbed" "0 0 start holder,end holder,start next,end next" \
  "$rc $rc2 $(paste -s -d, "$RAN")"
check "the report counts what was refused" yes "$(has "refused 5" <(report) && echo yes || echo no)"

fresh
begin a wait; a=$PID
begin b wait; b=$PID
until_true grep -q "No test ran" "$SANDBOX/a.out" "$SANDBOX/b.out"
touch "$GO"
rc=0; wait "$a" || rc=$?
rc2=0; wait "$b" || rc2=$?
check "of two run-all.sh at once one runs and the other is refused" "0 75 1" \
  "$(printf '%s\n' "$rc" "$rc2" | sort -n | paste -s -d' ' -) $(grep -c '^end' "$RAN")"

fresh
NAME=a DOES=wait python3 -c 'import os, sys; os.setsid(); os.execv(sys.argv[1], sys.argv[1:])' "$REPO/dev/run-all.sh" > "$SANDBOX/a.out" 2>&1 & a=$!
until_true has "start a" "$RAN"
kill -TERM -- "-$a"
rc=0; wait "$a" || rc=$?
check "SIGTERM ends a run-all.sh that runs as it ends any program" "143 0" "$rc $(locked)"

fresh
machine 90 0
refuses "the machine is busy" "with a busy CPU and no other run"
refuses "the machine is busy" "with a busy CPU and no other run" --changed
if [[ -e /dev/full ]]; then
  rc=0; NAME=a DOES="" "$REPO/dev/run-all.sh" > /dev/null 2> /dev/full || rc=$?
  check "it is refused when nobody can read why, too" "75 no" "$rc $([[ -e "$RAN" ]] && echo yes || echo no)"
fi
machine 0 20
refuses "the machine is busy" "with short memory and no other run"
machine 90 20
rc=0; NAME=light "$REPO/dev/run-all.sh" --parallel "$LIGHT_TEST" > "$SANDBOX/a.out" 2>&1 || rc=$?
check "tests that cost little start on a busy machine" "0 light" "$rc $(cat "$RAN.light")"
rc=0; NAME=off DOES="" DARK_FACTORY_GATE=off "$REPO/dev/run-all.sh" > "$SANDBOX/a.out" 2>&1 || rc=$?
rc2=0; NAME=ci DOES="" GITHUB_ACTIONS=true "$REPO/dev/run-all.sh" > "$SANDBOX/a.out" 2>&1 || rc2=$?
check "DARK_FACTORY_GATE=off and CI run the tests on a busy machine" "0 0 end off,end ci" "$rc $rc2 $(grep '^end' "$RAN" | paste -s -d, -)"
rm "$RAN"
begin_test holder wait; holder=$PID
until_true has "start holder" "$RAN"
begin_test next ""; next=$PID
until_true has "waited 0s" "$SANDBOX/next.out"
touch "$GO"
rc=0; wait "$holder" || rc=$?
rc2=0; wait "$next" || rc2=$?
check "a test that is started directly starts on a busy machine where nothing runs, and waits beside another" \
  "0 0 no start holder,end holder,start next,end next" \
  "$rc $rc2 $(has waited "$SANDBOX/holder.out" && echo yes || echo no) $(paste -s -d, "$RAN")"

# What the one who started it reads.
machine 90 0
stuck=apps/dark-factory/tests/test-stuck.sh
sed 's/^echo.*/BLOOD=nowhere/' "$REPO/$stuck" > "$SANDBOX/with-line"
cat "$SANDBOX/with-line" > "$REPO/$stuck"
# advised <argument of run-all.sh>...: prints the commands the text names.
advised() {
  PICK="$HEAVY" "$REPO/dev/run-all.sh" "$@" 2>&1 > /dev/null | sed -n 's/^  \(2\. \)\{0,1\}\(\.\/.*\)/\2/p' | paste -s -d, -
}
check "it names the command for the same tests on GitHub" \
  "./dev/remote-run.sh tests --changed|./dev/remote-run.sh tests $HEAVY $LIGHT_TEST|./dev/remote-run.sh tests $HEAVY" \
  "$(advised --changed)|$(advised --parallel "$LIGHT_TEST" "$HEAVY")|$(advised --shard 2/2 "$HEAVY" "$LIGHT_TEST")"
# shellcheck disable=SC2016 # the text has these words
check "for every test it names the list, and the one that needs Blood for this machine" \
  './dev/remote-run.sh tests $(./dev/run-all.sh --list),'"./$stuck" "$(advised)"
check "so it does for a choice with that test" "./dev/remote-run.sh tests $HEAVY $stuck,./$stuck" "$(advised "$stuck" "$HEAVY")"
NAME=a "$REPO/dev/run-all.sh" "$HEAVY" > "$SANDBOX/a.out" 2>&1 || true
NAME=a "$REPO/dev/run-all.sh" "$HEAVY" "$stuck" > "$SANDBOX/b.out" 2>&1 || true
check "it says that no test ran, what 75 means, and that all is public, and speaks of Blood only when it matters" "yes yes yes no yes" \
  "$(has "No test ran" "$SANDBOX/a.out" && echo yes) $(has "neither passed nor failed" "$SANDBOX/a.out" && echo yes) $(has "public" "$SANDBOX/a.out" && echo yes) $(has Blood "$SANDBOX/a.out" && echo yes || echo no) $(has Blood "$SANDBOX/b.out" && echo yes)"

if [[ "$FAILURES" -gt 0 ]]; then
  echo "test-run-queue: $FAILURES failure(s)." >&2
  exit 1
fi
echo "test-run-queue: all passed."
