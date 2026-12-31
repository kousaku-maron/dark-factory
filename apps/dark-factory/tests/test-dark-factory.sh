#!/usr/bin/env bash
set -euo pipefail

# Tests dark-factory with stand-ins for gh, systemctl, and loginctl. Without Blood it checks only the style of src/ and
# what setup.sh says.
#
#   ./apps/dark-factory/tests/test-dark-factory.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/../../../dev/lib/system-bash.sh"
PACKAGE="$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)"
STYLE="$SCRIPT_DIR/../../../orca/automations/moody-blues/tests/check-blood-style.awk"
version="$(sed -n 's/^ *toolchain: "\(.*\)"$/\1/p' "$PACKAGE/package.blood")"
BLOOD="${DARK_FACTORY_BLOOD:-$HOME/.blood/toolchains/v$version/blood}"
SANDBOX="$(mktemp -d)"
server=""
stop_server() {
  [[ -n "$server" ]] || return 0
  kill -9 "$server" 2>/dev/null || true
  wait "$server" 2>/dev/null || true
  server=""
}
trap 'stop_server; rm -rf "${SANDBOX:?}"' EXIT
export HOME="$SANDBOX/home" XDG_CACHE_HOME="$SANDBOX/cache" XDG_CONFIG_HOME="$SANDBOX/config" TMPDIR="$SANDBOX/tmp"
mkdir -p "$HOME" "$TMPDIR" "$SANDBOX/bin"
unset DARK_FACTORY_BLOOD DARK_FACTORY_HOME DARK_FACTORY_SERVICE

# shellcheck source=bot-fixtures.sh
. "$SCRIPT_DIR/bot-fixtures.sh"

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
cp -R "$PACKAGE/package.blood" "$PACKAGE/package.lock" "$PACKAGE/src" "$PACKAGE/tests" "$SANDBOX/package/"
# With an empty cache Blood gets its yaml package from GitHub, so this needs the network.
(cd "$SANDBOX/package" && "$BLOOD" test --engine native)

export SANDBOX PATH="$SANDBOX/bin:$PATH"
CALLS="$SANDBOX/calls"
cat >"$SANDBOX/bin/gh" <<'FAKE'
#!/bin/sh
echo "gh $*" >>"$SANDBOX/calls"
if [ -e "$SANDBOX/logged-out" ]; then echo "To get started with GitHub CLI, please run:  gh auth login" >&2; exit 4; fi
if [ -e "$SANDBOX/remove-gone" ]; then mv "$HOME/.dark-factory/factories/gone" "$SANDBOX/removed"; rm "$SANDBOX/remove-gone"; fi
case "$*" in *repos/OWNER/gone*) echo "gh: Not Found (HTTP 404)" >&2; exit 1 ;; esac
echo "OWNER/my-app"
FAKE
cat >"$SANDBOX/bin/systemctl" <<'FAKE'
#!/bin/sh
echo "systemctl $*" >>"$SANDBOX/calls"
if [ -e "$SANDBOX/no-manager" ]; then echo "Failed to connect to bus" >&2; exit 1; fi
FAKE
cat >"$SANDBOX/bin/loginctl" <<'FAKE'
#!/bin/sh
echo "loginctl $*" >>"$SANDBOX/calls"
if [ "$1" = show-user ]; then if [ -e "$SANDBOX/linger" ]; then echo yes; else echo no; fi; exit 0; fi
if [ -e "$SANDBOX/linger-refused" ]; then echo "Access denied" >&2; exit 1; fi
touch "$SANDBOX/linger"
FAKE
chmod +x "$SANDBOX/bin/"*
called() { grep -qxF -- "$1" "$CALLS" || fail "expected the call '$1' in: $(cat "$CALLS")"; }
not_called() { if grep -qF -- "$1" "$CALLS"; then fail "did not expect '$1' in: $(cat "$CALLS")"; fi; }

HOME_FOLDER="$HOME/.dark-factory"
COMMAND="$HOME_FOLDER/bin/dark-factory"
UNIT="$XDG_CONFIG_HOME/systemd/user/dark-factory.service"
installed() { ls -l "$COMMAND" | cut -c1-10; cksum "$COMMAND" "$UNIT"; ls -A "$HOME_FOLDER/bin" "${UNIT%/*}"; }

: >"$CALLS"
touch "$SANDBOX/linger-refused"
exits 1 "$PACKAGE/setup.sh"
says "sudo loginctl enable-linger $(id -un)"
rm "$SANDBOX/linger-refused"
[[ -x "$COMMAND" ]] || fail "the command is not there or cannot be run"
grep -qxF "ExecStart=\"$COMMAND\" serve" "$UNIT" || fail "the unit does not start $COMMAND: $(cat "$UNIT")"
grep -qF "Environment=\"PATH=$SANDBOX/bin:" "$UNIT" || fail "the unit does not find gh: $(cat "$UNIT")"
first="$(installed)"
: >"$CALLS"
exits 0 "$COMMAND" setup
says "$COMMAND status"
equal "the files after a second setup" "$(installed)" "$first"
called "systemctl --user daemon-reload"
called "systemctl --user enable dark-factory"
called "systemctl --user restart dark-factory"
called "loginctl enable-linger $(id -un)"
touch "$SANDBOX/no-manager"
exits 1 "$COMMAND" setup
says "systemd=true"
rm "$SANDBOX/no-manager"
"$PACKAGE/setup.sh" --build "$SANDBOX/built"
exits 0 "$SANDBOX/built" help
echo "test-dark-factory: setup passed."

ran_at() { sed -n 's/^{"ran_at_seconds":\([0-9]*\).*/\1/p' "$HOME_FOLDER/state.json" 2>/dev/null || true; }
run_one_turn() {
  local before tries=0
  before="$(ran_at)"
  : >"$CALLS"
  sleep 1
  "$COMMAND" serve 2>"$SANDBOX/serve.log" &
  server=$!
  while [[ "$(ran_at)" == "$before" ]]; do
    tries=$((tries + 1))
    [[ "$tries" -le 100 ]] || fail "the server made no turn in 10 s: $(cat "$SANDBOX/serve.log")"
    sleep 0.1
  done
  stop_server
}
config() { echo "$HOME_FOLDER/factories/$1/config.yaml"; }
jobs() { echo "$HOME_FOLDER/factories/$1/jobs.json"; }
asks() { called "gh api --method GET repos/$1 --jq .full_name"; }

make_bot
exits 0 "$COMMAND" status
says "The server never ran."
says "Fix: $COMMAND setup"
exits 0 "$COMMAND" factory add OWNER/my-app --bot bot:abc
says "$(config my-app)"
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
  says "$(config my-app):7:3: there is no station \"harvst\""
  says "goes on with the last right config"
  says "never: does not run"
  says "$(config never):2:1: there is no item \"bots\""
done
sed 's/^bots:/bot:/' "$SANDBOX/wrong" >"$(config never)"
cp "$SANDBOX/right" "$(config my-app)"
run_one_turn
asks OWNER/never
exits 0 "$COMMAND" status
silent_on "Problems"

lists() {
  tr -s ' ' <"$SANDBOX/said" | grep -qE "^ $1 $2 $3 $4( [0-9]+ days)? ?$5\$" || fail "expected the job '$*' in: $(cat "$SANDBOX/said")"
}
give_the_bot_work
before="$(bot_files)"
run_one_turn
equal "the homes of the bots after a turn" "$(bot_files)" "$before"
exits 0 "$COMMAND" status my-app
lists aerosmith repair "issue #5" running ""
lists aerosmith repair "issue #6" waiting "queued for a worker"
lists moody-blues verify "PR #41" running ""
lists moody-blues verify "PR #42" waiting "its checks still run"
lists crazy-diamond fix "PR #41" running ""
lists crazy-diamond fix "PR #42" waiting "queued for a worker"
lists crazy-diamond fix "PR #44" asking "1 question to you"
lists harvest settle "issue #8" running ""
lists harvest settle "issue #9" waiting "- issue left open"
says "harvest        1 job names only a ticket"
silent_on "#7"
silent_on "#43"
silent_on "Problems"

echo '{"prs": ' >"$STATES/crazy-diamond/heads.json"
rm "$STATES/crazy-diamond/outlook.json" "$STATES/aerosmith/state.json"
sed 's/^  harvest:/  harvest: {bot: "bot:other"}/' "$SANDBOX/right" >"$(config my-app)"
before="$(bot_files)"
run_one_turn
equal "the homes of the bots after a turn with broken files" "$(bot_files)" "$before"
exits 0 "$COMMAND" status my-app
says "aerosmith      cannot be read"
says "my-app: the jobs of aerosmith cannot be read: $STATES/aerosmith/state.json: it is not there."
says "Fix: see whether the Automation aerosmith of bot:abc runs"
lists moody-blues verify "PR #41" running ""
lists crazy-diamond fix "PR #41" running ""
says "crazy-diamond  cannot be read in part"
says "$STATES/crazy-diamond/heads.json: it is not JSON."
says "$STATES/crazy-diamond/outlook.json: it is not there; crazy-diamond takes it away while it works"
says "my-app: the jobs of harvest cannot be read: $BOTS: no bot there has the ID bot:other."
says "Fix: check the bot ID in config.yaml"
rm "$BOT_HOME/config/automations/moody-blues.yaml"
echo '{"ran_at"' >"$(jobs never)"
exits 0 "$COMMAND" status never
says "  jobs: not read yet"
run_one_turn
exits 0 "$COMMAND" status my-app
says "moody-blues    cannot be read"
says "$BOT_HOME/config/automations/moody-blues.yaml: it is not there."
echo "test-dark-factory: the jobs passed."

if [[ "$(id -u)" -ne 0 ]]; then
  before="$(cat "$HOME_FOLDER/state.json")"
  chmod 000 "$HOME_FOLDER/state.json"
  : >"$CALLS"
  "$COMMAND" serve 2>"$SANDBOX/serve.log" &
  server=$!
  for _ in $(seq 100); do [[ ! -s "$SANDBOX/serve.log" ]] || break; sleep 0.1; done
  stop_server
  grep -q "this turn failed" "$SANDBOX/serve.log" || fail "a state that cannot be read is not said: $(cat "$SANDBOX/serve.log")"
  chmod 600 "$HOME_FOLDER/state.json"
  equal "the state after a turn that failed" "$(cat "$HOME_FOLDER/state.json")" "$before"
fi
echo "test-dark-factory: all passed."
