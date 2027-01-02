#!/usr/bin/env bash
set -euo pipefail

# Tests dark-factory with stand-ins for gh and the stations. Without Blood it checks only the style of src/, that Blood
# reads every .blood file, and what setup.sh says. test-install.sh tests install.sh, and test-server.sh what keeps the
# server running and up to date.
#
#   ./apps/dark-factory/tests/test-dark-factory.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/../../../dev/lib/system-bash.sh"
PACKAGE="$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)"
STYLE="$SCRIPT_DIR/../../../orca/automations/moody-blues/tests/check-blood-style.awk"
version="$(sed -n 's/^ *toolchain: "\(.*\)"$/\1/p' "$PACKAGE/workspace.blood")"
BLOOD="${DARK_FACTORY_BLOOD:-$HOME/.blood/toolchains/v$version/blood}"
# Without the links in the path, because macOS has its temporary folder behind one.
SANDBOX="$(cd "$(mktemp -d)" && pwd -P)"
server=""
stop_server() {
  [[ -n "$server" ]] || return 0
  kill -9 "$server" 2>/dev/null || true
  wait "$server" 2>/dev/null || true
  wait_for "the end of what the server had started" nothing_outlives_server
  server=""
}
# A scan goes on without its server, in a process group of its own but in the session of the server, and would write to
# `calls` while a later check compares files. macOS has no command that starts a session or finds its processes.
nothing_outlives_server() {
  python3 - "$server" <<'LEFT'
import os, signal, subprocess, sys

left = False
for pid in map(int, subprocess.run(["ps", "-A", "-o", "pid="], capture_output=True, text=True, check=True).stdout.split()):
    try:
        if os.getsid(pid) == int(sys.argv[1]):
            left = True
            os.kill(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
sys.exit(left)
LEFT
}
trap 'stop_server; rm -rf "${SANDBOX:?}"' EXIT
export HOME="$SANDBOX/home" XDG_CACHE_HOME="$SANDBOX/cache" XDG_CONFIG_HOME="$SANDBOX/config" TMPDIR="$SANDBOX/tmp"
mkdir -p "$HOME" "$TMPDIR" "$SANDBOX/bin"
unset DARK_FACTORY_BLOOD DARK_FACTORY_HOME DARK_FACTORY_RELEASES DARK_FACTORY_GATE
export DARK_FACTORY_GATE_DIR="$SANDBOX/gate" DARK_FACTORY_GATE_PROC="$SANDBOX/proc"

fail() { echo "FAIL: $*" >&2; exit 1; }
equal() { [[ "$2" == "$3" ]] || fail "$1: expected '$3', got '$2'"; }
exits() {
  local want="$1" got=0
  shift
  "$@" >"$SANDBOX/said" 2>&1 || got=$?
  [[ "$got" -eq "$want" ]] || fail "$*: expected exit $want, got $got: $(cat "$SANDBOX/said")"
}
says() { grep -qF -- "$1" "$SANDBOX/said" || fail "expected '$1' in: $(cat "$SANDBOX/said")"; }
silent_on() { if grep -qF -- "$1" "$SANDBOX/said"; then fail "did not expect '$1' in: $(cat "$SANDBOX/said")"; fi; }

find "$PACKAGE/src" -name '*.blood' -exec awk -f "$STYLE" {} + || fail "src/ has a shape that Blood compiles into something else"
# unread FOLDER: prints the .blood files in it that Blood does not read. `blood check` and `blood test` read what is in the
# folder of a member of workspace.blood that has a package.blood, and say nothing of any other file.
unread() (
  cd "$1"
  members="$(sed -n 's/^ *members: \[\(.*\)\]$/\1/p' workspace.blood | tr -d '",')"
  [[ -n "$members" ]] || fail "workspace.blood has no line 'members: [...]'"
  find . -name '*.blood' ! -path ./workspace.blood | sed 's|^\./||' | LC_ALL=C sort | while IFS= read -r file; do
    for member in $members; do # not quoted, so that src/stations/* becomes the folders there
      if [[ "$file" == "$member"/* && -f "$member/package.blood" ]]; then continue 2; fi
    done
    echo "$file"
  done
)
mkdir "$SANDBOX/workspace"
cat >"$SANDBOX/workspace/workspace.blood" <<'BLOOD'
Workspace {
    members: ["src/core", "src/stations/*"]
}
BLOOD
for file in src/core/package.blood src/core/plan.blood src/core/tests/plan_tests.blood \
  src/stations/one/package.blood src/stations/one/tests/deep/one_tests.blood; do
  mkdir -p "$SANDBOX/workspace/${file%/*}"
  : >"$SANDBOX/workspace/$file"
done
equal "the files Blood does not read, when every file is in a package" "$(unread "$SANDBOX/workspace")" ""
missed="src/core_tests.blood
src/other/package.blood
src/stations/two/tests/no_package_tests.blood
tests/plan_tests.blood"
while IFS= read -r file; do
  mkdir -p "$SANDBOX/workspace/${file%/*}"
  : >"$SANDBOX/workspace/$file"
done <<<"$missed"
equal "the files Blood does not read" "$(unread "$SANDBOX/workspace")" "$missed"
unread_here="$(unread "$PACKAGE")"
[[ -z "$unread_here" ]] || fail "Blood does not read these files of apps/dark-factory/, so their tests never run:
$unread_here
Put a test in src/<package>/tests/ and other code in src/<package>/, where <package> is a folder that has a package.blood and that the members of workspace.blood name."
echo "test-dark-factory: every .blood file is in a package."

exits 2 "$PACKAGE/setup.sh"
says "needs Blood $version"
says "https://github.com/anomalyco/blood"
echo "test-dark-factory: src/ has no shape that Blood miscompiles, and setup.sh says what is missing."

if [[ ! -x "$BLOOD" ]]; then
  echo "test-dark-factory: SKIPPED the tests of core and of the built command: there is no Blood at $BLOOD."
  exit 0
fi
export DARK_FACTORY_BLOOD="$BLOOD"

mkdir "$SANDBOX/package"
cp -R "$PACKAGE/workspace.blood" "$PACKAGE/package.lock" "$PACKAGE/src" "$SANDBOX/package/"
# With an empty cache Blood gets its yaml package from GitHub, so this needs the network.
(cd "$SANDBOX/package" && "$BLOOD" test --engine native)

export SANDBOX PATH="$SANDBOX/bin:$PATH"
CALLS="$SANDBOX/calls"
cat >"$SANDBOX/bin/gh" <<'FAKE'
#!/bin/sh
# What looks for stuck pull requests and for CI that stays red, and what reads GitHub for the stations, asks at any time and
# finds nothing here. test-stuck.sh and test-github-read.sh test them.
case "$*" in *"viewer { login }"*) echo '{"cost": 1, "page": {"more": false}, "nodes": [{"viewer": "owner", "default_branch": "main", "visibility": "PRIVATE"}]}'; exit ;;
  "api graphql"*) echo '{"cost": 1, "page": {"more": false, "cursor": null}, "nodes": []}'; exit ;;
  *default_branch*) echo '{"name": "main", "has_issues": true}'; exit ;;
  *actions/workflows*) exit ;;
esac
echo "gh $*" >>"$SANDBOX/calls"
if [ -e "$SANDBOX/logged-out" ]; then echo "To get started with GitHub CLI, please run:  gh auth login" >&2; exit 4; fi
if [ -e "$SANDBOX/remove-gone" ]; then mv "$HOME/.dark-factory/factories/gone" "$SANDBOX/removed"; rm "$SANDBOX/remove-gone"; fi
case "$*" in *repos/OWNER/gone*) echo "gh: Not Found (HTTP 404)" >&2; exit 1 ;; esac
echo "OWNER/my-app"
FAKE
chmod +x "$SANDBOX/bin/"*
called() { grep -qxF -- "$1" "$CALLS" || fail "expected the call '$1' in: $(cat "$CALLS")"; }
not_called() { if grep -qF -- "$1" "$CALLS"; then fail "did not expect '$1' in: $(cat "$CALLS")"; fi; }

HOME_FOLDER="$HOME/.dark-factory"
COMMAND="$HOME_FOLDER/bin/dark-factory"

exits 0 "$PACKAGE/setup.sh"
says "No server was started."
equal "the link in ~/.local/bin" "$(readlink "$HOME/.local/bin/dark-factory")" "$COMMAND"
exits 0 "$COMMAND" help
exits 0 "$COMMAND" version
says "$(cat "$PACKAGE/VERSION")-dev+$(git -C "$PACKAGE" rev-parse --short HEAD)"
echo "test-dark-factory: setup.sh passed."

# Waits until the server has asked GitHub about every box, and every station, and has saved it all. Then it kills the server
# while that writes nothing.
cat >"$SANDBOX/one-turn.py" <<'WAIT'
import fcntl, json, os, re, signal, sys, time

home, calls, log, server, start = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]), int(sys.argv[5])


def read(path):
    try:
        with open(path) as f:
            return f.read()
    except (FileNotFoundError, IsADirectoryError):
        return ""


def is_done():
    state, asked = read(home + "/state.json"), read(calls)
    if not state:
        return False
    saved_at = os.stat(home + "/state.json").st_mtime_ns
    if saved_at <= os.stat(calls).st_mtime_ns:
        return False
    for box in json.loads(state)["factories"]:
        if box["last_right"] is None:
            continue
        if re.search(r"^repository: (.*)$", box["last_right"]["config"], re.M)[1] not in asked:
            return False
        folder = f"{home}/factories/{box['name']}"
        if not os.path.exists(folder):
            continue
        if os.path.isdir(folder + "/jobs.json"):
            if f"the jobs of {box['name']}: " not in read(log):
                return False
            continue
        jobs = read(folder + "/jobs.json")
        if not jobs or any(s["asked_at_seconds"] < start for s in json.loads(jobs)["stations"]):
            return False
        if saved_at <= os.stat(folder + "/jobs.json").st_mtime_ns:
            return False
    return True


until = time.monotonic() + 20
while time.monotonic() < until:
    if is_done():
        with open(home + "/.lock.lock") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            os.kill(server, signal.SIGKILL)
        sys.exit()
    time.sleep(0.05)
sys.exit("the server made no turn in 20 s: " + read(log))
WAIT
ran_at() { sed -n 's/.*"ran_at_seconds":\([0-9]*\).*/\1/p' "$HOME_FOLDER/state.json" 2>/dev/null || true; }
start_server() {
  : >"$CALLS"
  sleep 1
  started="$(date +%s)"
  python3 -c 'import os, sys; os.setsid(); os.execv(sys.argv[1], sys.argv[1:])' "$COMMAND" serve >"$SANDBOX/serve.log" 2>&1 &
  server=$!
}
wait_for() { # wait_for WHAT COMMAND...
  local what="$1" tries=0
  shift
  until "$@"; do
    tries=$((tries + 1))
    [[ "$tries" -le 200 ]] || fail "not in 20 s: $what: $(cat "$SANDBOX/serve.log")"
    sleep 0.1
  done
}
is_asked() { grep -q "^$1 .* scan" "$BOT_HOME/calls" 2>/dev/null; }
run_one_turn() {
  start_server
  python3 "$SANDBOX/one-turn.py" "$HOME_FOLDER" "$CALLS" "$SANDBOX/serve.log" "$server" "$started" || fail "see above"
  stop_server
}
config() { echo "$HOME_FOLDER/factories/$1/config.yaml"; }
jobs() { echo "$HOME_FOLDER/factories/$1/jobs.json"; }
asks() { called "gh api --method GET repos/$1 --jq .full_name"; }

BOT_HOME="$HOME/.orca/bots/a bot"
SCRIPTS="$BOT_HOME/scripts"
mkdir -p "$SCRIPTS" "$HOME/.orca/bots/no-bot" "$DARK_FACTORY_GATE_PROC/pressure"
echo '{"id": "abc", "name": "a bot"}' >"$BOT_HOME/bot.json"
echo "MemAvailable: 67108864 kB" >"$DARK_FACTORY_GATE_PROC/meminfo"
echo "some avg10=0.00 avg60=0.00 avg300=0.00 total=0" >"$DARK_FACTORY_GATE_PROC/pressure/memory"
echo "0.10 0.10 0.10 1/100 100" >"$DARK_FACTORY_GATE_PROC/loadavg"
for station in aerosmith moody-blues crazy-diamond harvest sticky-fingers; do
  mkdir "$SCRIPTS/$station"
  echo '{"max_workers": 4, "jobs": []}' >"$SCRIPTS/$station/jobs.json"
  cat >"$SCRIPTS/$station/jobs.py" <<'FAKE'
import json, os, signal, sys, time

here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "../../calls"), "a") as calls:
    calls.write(f"{os.path.basename(here)} {' '.join(sys.argv[1:])} in {os.getcwd()}\n")


def is_set(name):
    return os.path.exists(os.path.join(here, name))


if "take" in sys.argv:
    if is_set("kill-once"):
        os.unlink(os.path.join(here, "kill-once"))
        os.kill(os.getppid(), signal.SIGKILL)
        sys.exit(1)
    if is_set("refuse"):
        print("it cannot start any more", file=sys.stderr)
        sys.exit(3)
    # Like the real stations: from now on the job runs, with a reason until its worker has started.
    with open(os.path.join(here, "jobs.json")) as f:
        scan = json.load(f)
    for job in scan["jobs"]:
        if job["id"] in sys.argv[sys.argv.index("take") + 1:]:
            job.update(state="running", reason="an agent has it")
    with open(os.path.join(here, "jobs.json"), "w") as f:
        json.dump(scan, f)
elif is_set("broken"):
    sys.exit("Traceback:\nthe state is broken")
elif is_set("hangs"):
    while is_set("hangs"):
        time.sleep(0.05)
else:
    if is_set("seconds"):
        if is_set("asking"):
            open(os.path.join(here, "asked-twice"), "w").close()
        open(os.path.join(here, "asking"), "w").close()
        time.sleep(float(open(os.path.join(here, "seconds")).read()))
        os.unlink(os.path.join(here, "asking"))
    print(open(os.path.join(here, "jobs.json")).read())
FAKE
done
exits 0 "$COMMAND" status
says "The server never ran."
says "Fix: $COMMAND serve, or start the service that runs it"
exits 0 "$COMMAND" factory add OWNER/my-app --bot bot:abc
says "$(config my-app)"
says "It is paused: no job is handed out."
says "$COMMAND resume my-app"
cp "$(config my-app)" "$SANDBOX/right"
exits 1 "$COMMAND" factory add OTHER/my-app --bot bot:other
says "$(config my-app)"
cmp "$(config my-app)" "$SANDBOX/right" || fail "a second factory add changed the config"
exits 0 "$COMMAND" status
says "OWNER/my-app (not checked yet)"
says "  jobs: not read yet"
run_one_turn
asks OWNER/my-app
exits 0 "$COMMAND" status my-app
says "OWNER/my-app (can be read)"
says "moody-blues    bot:abc"
grep -q '^  jobs, read [0-9]* s ago: none$' "$SANDBOX/said" || fail "a box without jobs does not say so: $(cat "$SANDBOX/said")"
silent_on "Problems"
exits 1 "$COMMAND" status other
says "my-app"
exits 1 "$COMMAND" factory remove ../factories/my-app
exits 0 "$COMMAND" factory add OWNER/gone --bot bot:abc
exits 2 "$COMMAND" factory add gone --bot bot:abc
says "Usage:"

run_one_turn
exits 0 "$COMMAND" status
says "OWNER/my-app (can be read)"
says "OWNER/gone (not found on GitHub)"
says "Fix: check the name in config.yaml"
touch "$SANDBOX/remove-gone"
run_one_turn
[[ -e "$SANDBOX/removed/config.yaml" ]] || fail "the box was not removed during the turn"
[[ ! -e "$HOME_FOLDER/factories/gone" ]] || fail "the server made the folder of a removed box again"
mv "$SANDBOX/removed" "$HOME_FOLDER/factories/gone"
rm -f "$HOME_FOLDER/factories/gone/jobs.json" "$(jobs my-app)"
mkdir "$HOME_FOLDER/factories/gone/jobs.json"
run_one_turn
grep -q "the jobs of gone: " "$SANDBOX/serve.log" || fail "jobs that cannot be written are not said: $(cat "$SANDBOX/serve.log")"
[[ -s "$(jobs my-app)" ]] || fail "one box that failed stopped the jobs of another"
exits 0 "$COMMAND" factory remove gone
[[ ! -e "$HOME_FOLDER/factories/gone" ]] || fail "factory remove left the box"
touch "$SANDBOX/logged-out"
run_one_turn
exits 0 "$COMMAND" status
says "Fix: gh auth login"
silent_on "gone"
rm "$SANDBOX/logged-out"

sed 's/OWNER/OTHER/; s/^  harvest:/  harvst:/' "$SANDBOX/right" >"$(config my-app)"
exits 0 "$COMMAND" factory add OWNER/never --bot bot:abc
sed 's/^bot:/bots:/' "$(config never)" >"$SANDBOX/wrong"
cp "$SANDBOX/wrong" "$(config never)"
for _ in 1 2; do
  run_one_turn
  asks OWNER/my-app
  not_called OTHER
  not_called never
  exits 0 "$COMMAND" status
  says "OWNER/my-app (can be read)"
  says "$(config my-app):8:3: there is no station \"harvst\""
  says "goes on with the last right config"
  says "never: does not run"
  says "$(config never):3:1: there is no item \"bots\""
done
sed 's/^bots:/bot:/' "$SANDBOX/wrong" >"$(config never)"
cp "$SANDBOX/right" "$(config my-app)"
run_one_turn
asks OWNER/never
exits 0 "$COMMAND" status
silent_on "Problems"

SOURCES="$HOME_FOLDER/config.yaml"
cp "$SOURCES" "$SANDBOX/right-sources"
exits 0 "$COMMAND" context my-app harvest
equal "what a station is told" "$(cat "$SANDBOX/said")" '{"box":"my-app","repository":"OWNER/my-app","bot":"bot:abc","memory":"'"$BOT_HOME"'/state/harvest","source":{"kind":"github","connection":null},"tickets":null,"reports":null,"settings":{}}'
BOT_CONFIG="$BOT_HOME/config/automations/harvest.yaml"
mkdir -p "${BOT_CONFIG%/*}"
told_memory() { # told_memory CONFIG MEMORY
  printf '%s\n' "$1" >"$BOT_CONFIG"
  exits 0 "$COMMAND" context my-app harvest
  says '"memory":"'"$2"'",'
}
told_memory 'state_dir: state/harvest-2' "$BOT_HOME/state/harvest-2"
told_memory 'state_dir: "/elsewhere/harvest"  # Not in the home' "/elsewhere/harvest"
for usual in 'repositories: [OWNER/my-app]' '# state_dir: state/harvest-2' 'state_dir:' 'state_dir: ""'; do
  told_memory "$usual" "$BOT_HOME/state/harvest"
done
not_told() { # not_told WHY...
  exits 1 "$COMMAND" context my-app harvest
  for why in "$@"; do says "$why"; done
  says "Fix: "
  silent_on '"memory"'
}
printf 'repositories:\n  - OWNER/my-app\nstate_dir: [state/harvest-2]\n' >"$BOT_CONFIG"
not_told "$BOT_CONFIG:3:12: state_dir takes one text"
echo 'state_dir: "state/harvest-2' >"$BOT_CONFIG"
not_told "$BOT_CONFIG:" "this is not YAML"
printf 'state_dir: state/\377\n' >"$BOT_CONFIG"
not_told "$BOT_CONFIG: the file is not text in UTF-8"
rm "$BOT_CONFIG"
mkdir "$BOT_CONFIG"
not_told "$BOT_CONFIG: "
rm -r "$BOT_HOME/config"
exits 1 "$COMMAND" context my-app harvst
says 'the box my-app has no station "harvst". It has: aerosmith, moody-blues, crazy-diamond, harvest, sticky-fingers'
sed 's/kind:/knd:/' "$SANDBOX/right-sources" >"$SOURCES"
# The server and the commands go on with the last right sources, and a change of a box counts at once.
sed 's/^  harvest:/  harvest: {max_workers: 2, landed_bases: ["^main$"]}/' "$SANDBOX/right" >"$(config my-app)"
for _ in 1 2; do
  exits 0 "$COMMAND" context my-app harvest
  says '"settings":{"max_workers":2,"landed_bases":["^main$"]}'
  run_one_turn
  asks OWNER/my-app
  exits 0 "$COMMAND" status
  says "OWNER/my-app (can be read)"
  says "$SOURCES:4:5: a source has no item \"knd\""
  says "each box goes on with the last right sources"
done
exits 1 "$COMMAND" check
says "$SOURCES:4:5: a source has no item \"knd\""
exits 1 "$COMMAND" factory add OWNER/third --bot bot:abc
says "no box was added, because the sources are wrong: $SOURCES:4:5: "
sed 's/^  github:/  gitlab:/' "$SANDBOX/right-sources" >"$SOURCES"
exits 1 "$COMMAND" check
says "$(config my-app):2:9: there is no source \"github\". Write one of: gitlab, or register another"
exits 0 "$COMMAND" context my-app harvest
exits 0 "$COMMAND" factory add OWNER/third --bot bot:abc
grep -qx 'source: "gitlab"' "$(config third)" || fail "a new box does not name the source that is registered: $(cat "$(config third)")"
exits 0 "$COMMAND" factory remove third
cp "$SANDBOX/right-sources" "$SOURCES"
cp "$SANDBOX/right" "$(config my-app)"
exits 0 "$COMMAND" check

# Whoever tries a change in another folder is sent to the sources of that folder, not to the real ones.
TRIAL="$SANDBOX/trial"
TRIAL_BOX="$TRIAL/factories/my-app/config.yaml"
exits 0 env DARK_FACTORY_HOME="$TRIAL" "$COMMAND" factory add OWNER/my-app --bot bot:abc
cp "$TRIAL_BOX" "$SANDBOX/trial-box"
names_the_trial() { # names_the_trial MISTAKE
  exits 1 env DARK_FACTORY_HOME="$TRIAL" "$COMMAND" check
  says "$1. Write one of: github, or register another below \`sources:\` in $TRIAL/config.yaml."
  silent_on ".dark-factory"
  exits 0 env DARK_FACTORY_HOME="$TRIAL" "$COMMAND" status
  says "$1. Write one of: github, or register another below \`sources:\` in $TRIAL/config.yaml."
}
sed '/^source:/d' "$SANDBOX/trial-box" >"$TRIAL_BOX"
names_the_trial "$TRIAL_BOX: the item source is missing"
sed 's/^source:.*/source: gitlab/' "$SANDBOX/trial-box" >"$TRIAL_BOX"
names_the_trial "$TRIAL_BOX:2:9: there is no source \"gitlab\""
for item in tickets reports; do
  { cat "$SANDBOX/trial-box"; echo "$item: {source: gitlab}"; } >"$TRIAL_BOX"
  names_the_trial "there is no source \"gitlab\""
  { cat "$SANDBOX/trial-box"; echo "$item: {database: x}"; } >"$TRIAL_BOX"
  names_the_trial "$item has no source below it"
done
rm "$TRIAL/config.yaml"
cp "$SANDBOX/trial-box" "$TRIAL_BOX"
exits 1 env DARK_FACTORY_HOME="$TRIAL" "$COMMAND" check
says "register it in $TRIAL/config.yaml: \`sources: {github: {kind: github}}\`"
silent_on ".dark-factory"
echo "test-dark-factory: a wrong source in another folder names the sources of that folder."

write_jobs() { # write_jobs STATION JOB...
  local station="$1" list=""
  shift
  while [[ $# -gt 0 ]]; do list="$list${list:+,}$1"; shift; done
  echo "{\"max_workers\": 4, \"jobs\": [$list]}" >"$SCRIPTS/$station/jobs.json"
}
job() { # job ACTION PR STATE [BELOW [WAITS_FOR_OWNER]]
  local access=changes priority=1
  if [[ "$1" == verify ]]; then access=reads priority=2; fi
  printf '{"id": "%s-%s", "action": "%s", "subject": {"repository": "OWNER/my-app", "pr": %s, "sha": "1e85841"}, "state": "%s", "reason": null, "since_seconds": %s, "priority": %s, "needs_worker": true, "pr_access": "%s", "below": [%s], "waits_for_owner": %s}' \
    "$1" "$2" "$1" "$2" "$3" "$(($(date +%s) - 600))" "$priority" "$access" "${4:-}" "${5:-false}"
}
TELL='{"id": "tell", "action": "tell", "subject": {}, "state": "ready", "priority": 0, "needs_worker": false, "pr_access": "none", "waits_for_owner": false}'
free_memory() { echo "MemAvailable: $(($1 * 1024 * 1024)) kB" >"$DARK_FACTORY_GATE_PROC/meminfo"; }
lists() {
  tr -s ' ' <"$SANDBOX/said" | grep -qxF -- " $1" || fail "expected the job '$1' in: $(cat "$SANDBOX/said")"
}
log_of() { cat "$HOME_FOLDER/factories/$1/log.jsonl"; }
# Everything that a look must not change.
files() {
  find "$HOME_FOLDER" "$SANDBOX/gate" "$BOT_HOME" 2>/dev/null | sort
  find "$HOME_FOLDER" "$SANDBOX/gate" "$BOT_HOME" -type f -exec cksum {} + 2>/dev/null | sort
}
stations_called() { grep -c " $1" "$BOT_HOME/calls" || true; }
next() { exits "$1" "$COMMAND" job next --bot bot:abc; }

exits 0 "$COMMAND" factory remove never
write_jobs crazy-diamond "$(job fix 41 ready 40)" "$(job fix 40 ready)"
write_jobs moody-blues "$(job verify 41 ready 40)" "$(job verify 50 ready)"
rm -f "$BOT_HOME/calls"
run_one_turn
equal "the scans without --look of a paused box" "$(grep -vc -- ' scan --look in ' "$BOT_HOME/calls" || true)" 0
grep -qxF "crazy-diamond --home $BOT_HOME scan --look in $BOT_HOME" "$BOT_HOME/calls" || fail "the scan was not called right: $(cat "$BOT_HOME/calls")"
next 1
says "No job may start now."
equal "the takes of a paused box" "$(stations_called "--home $BOT_HOME take")" 0
exits 0 "$COMMAND" status my-app
says "  paused: no job is handed out. This is the order it would choose. Start it with: $COMMAND resume my-app"
lists "1 crazy-diamond fix PR #40 next 10 min"
lists "2 moody-blues verify PR #50 next 10 min"
lists "crazy-diamond fix PR #41 waiting 10 min crazy-diamond fix of PR #40 goes first"
lists "moody-blues verify PR #41 waiting 10 min crazy-diamond fix of PR #41 goes first"

exits 1 "$COMMAND" resume other
exits 0 "$COMMAND" resume my-app
says "my-app is not paused"
exits 0 "$COMMAND" resume my-app
rm "$BOT_HOME/calls"
run_one_turn
equal "the scans with --look of a box that runs" "$(stations_called "--home $BOT_HOME scan --look")" 0
exits 0 "$COMMAND" status my-app
silent_on "paused"
before="$(files)"
exits 0 "$COMMAND" job next --bot bot:abc --peek
says "Run these skills one at a time, in this order: /crazy-diamond, /moody-blues"
exits 1 "$COMMAND" job next --bot bot:other --peek
exits 0 "$COMMAND" status
equal "the files after job next --peek and status" "$(files)" "$before"

rm "$BOT_HOME/calls"
"$COMMAND" job next --bot bot:abc >"$SANDBOX/first" 2>&1 &
first=$!
"$COMMAND" job next --bot bot:abc >"$SANDBOX/second" 2>&1 &
second=$!
got=""
if wait "$first"; then got="${got}first"; fi
if wait "$second"; then got="${got}second"; fi
[[ "$got" == first || "$got" == second ]] || fail "two bots at once: '$got' got the jobs: $(cat "$SANDBOX/first" "$SANDBOX/second")"
equal "the order for the bot" "$(cat "$SANDBOX/$got")" "Run these skills one at a time, in this order: /crazy-diamond, /moody-blues"
equal "the takes" "$(grep ' take ' "$BOT_HOME/calls")" "crazy-diamond --home $BOT_HOME take fix-40 in $BOT_HOME
moody-blues --home $BOT_HOME take verify-50 in $BOT_HOME"
log_of my-app | grep -qE '^\{"at_seconds":[0-9]+,"event":"handed","bot":"bot:abc","id":"fix-40","why":"priority 1, ready for 10 min, 64.0 GB of memory free, 0 workers expected"\}$' || fail "the log does not say what was handed out: $(log_of my-app)"
exits 0 "$COMMAND" status my-app
grep -qE 'fix     PR #40  waiting  10 min  handed to bot:abc [0-9]+ s ago, not started yet$' "$SANDBOX/said" || fail "a job that was handed out is not shown: $(cat "$SANDBOX/said")"

write_jobs crazy-diamond "$(job fix 41 ready 40)" "$(job fix 40 running)"
write_jobs moody-blues
run_one_turn
grep -q '"id":"fix-40".*"started"' "$HOME_FOLDER/handed.json" || fail "a job that runs did not count as started: $(cat "$HOME_FOLDER/handed.json")"
exits 0 "$COMMAND" status my-app
lists "crazy-diamond fix PR #40 running 10 min"
lists "crazy-diamond fix PR #41 waiting 10 min crazy-diamond fix of PR #40 goes first"
next 1

write_jobs crazy-diamond "$(job fix 41 ready 40)" "$(job fix 40 running "" true)"
run_one_turn
touch "$SCRIPTS/crazy-diamond/refuse"
next 1
says "No job may start now."
log_of my-app | grep -q '"event":"refused","bot":"bot:abc","id":"fix-41","why":".*exit code 3: it cannot start any more"' || fail "the log does not say what was refused: $(log_of my-app)"
rm "$SCRIPTS/crazy-diamond/refuse"
touch "$SCRIPTS/crazy-diamond/kill-once"
"$COMMAND" job next --bot bot:abc >"$SANDBOX/said" 2>&1 && fail "job next did not die: $(cat "$SANDBOX/said")"
[[ ! -s "$SANDBOX/said" ]] || fail "job next told the bot something before it died: $(cat "$SANDBOX/said")"
[[ ! -e "$SCRIPTS/crazy-diamond/kill-once" ]] || fail "take was not called"
exits 1 "$COMMAND" job next --bot bot:abc --peek
next 0
says "in this order: /crazy-diamond"
log_of my-app | grep -q '"event":"given_back","bot":"bot:abc","id":"fix-41"' || fail "the log does not say what came back: $(log_of my-app)"
next 1
write_jobs crazy-diamond
run_one_turn
if grep -q fix-41 "$HOME_FOLDER/handed.json"; then fail "a job that is gone is still handed out: $(cat "$HOME_FOLDER/handed.json")"; fi
echo "test-dark-factory: handing out jobs passed."

write_jobs crazy-diamond "$(job fix 60 ready)"
write_jobs moody-blues "$(job verify 61 ready)"
touch "$SCRIPTS/crazy-diamond/broken"
run_one_turn
exits 0 "$COMMAND" status my-app
grep -qE '  crazy-diamond  cannot be read, asked [0-9]+ s ago, last read [0-9]+ s ago$' "$SANDBOX/said" || fail "a station that failed is not shown: $(cat "$SANDBOX/said")"
says "my-app: the jobs of crazy-diamond cannot be read: scripts/crazy-diamond/jobs.py ended with exit code 1: the state is broken."
says "Fix: see what this says: cd $BOT_HOME && python3 scripts/crazy-diamond/jobs.py --home $BOT_HOME scan --look"
lists "1 moody-blues verify PR #61 next 10 min"
next 0
says "in this order: /moody-blues"
rm "$SCRIPTS/crazy-diamond/broken"
sed 's/^  harvest:/  harvest: {bot: "bot:other"}/' "$SANDBOX/right" >"$(config my-app)"
run_one_turn
exits 0 "$COMMAND" status my-app
says "my-app: the jobs of harvest cannot be read: no bot in $HOME/.orca/bots has the ID bot:other."
says "Fix: check the bot ID in config.yaml"
cp "$SANDBOX/right" "$(config my-app)"

free_memory 1
write_jobs moody-blues
rm "$HOME_FOLDER/handed.json"
run_one_turn
next 1
free_memory 64
said="$(python3 "$PACKAGE/../../orca/lib/machine_gate.py" worker --who x --look)" && fail "the other one does not see that dark-factory waits: $said"
[[ "$said" == *"another one has waited longer"* ]] || fail "machine_gate.py cannot read the line for workers: $said: $(cat "$SANDBOX/gate/worker-turn")"
# dark-factory wrote fix-60's priority (1), so a higher priority beats it while default (30) waits.
python3 "$PACKAGE/../../orca/lib/machine_gate.py" worker --who urgent --priority 0 --look >"$SANDBOX/said" || fail "higher priority did not beat dark-factory: $(cat "$SANDBOX/said")"
grep -q '"priority":1' "$SANDBOX/gate/worker-turn" || fail "worker-turn lacks job priority: $(cat "$SANDBOX/gate/worker-turn")"
next 0
python3 "$PACKAGE/../../orca/lib/machine_gate.py" worker --who x --look >"$SANDBOX/said" || fail "dark-factory did not leave the line: $(cat "$SANDBOX/said")"

# Reverse boundary: machine_gate.py writes priority 0, so dark-factory's priority-1 job waits behind it.
free_memory 1
exits 1 python3 "$PACKAGE/../../orca/lib/machine_gate.py" worker --who urgent --priority 0
free_memory 64
write_jobs crazy-diamond "$(job fix 62 ready)"
run_one_turn
next 1
says "No job may start now."
exits 0 "$COMMAND" status my-app
lists "crazy-diamond fix PR #62 waiting 10 min another one has waited longer for room"
exits 0 python3 "$PACKAGE/../../orca/lib/machine_gate.py" worker --who urgent --priority 0
write_jobs crazy-diamond
rm "$SANDBOX/gate/worker-turn"

# What the skill of a station does when it starts its worker, once the minute after the last start is over.
starts_worker() {
  sed 's/"until": [0-9.]*/"until": 0/' "$SANDBOX/gate/worker-turn" >"$SANDBOX/turn"
  cp "$SANDBOX/turn" "$SANDBOX/gate/worker-turn"
  exits 0 python3 "$PACKAGE/../../orca/lib/machine_gate.py" worker --who "$1"
}
free_memory 8
write_jobs crazy-diamond "$(job fix 70 ready)"
write_jobs moody-blues "$(job verify 71 ready)"
write_jobs aerosmith "$(job verify 72 ready)"
run_one_turn
next 0
says "in this order: /crazy-diamond, /moody-blues"
run_one_turn
starts_worker crazy-diamond
write_jobs crazy-diamond "$(job fix 70 running)"
run_one_turn
run_one_turn
starts_worker moody-blues
write_jobs moody-blues "$(job verify 71 running)"
run_one_turn
exits 1 python3 "$PACKAGE/../../orca/lib/machine_gate.py" worker --who x --look
grep -q '"waiting":{"dark-factory":' "$SANDBOX/gate/worker-turn" || fail "the job that is left does not wait in line: $(cat "$SANDBOX/gate/worker-turn")"
free_memory 64
write_jobs moody-blues
write_jobs aerosmith
rm "$HOME_FOLDER/handed.json"

# The answer gets too old, as when the PC slept. crazy-diamond has the job that waits.
our_since() {
  python3 -c 'import json, sys; t = json.load(open(sys.argv[1])); print(*(t[k].get("dark-factory", {}).get("since") for k in ("waiting", "no_room")))' "$SANDBOX/gate/worker-turn"
}
free_memory 1
write_jobs crazy-diamond "$(job fix 80 ready)"
run_one_turn
python3 - "$(jobs my-app)" "$SANDBOX/gate/worker-turn" <<'OLDER'
import json, sys

def older(value):
    if isinstance(value, list):
        return [older(v) for v in value]
    if isinstance(value, dict):
        return {k: v - 400 if k in ("read_at_seconds", "since", "asked") else older(v) for k, v in value.items()}
    return value

for path in sys.argv[1:]:
    with open(path) as file:
        value = older(json.load(file))
    with open(path, "w") as file:
        json.dump(value, file)
OLDER
since="$(our_since)"
[[ "$since" != *None* ]] || fail "dark-factory does not wait for room: $since"
rm "$BOT_HOME/calls"
touch "$SCRIPTS/crazy-diamond/hangs"
before="$(ran_at)"
start_server
wait_for "a question to the station with the old answer" is_asked crazy-diamond
has_saved() { [[ "$(ran_at)" != "$before" ]]; }
wait_for "a turn with the old answer" has_saved
equal "the place in the line while the answer is old" "$(our_since)" "$since"
stop_server
rm "$SCRIPTS/crazy-diamond/hangs"
run_one_turn
equal "the place in the line after the station answered again" "$(our_since)" "$since"
write_jobs crazy-diamond
run_one_turn
equal "the place in the line when no job waits any more" "$(our_since)" "None None"
free_memory 64
echo "test-dark-factory: a broken station, and the line for workers passed."

write_jobs crazy-diamond
write_jobs harvest "$TELL"
exits 0 "$COMMAND" factory add OWNER/second --bot bot:abc
says "It is paused"
exits 0 "$COMMAND" resume second
run_one_turn
rm "$BOT_HOME/calls"
next 0
says "in this order: /harvest"
next 1
run_one_turn
next 1
equal "the takes of a job without a repository" "$(grep ' take ' "$BOT_HOME/calls")" "harvest --home $BOT_HOME take tell in $BOT_HOME"
equal "the scans of a station that two boxes share" "$(grep -c '^harvest .* scan' "$BOT_HOME/calls")" 1
exits 0 "$COMMAND" pause second
exits 0 "$COMMAND" pause second
says "second is paused"
rm "$BOT_HOME/calls"
run_one_turn
equal "the scans of a station when one of its two boxes runs" "$(grep '^harvest ' "$BOT_HOME/calls")" "harvest --home $BOT_HOME scan in $BOT_HOME"
exits 0 "$COMMAND" pause my-app
rm "$BOT_HOME/calls"
run_one_turn
equal "the scans of a station when both its boxes are paused" "$(grep '^harvest ' "$BOT_HOME/calls")" "harvest --home $BOT_HOME scan --look in $BOT_HOME"
exits 0 "$COMMAND" resume my-app
exits 0 "$COMMAND" factory remove second

# aerosmith answers, and crazy-diamond does not.
write_jobs harvest
run_one_turn
write_jobs aerosmith "$(job fix 70 ready)"
rm -f "$HOME_FOLDER/handed.json" "$BOT_HOME/calls"
touch "$SCRIPTS/crazy-diamond/hangs"
before="$(ran_at)"
start_server
wait_for "a question to the station that does not answer" is_asked crazy-diamond
wait_for "the answer of the other station" grep -q '"id":"fix-70"' "$(jobs my-app)"
[[ "$(ran_at)" -gt "$before" ]] || fail "status does not see that the server runs while a station does not answer: $before, then $(ran_at)"
next 0
says "in this order: /aerosmith"
rm "$SCRIPTS/crazy-diamond/hangs"
stop_server
write_jobs aerosmith
run_one_turn
echo "test-dark-factory: a station that does not answer holds up no other passed."

# A harvest that takes 3 s, and what its bot hears of it.
set_harvest() { sed "s/^  harvest:/  harvest: {$1}/; s/^  crazy-diamond:/  crazy-diamond: {every: 1s}/" "$SANDBOX/right" >"$(config my-app)"; }
write_jobs harvest "$TELL"
write_jobs crazy-diamond "$(job fix 70 ready)"
rm "$HOME_FOLDER/handed.json"
echo 3 >"$SCRIPTS/harvest/seconds"
set_harvest "timeout: 1s"
run_one_turn
exits 0 "$COMMAND" status my-app
says "my-app: the jobs of harvest cannot be read: scripts/harvest/jobs.py did not end within 1 s."
says "Fix: give it more time in config.yaml, as in \`harvest: {timeout: 2s}\`. If that does not help, see what this says: cd $BOT_HOME"
before="$(files)"
exits 0 "$COMMAND" job next --bot bot:abc --peek
says "harvest did not answer within 1 s"
equal "the files after a peek at a late station" "$(files)" "$before"
exits 1 "$COMMAND" job next --bot bot:other --peek
next 0
says "orca bot item list --link '$(config my-app)'"
says "Recommend \`timeout: 2s\` for harvest in $(config my-app)"
says "in this order: /crazy-diamond"
write_jobs crazy-diamond
run_one_turn
exits 1 "$COMMAND" job next --bot bot:abc --peek
next 1
set_harvest "timeout: 2s"
run_one_turn
exits 0 "$COMMAND" job next --bot bot:abc --peek
next 0
says "Recommend \`timeout: 4s\` for harvest"
silent_on "Run these skills"
next 1

# The owner sets a longer timeout before the bot hears of the short one.
write_jobs harvest
set_harvest "timeout: 1s"
run_one_turn
exits 0 "$COMMAND" job next --bot bot:abc --peek
says "harvest did not answer within 1 s"
set_harvest "timeout: 20s"
exits 1 "$COMMAND" job next --bot bot:abc --peek
run_one_turn
exits 0 "$COMMAND" status my-app
silent_on "the jobs of harvest cannot be read"
exits 1 "$COMMAND" job next --bot bot:abc --peek
next 1
write_jobs harvest "$TELL"

# A longer timeout counts at once, while the server runs and long before the next question is due.
rm "$BOT_HOME/calls"
set_harvest "every: 1h, timeout: 1s"
start_server
harvest_is_late() { "$COMMAND" status my-app | grep -qF "scripts/harvest/jobs.py did not end within 1 s."; }
harvest_answers() { ! "$COMMAND" status my-app | grep -qF "the jobs of harvest cannot be read"; }
wait_for "harvest being too late" harvest_is_late
set_harvest "every: 1h, timeout: 20s"
wait_for "the answer of harvest after its timeout got longer" harvest_answers
sleep 3
stop_server
equal "the questions to harvest before and after its timeout got longer" "$(grep -c '^harvest ' "$BOT_HOME/calls")" 2

rm -f "$SCRIPTS/harvest/asking" "$SCRIPTS/harvest/asked-twice" "$BOT_HOME/calls"
set_harvest "every: 1s, timeout: 20s"
start_server
is_asked_thrice() { [[ "$(grep -c "^$1 " "$BOT_HOME/calls" 2>/dev/null || true)" == 3 ]]; }
wait_for "the third question to harvest" is_asked_thrice harvest
stop_server
[[ ! -e "$SCRIPTS/harvest/asked-twice" ]] || fail "a station was asked while it still answered"
quick="$(grep -c '^crazy-diamond ' "$BOT_HOME/calls")"
[[ "$quick" -ge 5 ]] || fail "a slow harvest held up crazy-diamond, which was asked $quick times in 6 s: $(cat "$BOT_HOME/calls")"
equal "the questions to a station that is asked once a minute" "$(grep -c '^aerosmith ' "$BOT_HOME/calls")" 1
next 0
says "in this order: /harvest"
rm "$SCRIPTS/harvest/seconds"
cp "$SANDBOX/right" "$(config my-app)"
echo "test-dark-factory: a slow station passed."

echo '[{"bot": ' >"$HOME_FOLDER/handed.json"
next 1
says "$HOME_FOLDER/handed.json is broken"
silent_on "No job may start now."
rm "$HOME_FOLDER/handed.json"
echo "test-dark-factory: a job without a repository and a broken handed.json passed."

if [[ "$(id -u)" -ne 0 ]]; then
  before="$(cat "$HOME_FOLDER/state.json")"
  chmod 000 "$HOME_FOLDER/state.json"
  start_server
  wait_for "a word about a state that cannot be read" grep -q "this turn failed" "$SANDBOX/serve.log"
  stop_server
  chmod 600 "$HOME_FOLDER/state.json"
  equal "the state after a turn that failed" "$(cat "$HOME_FOLDER/state.json")" "$before"
fi

# The memory of this Mac itself, which `status` gives as the reason why a job waits for room.
if [[ "$(uname -s)" == Darwin ]]; then
  cat >"$SANDBOX/free.py" <<'FREE'
import re, subprocess, sys

sys.path.insert(0, sys.argv[1])
import machine_gate

before = machine_gate.read_memory().free
status = subprocess.run([sys.argv[2], "status"], capture_output=True, text=True, check=True).stdout
after = machine_gate.read_memory().free
shown = re.search(r"([0-9.]+) GB of memory free", status)
if not shown or not min(before, after) / 2 ** 30 - 0.5 < float(shown[1]) < max(before, after) / 2 ** 30 + 0.5:
    sys.exit(f"machine_gate.py reads {before} and {after} bytes, and status says: {status}")
print(f"machine_gate.py reads {before / 2 ** 30:.2f} and {after / 2 ** 30:.2f} GB, and status says {shown[0]}")
FREE
  for station in aerosmith moody-blues crazy-diamond; do
    write_jobs "$station" "$(job verify "${#station}1" ready)" "$(job verify "${#station}2" ready)" "$(job verify "${#station}3" ready)" "$(job verify "${#station}4" ready)"
  done
  run_one_turn
  env -u DARK_FACTORY_GATE_PROC python3 "$SANDBOX/free.py" "$PACKAGE/../../orca/lib" "$COMMAND" || fail "the free memory of this Mac is wrong"
  echo "test-dark-factory: the free memory of this Mac passed."
fi
echo "test-dark-factory: all passed."
