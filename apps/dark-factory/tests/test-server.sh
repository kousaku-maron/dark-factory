#!/usr/bin/env bash
set -euo pipefail

# Builds dark-factory, installs it from releases in a folder, and tests `serve`, `serve --supervise`, and `update` with
# real processes and a stand-in for gh.
#
#   ./apps/dark-factory/tests/test-server.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/../../../dev/lib/system-bash.sh"
PACKAGE="$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)"
version="$(sed -n 's/^ *toolchain: "\(.*\)"$/\1/p' "$PACKAGE/workspace.blood")"
BLOOD="${DARK_FACTORY_BLOOD:-$HOME/.blood/toolchains/v$version/blood}"
if [[ ! -x "$BLOOD" ]]; then
  echo "test-server: SKIPPED, because there is no Blood at $BLOOD."
  exit 0
fi
SANDBOX="$(mktemp -d)"
sessions=""
# A call goes on without its server, in a process group of its own but in the session that `start` made, and could write into
# the sandbox while it is deleted. pkill ends with 1 when it finds no process.
nothing_runs() {
  local session got left=0
  for session in $sessions; do
    got=0
    pkill -9 -s "$session" || got=$?
    [[ "$got" -eq 1 ]] || left=1
  done
  [[ "$left" -eq 0 ]]
}
trap 'wait_for 20 "the end of every server and of its calls" nothing_runs; rm -rf "${SANDBOX:?}"' EXIT
export HOME="$SANDBOX/home" SANDBOX XDG_CACHE_HOME="$SANDBOX/cache" TMPDIR="$SANDBOX/tmp" DARK_FACTORY_BLOOD="$BLOOD"
export DARK_FACTORY_GATE_DIR="$SANDBOX/gate" DARK_FACTORY_RELEASES="file://$SANDBOX/releases"
unset DARK_FACTORY_HOME
mkdir -p "$HOME" "$TMPDIR" "$SANDBOX/bin"
export PATH="$SANDBOX/bin:$HOME/.local/bin:$PATH"
ROOT="$HOME/.dark-factory"
ARCHIVE=dark-factory-linux-x86_64.tar.gz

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
wait_for() { # wait_for SECONDS WHAT COMMAND...
  local tries=$(($1 * 10)) what="$2"
  shift 2
  until "$@"; do
    tries=$((tries - 1))
    [[ "$tries" -gt 0 ]] || fail "it took too long: $what: $(cat "$SANDBOX/serve.log")"
    sleep 0.1
  done
}
server_pid() { sed -n 's/^{"pid":\([0-9]*\).*/\1/p' "$ROOT/server.json" 2>/dev/null || true; }
runs() { [[ -n "$1" ]] && kill -0 "$1" 2>/dev/null; }
ended() { ! runs "$1"; }
another_server_than() { local now; now="$(server_pid)"; [[ "$now" != "$1" ]] && runs "$now"; }
shows() { dark-factory status >"$SANDBOX/said" 2>&1 && grep -qF -- "$1" "$SANDBOX/said"; }
logged() { grep -qF -- "$1" "$SANDBOX/serve.log"; }
start() { # start ARGUMENT...: as a terminal does, where Ctrl+C reaches the command, and in a session of its own. Sets $started.
  python3 -c 'import os, signal, sys; os.setsid(); signal.signal(signal.SIGINT, signal.SIG_DFL); os.execvp("dark-factory", ["dark-factory", *sys.argv[1:]])' "$@" >"$SANDBOX/serve.log" 2>&1 &
  started=$!
  sessions="$sessions $started"
}
NEWEST="$SANDBOX/releases/latest/download"
release() { # release VERSION: the same program as another version, and the newest
  mkdir -p "$NEWEST" "$SANDBOX/releases/download/v$1"
  echo "$1" >"$SANDBOX/version/VERSION"
  tar -czf "$NEWEST/$ARCHIVE" -C "$SANDBOX/version" dark-factory install.sh VERSION
  (cd "$NEWEST" && sha256sum "$ARCHIVE" >"$ARCHIVE.sha256")
  cp "$NEWEST/"* "$SANDBOX/releases/download/v$1/"
}

printf '#!/bin/sh\ncase "$*" in *"viewer { login }"*) echo '\''{"cost": 1, "page": {"more": false}, "nodes": [{"viewer": "owner", "default_branch": "main", "visibility": "PRIVATE"}]}'\'' ;; "api graphql"*) echo '\''{"cost": 1, "page": {"more": false, "cursor": null}, "nodes": []}'\'' ;; *) echo OWNER/my-app ;; esac\n' >"$SANDBOX/bin/gh"
chmod +x "$SANDBOX/bin/gh"
"$PACKAGE/build.sh" "$SANDBOX/built"
mkdir "$SANDBOX/version"
tar -xzf "$SANDBOX/built/$ARCHIVE" -C "$SANDBOX/version"
equal "the version of what build.sh built" "$("$SANDBOX/version/dark-factory" version)" "$(cat "$PACKAGE/VERSION")"
release 0.1.0
exits 1 "$SANDBOX/version/dark-factory" update
says "there is nothing to update"
exits 0 sh "$SANDBOX/built/install.sh"
exits 0 dark-factory factory add OWNER/my-app --bot bot:abc
CONFIG="$ROOT/factories/my-app/config.yaml"
cp "$CONFIG" "$SANDBOX/right"
exits 0 dark-factory status
says "The server never ran."

start serve
first=$started
wait_for 20 "the server that a person started" logged "Looked at 1 box."
logged "dark-factory 0.1.0 looks at each box once a minute. Ctrl+C stops it." || fail "serve does not say that it runs: $(cat "$SANDBOX/serve.log")"
wait_for 20 "the state of the server" shows "Server: version 0.1.0, last ran at"
exits 3 dark-factory serve
says "another server (pid $first) runs already for $ROOT. One is enough."
runs "$first" || fail "a second serve ended the first"
exits 0 dark-factory update
says "dark-factory 0.1.0 is installed already."
silent_on "Ctrl+C"
release 0.2.0
exits 0 dark-factory update
says "dark-factory 0.2.0 is installed and replaces 0.1.0."
says "Stop it with Ctrl+C, then run: $ROOT/bin/dark-factory serve"
runs "$first" || fail "update ended the server that a person started"
exits 0 dark-factory status
says "The server still runs version 0.1.0, and 0.2.0 is installed."
kill -INT "$first"
wait_for 5 "the end after Ctrl+C" ended "$first"
exits 0 dark-factory status
silent_on "still runs"
echo "test-server: a server that a person starts passed."

# A station that does not answer, so that its process outlives a killed server.
mkdir -p "$HOME/.orca/bots/a/scripts/crazy-diamond"
echo '{"id": "abc"}' >"$HOME/.orca/bots/a/bot.json"
cat >"$HOME/.orca/bots/a/scripts/crazy-diamond/jobs.py" <<'FAKE'
import os, time
with open(os.environ["SANDBOX"] + "/scans", "a") as scans:
    print(os.getpid(), file=scans)
time.sleep(50)
FAKE
start serve --supervise
supervisor=$started
wait_for 20 "the server of the supervisor" shows "Server: version 0.2.0, last ran at"
wait_for 20 "a question to the station" test -s "$SANDBOX/scans"
exits 1 dark-factory serve --supervise
says "another \`serve --supervise\` runs already"
before="$(server_pid)"
[[ "$before" != "$supervisor" ]] || fail "the supervisor is its own server"
kill -9 "$before"
wait_for 10 "the server after it was killed" another_server_than "$before"
logged "the server failed: signal 9 ended it. It starts again in 1 s." || fail "the supervisor does not say why it starts again: $(cat "$SANDBOX/serve.log")"
before="$(server_pid)"
release 0.3.0
exits 0 dark-factory update
says "The server changes to it by itself within seconds."
wait_for 20 "the server of the new version" shows "Server: version 0.3.0, last ran at"
equal "the versions" "$(ls "$ROOT/versions")" 0.3.0
ended "$before" || fail "the old server still runs"
runs "$supervisor" || fail "the supervisor did not go on as the new version"
exits 0 dark-factory status
silent_on "is installed."
cmp "$CONFIG" "$SANDBOX/right" || fail "update changed the settings of a box"

# Back to the version before, and to the newest again.
exits 0 dark-factory update 0.2.0
says "dark-factory 0.2.0 is installed and replaces 0.3.0."
wait_for 20 "the server of the version before" shows "Server: version 0.2.0, last ran at"
exits 0 dark-factory version
equal "the installed version" "$(cat "$SANDBOX/said")" 0.2.0
exits 0 dark-factory update
wait_for 20 "the server of the newest version again" shows "Server: version 0.3.0, last ran at"

# A version that cannot read the settings of now, and a download that fails.
before="$(server_pid)"
release 0.4.0
sed 's/^  harvest:/  harvst:/' "$SANDBOX/right" >"$CONFIG"
exits 1 dark-factory update
says "version 0.4.0 cannot be used here: dark-factory: wrong settings:"
says "$CONFIG:8:3: there is no station \"harvst\""
says "The installed version 0.3.0 stays."
cp "$SANDBOX/right" "$CONFIG"
rm "$NEWEST/$ARCHIVE"
exits 1 dark-factory update
says "could not be fetched"
sleep 2
equal "the server after updates that failed" "$(server_pid)" "$before"
runs "$before" || fail "an update that failed ended the server"

kill -9 "$supervisor"
start serve --supervise
wait_for 30 "the end of a server whose supervisor is another one now" ended "$before"
wait_for 30 "the server of the new supervisor" another_server_than "$before"
before="$(server_pid)"
kill -9 "$started"
wait_for 10 "the end of a server without its supervisor" ended "$before"
echo "test-server: a server with a supervisor passed."

rm "$ROOT/server.json"
mkdir "$ROOT/server.json"
start serve --supervise
wait_for 90 "the supervisor to give up" ended "$started"
wait "$started" || fail "the supervisor that gave up did not end with 0, so systemd would start it again"
logged "It starts again in 16 s." || fail "the waits did not get longer: $(cat "$SANDBOX/serve.log")"
exits 0 dark-factory status
says "it failed 6 times within 15 min, and the last time it ended with code 1."
rmdir "$ROOT/server.json"
start serve
wait_for 20 "a server after the supervisor gave up" logged "Looked at 1 box."
exits 0 dark-factory status
silent_on "gave up"
echo "test-server: all passed."
