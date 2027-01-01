#!/usr/bin/env bash
set -euo pipefail

# Tests dev/remote-run.sh and what a remote run consists of, plan-remote-run.sh,
# run-tla-config.sh, and .github/workflows/remote-run.yml, in a scratch
# repository whose origin is a local bare one, against a fake gh that plays
# GitHub: it takes a start, runs the jobs of that run with the scripts of the
# scratch repository, and keeps the jobs and the logs under the run's id.
#
#   ./dev/test-remote-run.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/lib/system-bash.sh"
ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)"
SANDBOX="$(mktemp -d)"
trap 'rm -rf "$SANDBOX"' EXIT
export HOME="$SANDBOX/home"
mkdir -p "$HOME" "$SANDBOX/bin"
export GIT_CONFIG_NOSYSTEM=1 GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.com \
  GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.com
FAILURES=0

check() {
  if [[ "$2" == "$3" ]]; then
    echo "ok   - $1"
  else
    printf 'FAIL - %s\n  want: %s\n  got:  %s\n' "$1" "$2" "$3"
    FAILURES=$((FAILURES + 1))
  fi
}

# The scratch repository: this one's scripts, and made-up tests and TLA+ skills.
export SCRATCH="$SANDBOX/repo" ORIGIN="$SANDBOX/origin.git"
mkdir -p "$SCRATCH/dev/lib" "$SCRATCH/.github/scripts"
cp "$ROOT/.gitignore" "$SCRATCH/"
cp "$ROOT/dev/remote-run.sh" "$ROOT/dev/run-all.sh" "$ROOT/dev/select-tests.sh" "$SCRATCH/dev/"
cp "$ROOT/dev/lib/repo-files.sh" "$ROOT/dev/lib/take-turn.sh" "$ROOT/dev/lib/test-users.awk" "$SCRATCH/dev/lib/"
cp "$ROOT/.github/scripts/plan-remote-run.sh" "$ROOT/.github/scripts/run-tla-config.sh" "$SCRATCH/.github/scripts/"
script() {
  mkdir -p "$(dirname "$SCRATCH/$1")"
  { echo '#!/usr/bin/env bash'; cat; } > "$SCRATCH/$1"
  chmod +x "$SCRATCH/$1"
}
script dev/check-repo.sh <<<'echo "the check speaks"'
script dev/test-good.sh <<<'echo "the good test speaks"'
script dev/test-bad.sh <<<'echo "the bad test speaks"; exit 1'
# run-all.sh knows a test of this name as a costly one in 4 parts.
script dev/test-check-repo.sh <<<'echo "the long test speaks"'
# A check.sh writes TLC's output to a folder of its own in TMPDIR. macOS's mktemp
# does not look at TMPDIR.
script .agents/skills/model/check.sh <<'SH'
mkdir "$TMPDIR/own"
case "$1" in
  Holds) echo "Holds: every rule holds" ;;
  Breaks | TimedOut) i=1; while [ "$i" -le 150 ]; do echo "$1 line $i"; i=$((i + 1)); done; exit 1 ;;
  Slow)
    echo "Slow: RuleA breaks"
    printf 'Progress(1) old\nProgress(2) new\n' > "$TMPDIR/own/Slow-1.out"
    sleep 30
    echo "Slow: RuleB holds" ;;
esac
SH
script .agents/skills/model-two/check.sh <<<'echo "$1: every rule holds"'
mkdir "$SCRATCH/.agents/skills/model/configs" "$SCRATCH/.agents/skills/model-two/configs" "$SCRATCH/.agents/skills/prose"
touch "$SCRATCH/.agents/skills/model/configs/"{Holds,Breaks,TimedOut,Slow}.cfg \
  "$SCRATCH/.agents/skills/model-two/configs/"{Base,Crash}.cfg "$SCRATCH/.agents/skills/prose/SKILL.md"

git init -q --bare "$ORIGIN"
git init -q "$SCRATCH"
g() { git -C "$SCRATCH" "$@"; }
g symbolic-ref HEAD refs/heads/main
g remote add origin https://github.com/o/r.git
g config "url.$ORIGIN.insteadOf" https://github.com/o/r.git
g config --add "url.$ORIGIN.insteadOf" git@github.com:o/r.git
g add -A
g commit -qm first
g push -q origin main
g checkout -qb topic
echo "# changed" >> "$SCRATCH/dev/test-good.sh"
g commit -qam second
g push -q origin topic
# A second branch with the same head, first in the order of names.
g push -q origin topic:refs/heads/also

# The fake gh prints what the real one prints after --jq. Files in FAKE change
# what it does: "refused" holds the error of a start, "no-id" loses the answer of
# one, "hang" keeps it from answering, "moved" holds the commit somebody pushes
# just before the start, "hold" keeps every run going, "down" holds how many of the
# next reads fail, "down-again" takes its place once the jobs could be read,
# and "no-log" holds the error that the read of every log fails with. Each call
# goes to FAKE/calls.
export FAKE="$SANDBOX/fake"
cat > "$SANDBOX/bin/gh" <<'GH'
#!/usr/bin/env bash
set -euo pipefail
RUNS="repos/o/r/actions/runs"

# read_works: fails as gh does, with the body on stdout, while FAKE/down says so.
read_works() {
  local left
  left="$(cat "$FAKE/down" 2>/dev/null || echo 0)"
  if [[ "$left" -gt 0 ]]; then
    echo $((left - 1)) > "$FAKE/down"
    echo '{"message":"Bad Gateway"}'
    echo "gh: HTTP 502" >&2
    exit 1
  fi
}

# job <run> <name> <conclusion, or nothing for the exit code's> <command>...
job() {
  local run="$1" name="$2" conclusion="$3" n id rc=0
  shift 3
  n="$(($(wc -l < "$run/jobs") + 1))"
  id="${run##*/}0$n"
  { printf '\033[36;1m%s\033[0m\n' "$name"; "$@" 2>&1 || rc=$?; echo "$rc" > "$run/rc"; } > "$run/plain"
  { printf '\357\273\277'; sed 's/^/2026-12-29T06:05:27.8597071Z /' "$run/plain"; } > "$run/log-$id"
  if [[ -z "$conclusion" ]]; then
    conclusion=success
    [[ "$(cat "$run/rc")" == 0 ]] || conclusion=failure
  fi
  [[ "$conclusion" == success || "$conclusion" == skipped ]] || echo failure > "$run/conclusion"
  printf '%s\t%s\t3\thttps://github.com/o/r/job/%s\t%s\n' "$id" "$conclusion" "$id" "$name" >> "$run/jobs"
}
items() { sed -n "s/^$2=//p" <<<"$1" | tr -d '[]"' | tr ',' '\n'; }

# run <folder> <kind> <names>: does what remote-run.yml does.
run() {
  local plan item how
  export GITHUB_ACTIONS=true
  cd "$SCRATCH"
  : > "$1/jobs"
  echo success > "$1/conclusion"
  # shellcheck disable=SC2086
  plan="$(.github/scripts/plan-remote-run.sh "$2" $3)"
  job "$1" "Check the names" "" echo "$plan"
  for item in $(items "$plan" shards); do
    # shellcheck disable=SC2046
    job "$1" "remote tests ($item)" "" ./dev/run-all.sh --shard "$item" $(items "$plan" tests)
  done
  for item in $(items "$plan" configs); do
    how=""
    [[ "$item" != */TimedOut ]] || how=timed_out
    LIMIT_SECONDS=1 job "$1" "remote TLA+ ($item)" "$how" .github/scripts/run-tla-config.sh "$item"
  done
  job "$1" 'remote other (${{ matrix.x }})' skipped true
}

case "$*" in
  "api --method POST repos/o/r/actions/workflows/remote-run.yml/dispatches -f ref="*" -f inputs[kind]="*" -f inputs[names]="*" -F return_run_details=true --jq .workflow_run_id")
    ref="${6#ref=}" kind="${8#*=}" names="${10#*=}"
    echo "start $ref $kind $names" >> "$FAKE/calls"
    if [[ -f "$FAKE/refused" ]]; then cat "$FAKE/refused" >&2; exit 1; fi
    if [[ -f "$FAKE/hang" ]]; then exec sleep 30; fi
    [[ ! -f "$FAKE/moved" ]] || git -C "$ORIGIN" update-ref "refs/heads/$ref" "$(cat "$FAKE/moved")"
    id=101
    until (set -C; : > "$FAKE/claim-$id") 2>/dev/null; do id=$((id + 1)); done
    mkdir "$FAKE/$id"
    git -C "$ORIGIN" rev-parse "refs/heads/$ref" > "$FAKE/$id/sha"
    run "$FAKE/$id" "$kind" "$names" > /dev/null
    [[ -f "$FAKE/no-id" ]] || echo "$id"
    ;;
  "api --method POST $RUNS/"*"/cancel --silent") echo "cancel $(cut -d/ -f6 <<<"$4")" >> "$FAKE/calls" ;;
  "api $RUNS/"*" --jq "*)
    echo read >> "$FAKE/calls"
    read_works
    run="$FAKE/$(cut -d/ -f6 <<<"$2")"
    # A run goes on for its first read, with only its first job done.
    state=in_progress conclusion=-
    if [[ -f "$run/read" && ! -f "$FAKE/hold" ]]; then state=completed conclusion="$(cat "$run/conclusion")"; fi
    : > "$run/read"
    echo "$state" > "$run/state"
    printf '%s\t%s\t%s\thttps://github.com/o/r/run\n' "$state" "$conclusion" "$(cat "$run/sha")"
    ;;
  "api --paginate $RUNS/"*"/jobs?per_page=100 --jq "*)
    echo read >> "$FAKE/calls"
    read_works
    run="$FAKE/$(cut -d/ -f6 <<<"$3")"
    [[ ! -f "$FAKE/down-again" ]] || mv "$FAKE/down-again" "$FAKE/down"
    if [[ "$(cat "$run/state")" == completed ]]; then cat "$run/jobs"; else head -n 1 "$run/jobs"; fi
    ;;
  "api --allow-escape-sequences repos/o/r/actions/jobs/"*"/logs")
    echo "log" >> "$FAKE/calls"
    if [[ -f "$FAKE/no-log" ]]; then echo '{"message":"Not Found"}'; cat "$FAKE/no-log" >&2; exit 1; fi
    cat "$FAKE"/*/"log-$(cut -d/ -f6 <<<"$3")"
    ;;
  *) echo "fake gh: unexpected: $*" >&2; exit 2 ;;
esac
GH
# The fake sleep notes the process of a long one, so a test can see it end.
REAL_SLEEP="$(command -v sleep)"
export REAL_SLEEP SLEEPER="$SANDBOX/sleeper"
cat > "$SANDBOX/bin/sleep" <<'SH'
#!/usr/bin/env bash
[[ "$1" != 30 ]] || echo "$$" > "$SLEEPER"
exec "$REAL_SLEEP" "$@"
SH
chmod +x "$SANDBOX/bin/gh" "$SANDBOX/bin/sleep"
export PATH="$SANDBOX/bin:$PATH" POLL_SECONDS=0 LOG_RETRY_SECONDS=0

fresh() {
  rm -rf "$FAKE" "$SLEEPER" "$SCRATCH/.cache"
  mkdir -p "$FAKE"
  : > "$FAKE/calls"
}

# remote <argument>...: prints the exit code of dev/remote-run.sh. Its output
# goes to OUT.
OUT="$SANDBOX/out"
remote() {
  local rc=0
  (cd "$SANDBOX" && "$SCRATCH/dev/remote-run.sh" "$@") > "$OUT" 2>&1 || rc=$?
  echo "exit $rc"
}
says() { if grep -qF -- "$1" "$OUT"; then echo yes; else echo no; fi; }
count() { grep -c -- "$1" "$2" || true; }
starts() { grep '^start' "$FAKE/calls" || true; }
# is_gone: whether the long sleep has ended, within a few seconds.
is_gone() {
  local tries=0 pid
  pid="$(cat "$SLEEPER")"
  while kill -0 "$pid" 2>/dev/null; do
    tries=$((tries + 1))
    if [[ "$tries" -gt 30 ]]; then echo no; return; fi
    "$REAL_SLEEP" 0.1
  done
  echo yes
}

# Results and logs.
fresh
check "tests that pass" "exit 0" "$(remote tests dev/test-good.sh dev/test-check-repo.sh)"
check "one start, on the current branch, with the names" "start topic tests dev/test-good.sh dev/test-check-repo.sh" "$(starts)"
check "each job is reported once, though the first one is read twice" "1 1 1 1" \
  "$(count '^ok - Check the names, 3 min$' "$OUT") $(count '^ok - remote tests (1/5), 3 min$' "$OUT") $(count '^ok - remote tests (5/5), 3 min$' "$OUT") $(grep -c 'log$' "$FAKE/calls" | sed 's/^6$/1/')"
check "a skipped job is not reported" no "$(says 'remote other')"
check "it says where the run is and how to come back" "yes yes" \
  "$(says https://github.com/o/r/actions/runs/101) $(says './dev/remote-run.sh watch 101')"
check "a job that passed prints no log" no "$(says speaks)"
fresh
check "a test that fails" "exit 1" "$(remote tests dev/test-good.sh dev/test-bad.sh)"
check "prints the lines of the test that failed and run-all.sh's last line, and no other" \
  "[dev/test-bad.sh] the bad test speaks
run-all: failed: dev/test-bad.sh (Ns)" "$(sed -n '/^FAILED/,/^remote-run/p' "$OUT" | sed -e 1,2d -e '/^remote-run/d' -e 's/([0-9]*s)/(Ns)/')"
check "says which job failed, and how" yes "$(says 'FAILED (failure) - remote tests (1/1), 3 min')"
LOG="$SCRATCH/.cache/remote-run/101/remote-tests--1-1-.log"
check "saves the whole log, without times and colors" "remote tests (1/1)|1|1" \
  "$(head -n 1 "$LOG")|$(count '^\[dev/test-good.sh\] the good test speaks$' "$LOG")|$(count '^\[dev/test-bad.sh\] the bad test speaks$' "$LOG")"

fresh
check "a whole skill" "exit 0" "$(remote tla model-two)"
check "is one start with its name" "start topic tla model-two" "$(starts)"
check "runs each of its configs" "1 1 2" \
  "$(count '^ok - remote TLA+ (model-two/Base)' "$OUT") $(count '^ok - remote TLA+ (model-two/Crash)' "$OUT") $(count '^ok - remote TLA+' "$OUT")"
fresh
check "a config with a changed verdict" "exit 1" "$(remote tla model/Breaks model/Holds)"
check "prints the last 100 lines of its log" "no yes yes" "$(says 'Breaks line 50') $(says 'Breaks line 51') $(says 'Breaks line 150')"
check "and the other config goes on" yes "$(says 'ok - remote TLA+ (model/Holds)')"
fresh
check "one TLA+ config, whose job GitHub ends at its limit" "exit 1" "$(remote tla model/TimedOut)"
check "is one start with its name" "start topic tla model/TimedOut" "$(starts)"
check "says so" yes "$(says 'FAILED (timed_out) - remote TLA+ (model/TimedOut)')"
fresh
check "a config that hits the limit of run-tla-config.sh" "exit 1" "$(remote tla model/Slow)"
check "says so and shows how far it came" "yes yes yes" "$(says 'stopped after 0 minutes') $(says 'Slow: RuleA breaks') $(says 'Slow-1: Progress(2) new')"
fresh
echo "gh: Not Found (HTTP 404)" > "$FAKE/no-log"
check "a log that cannot be read does not change a pass" "exit 0" "$(remote tla model-two/Base)"
check "and says why, and where it is" "yes no" \
  "$(says 'Its log cannot be read: gh: Not Found (HTTP 404). See https://github.com/o/r/job/') $(says 'gh 2.97.0')"
check "after three tries for each of the two jobs" 6 "$(count '^log' "$FAKE/calls")"
fresh
printf 'unknown flag: --allow-escape-sequences\n\nUsage:  gh api <endpoint> [flags]\n' > "$FAKE/no-log"
check "a gh that is too old to read a log" "exit 1" "$(remote tla model/Breaks)"
check "is named as the reason, without gh's usage" "yes yes no" \
  "$(says 'cannot be read: unknown flag: --allow-escape-sequences. See') $(says 'needs gh 2.97.0 or later') $(says Usage)"

# Names.
PLAN="$SCRATCH/.github/scripts/plan-remote-run.sh"
for name in dev/test-none.sh 'x;id' '$(id)' '-x' '--list' 'dev/test-goodXsh' '.*' '' 'dev/test-good.sh dev/test-bad.sh' $'dev/test-good.sh\nx'; do
  fresh
  check "tests '$name' is refused" "exit 2" "$(remote tests dev/test-good.sh "$name")"
  check "with the name and no call" "yes 0" "$(says "'${name%%$'\n'*}") $(count . "$FAKE/calls")"
done
for name in none model/None model/ model/Holds/x prose 'x;id' '$(id)' '-x' '*'; do
  fresh
  check "tla '$name' is refused" "exit 2" "$(remote tla model/Holds "$name")"
  check "with the name and no call" "yes 0" "$(says "'$name'") $(count . "$FAKE/calls")"
done
check "tests without a name is refused" "exit 2" "$(remote tests)"
check "watch without a run id is refused" "exit 2 exit 2" "$(remote watch) $(remote watch x)"
check "a wait that is no number is refused" "exit 2" "$(remote --wait soon tests dev/test-good.sh)"
check "an unknown kind is refused" "exit 2" "$(remote all)"
check "none of them called GitHub" 0 "$(count . "$FAKE/calls")"
check "a refused name prints no plan" "" "$("$PLAN" tests dev/test-good.sh nope 2>/dev/null || true)"
check "a plan names each test once and splits by cost" 'tests=dev/test-check-repo.sh dev/test-good.sh
shards=["1/5","2/5","3/5","4/5","5/5"]
configs=[]
blood=no' "$("$PLAN" tests dev/test-check-repo.sh dev/test-good.sh dev/test-check-repo.sh)"
check "a cheap test gets one shard" 'shards=["1/1"]' "$("$PLAN" tests dev/test-good.sh | grep shards)"
check "a plan names each config once" 'tests=
shards=[]
configs=["model-two/Crash","model-two/Base"]
blood=no' "$("$PLAN" tla model-two/Crash model-two)"
check "--list prints every name" "tests dev/check-repo.sh
tests dev/test-bad.sh
tests dev/test-check-repo.sh
tests dev/test-good.sh
tla model-two/Base
tla model-two/Crash
tla model/Breaks
tla model/Holds
tla model/Slow
tla model/TimedOut" "$("$SCRATCH/dev/remote-run.sh" --list | LC_ALL=C sort)"
MANY="$SCRATCH/.agents/skills/many"
mkdir -p "$MANY/configs"
cp "$SCRATCH/.agents/skills/model-two/check.sh" "$MANY/"
i=1
while [[ "$i" -le 257 ]]; do : > "$MANY/configs/C$i.cfg"; i=$((i + 1)); done
check "more configs than a matrix can have are refused" "exit 2" "$(remote tla many)"
rm "$MANY/configs/C1.cfg"
check "as many as it can have are not" 256 "$("$PLAN" tla many | grep -o 'many/' | grep -c .)"
rm -r "$MANY"
# run-all.sh knows tests of these names as costly ones where Blood is installed.
for name in test-stuck test-server; do
  script "apps/dark-factory/tests/$name.sh" <<<'BLOOD=/blood'
done
check "a plan with a test that uses Blood says so, and counts what it costs with Blood" 'shards=["1/3","2/3","3/3"]
blood=yes' "$("$PLAN" tests dev/test-good.sh apps/dark-factory/tests/test-stuck.sh apps/dark-factory/tests/test-server.sh | grep -E '^(shards|blood)=')"
rm -r "$SCRATCH/apps"
fresh
check "tests --changed" "exit 0" "$(remote tests --changed)"
check "runs what run-all.sh --changed would" "start topic tests dev/check-repo.sh dev/test-good.sh" "$(starts)"

# What it refuses to start on. It never pushes.
refs() { git -C "$ORIGIN" for-each-ref; }
before="$(refs)"
fresh
echo "# x" >> "$SCRATCH/dev/test-good.sh"
check "uncommitted changes are refused" "exit 2" "$(remote tla model-two/Base)"
g checkout -q dev/test-good.sh
touch "$SCRATCH/new"
check "an untracked file is refused" "exit 2" "$(remote tla model-two/Base)"
rm "$SCRATCH/new"
g commit -q --allow-empty -m third
check "a commit that is not pushed is refused" "exit 2" "$(remote tla model-two/Base)"
check "it says to push, and that this is public" yes "$(says 'Push it, or pull when the branch has moved on. What is pushed is public.')"
g checkout -q --detach topic~2
check "a commit whose branch has moved on is started from another branch" "exit 0 start main tla model-two/Base" \
  "$(remote tla model-two/Base) $(starts)"
g checkout -q topic
g reset -q --hard HEAD~1
fresh
NEXT="$(g commit-tree -p HEAD -m next "HEAD^{tree}")"
g push -q origin "$NEXT:refs/heads/topic" "$NEXT:refs/heads/also"
check "a commit that every branch has moved on from is refused" "exit 2" "$(remote tla model-two/Base)"
g push -qf origin topic topic:also
check "none of them called GitHub" 0 "$(count . "$FAKE/calls")"
check "and origin has the refs it had" "$before" "$(refs)"

fresh
g checkout -q --detach topic
g remote set-url origin git@github.com:o/r.git
check "a detached HEAD that is the head of a branch is started, also with an ssh origin" \
  "exit 0 start also tla model-two/Base" "$(remote tla model-two/Base) $(starts)"
g checkout -q topic
g remote set-url origin "$ORIGIN"
fresh
check "an origin that is not on GitHub is refused" "exit 2 0" "$(remote tla model-two/Base) $(count . "$FAKE/calls")"
g remote set-url origin https://github.com/o/r.git

# The start.
fresh
echo "$NEXT" > "$FAKE/moved"
check "a push between the check and the start" "exit 3" "$(remote tla model-two/Base)"
check "cancels its own run" "cancel 101" "$(grep cancel "$FAKE/calls")"
g push -qf origin topic
fresh
echo "gh: Not Found (HTTP 404)" > "$FAKE/refused"
check "a start GitHub refuses" "exit 3" "$(remote tla model-two/Base)"
check "says why, and what a 404 means" "yes yes" "$(says 'gh: Not Found (HTTP 404)') $(says 'once it is on main or has run once')"
fresh
echo "gh: Forbidden (HTTP 403)" > "$FAKE/refused"
check "a 403 says nothing about main" "exit 3 no" "$(remote tla model-two/Base) $(says 'once it is on main')"
fresh
touch "$FAKE/no-id"
check "a start without a run id" "exit 3" "$(remote tla model-two/Base)"
check "says that one may have started, and where to look" "yes yes" \
  "$(says 'a run may have started anyway') $(says https://github.com/o/r/actions/workflows/remote-run.yml)"
check "and takes no other run for its own" "0" "$(count '^read' "$FAKE/calls")"

fresh
(cd "$SANDBOX" && "$SCRATCH/dev/remote-run.sh" tla model-two/Base) > "$SANDBOX/out-good" 2>&1 &
good=$!
(cd "$SANDBOX" && "$SCRATCH/dev/remote-run.sh" tla model/Breaks) > "$SANDBOX/out-bad" 2>&1 &
bad=$!
rc_good=0 rc_bad=0
wait "$good" || rc_good=$?
wait "$bad" || rc_bad=$?
check "two starts of one commit at once each get their own result" "0 1 2" "$rc_good $rc_bad $(count '^start' "$FAKE/calls")"

# Waiting.
fresh
touch "$FAKE/hold"
check "a wait that is over" "exit 124" "$(remote --wait 0 tla model-two/Base)"
check "says how to come back" "yes" "$(says './dev/remote-run.sh watch 101')"
rm "$FAKE/hold"
check "watch gets the result of the run" "exit 0 1" "$(remote watch 101) $(count '^start' "$FAKE/calls")"
fresh
echo 9 > "$FAKE/down"
echo 9 > "$FAKE/down-again"
check "nine failed reads in a row, twice, are survived" "exit 0" "$(remote tla model-two/Base)"
fresh
echo 10 > "$FAKE/down"
check "ten are not" "exit 3" "$(remote tla model-two/Base)"
check "and it says how to come back" "yes" "$(says './dev/remote-run.sh watch 101')"

# interrupt <signal> <"-" for the process group, as Ctrl-C does> <file to wait for>:
# prints the exit code and whether it came at once: before the sleep of 30 seconds
# ends, with room for a busy machine. It ends one that does not come.
interrupt() {
  local pid rc=0 since
  # A background process gets SIGINT only with job control. run-all.sh starts
  # this test in the background, and what it ignores bash cannot turn on again.
  set -m
  POLL_SECONDS=30 perl -e '$SIG{INT} = "DEFAULT"; exec @ARGV' "$SCRATCH/dev/remote-run.sh" tla model-two/Base > "$OUT" 2>&1 &
  pid=$!
  set +m
  since="$SECONDS"
  until [[ -s "$3" || $((SECONDS - since)) -ge 10 ]]; do "$REAL_SLEEP" 0.05; done
  since="$SECONDS"
  kill -s "$1" -- "$2$pid"
  while kill -0 "$pid" 2>/dev/null; do
    if [[ $((SECONDS - since)) -ge 20 ]]; then kill -KILL -- "-$pid"; break; fi
    "$REAL_SLEEP" 0.05
  done
  wait "$pid" 2>/dev/null || rc=$?
  if [[ $((SECONDS - since)) -lt 20 ]]; then echo "exit $rc, at once"; else echo "exit $rc, late"; fi
}
for how in "INT -" "TERM"; do
  fresh
  touch "$FAKE/hold"
  # shellcheck disable=SC2086
  set -- $how
  check "$1 while it waits" "exit 130, at once" "$(interrupt "$1" "${2:-}" "$SLEEPER")"
  check "says how to come back and how to cancel" "yes yes" \
    "$(says './dev/remote-run.sh watch 101') $(says 'gh run cancel 101 --repo o/r')"
  check "cancels nothing, and leaves no sleep behind" "0 yes" "$(count cancel "$FAKE/calls") $(is_gone)"
  rm "$FAKE/hold"
done
check "watch gets the result afterwards" "exit 0" "$(remote watch 101)"
fresh
touch "$FAKE/hang"
check "TERM before GitHub named the run" "exit 130, at once" "$(interrupt TERM "" "$SLEEPER")"
check "says that one may have started, and where to look" "yes yes" \
  "$(says 'one may have started') $(says https://github.com/o/r/actions/workflows/remote-run.yml)"

# run-tla-config.sh by itself.
tla() {
  local rc=0 since="$SECONDS"
  "$SCRATCH/.github/scripts/run-tla-config.sh" "$1" > "$OUT" 2>&1 || rc=$?
  if [[ $((SECONDS - since)) -lt 20 ]]; then echo "exit $rc, at once"; else echo "exit $rc, late"; fi
}
fresh
check "a config that passes" "exit 0, at once" "$(PROGRESS_SECONDS=30 tla model/Holds)"
check "leaves nothing running" yes "$(if [[ -f "$SLEEPER" ]]; then is_gone; else echo yes; fi)"
check "a config that fails passes on the exit code" "exit 1, at once" "$(tla model/Breaks)"
rm -f "$SLEEPER"
check "a config that hits the limit" "exit 124, at once" "$(LIMIT_SECONDS=2 PROGRESS_SECONDS=1 tla model/Slow)"
check "prints the newest progress, on the way and at the end, and that it stopped" "Slow: RuleA breaks
Slow-1: Progress(2) new
Slow-1: Progress(2) new
stopped after 0 minutes; the rules named above are done" "$(cat "$OUT")"
check "ends what check.sh started" yes "$(is_gone)"

# The workflow.
WF="$ROOT/.github/workflows/remote-run.yml"
check "it may only read the contents" "permissions: contents: read" "$(grep -A 1 'permissions:' "$WF" | tr -s ' \n' ' ' | sed 's/ $//')"
check "it uses no secret and no token" 0 "$(grep -cE 'secrets|github\.token|GITHUB_TOKEN' "$WF" || true)"
check "it runs on ubuntu-latest only" "runs-on: ubuntu-latest" "$(grep -o 'runs-on: .*' "$WF" | sort -u)"
check "only a person or a program starts it" "workflow_dispatch:" "$(awk '/^on:/ { on = 1; next } /^[^ #]/ { on = 0 } on && /^  [^ ]/ { print $1 }' "$WF")"
check "it installs Blood when the plan says so" "- if: needs.plan.outputs.blood == 'yes'" \
  "$(grep -B 1 'run: .github/scripts/install-blood.sh$' "$WF" | sed -n '1s/^ *//p')"
check "right after that, it fails when the packages name different versions of Blood" \
  "- if: needs.plan.outputs.blood == 'yes' run: ./dev/blood-toolchain.sh" \
  "$(grep -v '^ *#' "$WF" | grep -A 2 'run: .github/scripts/install-blood.sh$' | sed 1d | tr -s ' \n' ' ' | sed 's/^ //; s/ $//')"
# expressions_in_run: prints the lines of a run: block that hold a ${{ }}.
expressions_in_run() {
  awk '
    { match($0, /[^ ]/) }
    inside && (NF == 0 || RSTART > indent) { if (/[$][{][{]/) print; next }
    { inside = 0 }
    /^ *(- )?run:/ { inside = 1; indent = index($0, "run:"); if (/[$][{][{]/) print }'
}
check "no expression is part of a command" "" "$(expressions_in_run < "$WF")"
check "which the check would see" 1 "$(sed 's/"[$]KIND"/${{ inputs.kind }}/' "$WF" | expressions_in_run | grep -c .)"
required="$(grep -o '"context": "[^"]*"' "$ROOT/.github/rulesets/main.json" | sed 's/^"context": "//; s/"$//')"
taken=""
while IFS= read -r name; do
  while IFS= read -r context; do
    # What comes before a matrix value is enough to tell the names apart.
    if [[ "$context" == "${name%%'${{'*}"* ]]; then taken="$taken$name = $context;"; fi
  done <<<"$required"
done < <(sed -n 's/^    name: //p' "$WF")
check "no job has the name of a check that the main ruleset requires" "" "$taken"

if [[ "$FAILURES" -gt 0 ]]; then
  echo "test-remote-run: $FAILURES failure(s)." >&2
  exit 1
fi
echo "test-remote-run: all passed."
