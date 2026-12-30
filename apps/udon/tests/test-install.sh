#!/usr/bin/env bash
set -euo pipefail

# Tests install.sh with a stand-in for Blood that only writes down that it was called.
#
#   ./apps/udon/tests/test-install.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/../../../dev/lib/system-bash.sh"
SANDBOX="$(mktemp -d)"
trap 'rm -rf "${SANDBOX:?}"' EXIT
export HOME="$SANDBOX/home" XDG_CACHE_HOME="$SANDBOX/cache" TMPDIR="$SANDBOX/tmp"
mkdir -p "$HOME" "$TMPDIR"
unset UDON_BLOOD UDON_HOME

fail() { echo "FAIL: $*" >&2; exit 1; }
equal() { [[ "$2" == "$3" ]] || fail "$1: expected '$3', got '$2'"; }

COPY="$SANDBOX/udon"
mkdir "$COPY"
cp -R "$SCRIPT_DIR/../package.blood" "$SCRIPT_DIR/../install.sh" "$SCRIPT_DIR/../src" "$COPY/"
mkdir "$COPY/tests"
BUILT="$HOME/.local/share/udon"
CALLS="$SANDBOX/calls"
export CALLS
: >"$CALLS"

# blood VERSION [SAYS]: puts a stand-in where the toolchain of VERSION belongs, which says that it is SAYS.
blood() {
  local dir="$HOME/.blood/toolchains/v$1"
  mkdir -p "$dir"
  cat >"$dir/blood" <<FAKE
#!/bin/sh
if [ "\$1" = --version ]; then echo "blood ${2:-$1} (stand-in)"; exit 0; fi
[ "\$1 \$2" = "build -o" ] || exit 9
echo build >>"\$CALLS"
[ -z "\${SLOW:-}" ] || sleep 1
echo half >"\$3"
[ -z "\${BROKEN:-}" ] || exit 1
printf '#!/bin/sh\necho udon\n' >"\$3"
FAKE
  chmod +x "$dir/blood"
}
builds() { wc -l <"$CALLS" | tr -d ' '; }
set_version() { sed "s/toolchain: \".*\"/toolchain: \"$1\"/" "$COPY/package.blood" >"$SANDBOX/new" && mv "$SANDBOX/new" "$COPY/package.blood"; }
# exits CODE COMMAND...: keeps what it says in $SANDBOX/said.
exits() {
  local want="$1" got=0
  shift
  "$@" >"$SANDBOX/out" 2>"$SANDBOX/said" || got=$?
  equal "the exit code" "$got" "$want"
  equal "stdout of a failure" "$(cat "$SANDBOX/out")" ""
}

set_version 1.2.3

exits 2 "$COPY/install.sh"
grep -q "needs Blood 1.2.3 .* found none" "$SANDBOX/said" || fail "a missing Blood: $(cat "$SANDBOX/said")"
blood 1.2.3 1.2.4
exits 2 "$COPY/install.sh"
grep -q "needs Blood 1.2.3 .* found 1.2.4" "$SANDBOX/said" || fail "another Blood: $(cat "$SANDBOX/said")"
blood 1.2.3
BROKEN=1 exits 3 "$COPY/install.sh"
[[ ! -e "$BUILT" ]] || fail "a failed build left $(find "$BUILT")"
equal "what is left in the temporary folder" "$(ls "$TMPDIR")" ""

: >"$CALLS"
path="$("$COPY/install.sh" --path)"
equal "the builds of --path" "$(builds)" 0
[[ ! -e "$BUILT" ]] || fail "--path made $BUILT"
equal "the path of the build" "$("$COPY/install.sh")" "$path"
equal "the built command" "$("$path")" udon
equal "the path of a second call" "$("$COPY/install.sh")" "$path"
echo "// a test" >"$COPY/tests/queue_tests.blood"
equal "the path after a changed test" "$("$COPY/install.sh")" "$path"
equal "the builds of one source" "$(builds)" 1

echo "// changed" >>"$COPY/src/queue.blood"
changed="$("$COPY/install.sh")"
[[ "$changed" != "$path" ]] || fail "a changed source has the path of the old one"
equal "the builds after a changed source" "$(builds)" 2
[[ -x "$path" && -x "$changed" ]] || fail "a command is gone"

blood 1.2.4
set_version 1.2.4
newer="$("$COPY/install.sh")"
[[ "$newer" != "$changed" ]] || fail "another toolchain has the path of the old one"
equal "the builds after another toolchain" "$(builds)" 3

echo "// changed again" >>"$COPY/src/queue.blood"
SLOW=1 "$COPY/install.sh" >"$SANDBOX/one" &
SLOW=1 "$COPY/install.sh" >"$SANDBOX/two"
wait $!
equal "the paths of two calls at once" "$(cat "$SANDBOX/one")" "$(cat "$SANDBOX/two")"
path="$(cat "$SANDBOX/one")"
equal "the command after two calls at once" "$("$path")" udon
equal "the files after two calls at once" "$(ls "$(dirname -- "$path")")" udon
equal "what is left in the temporary folder" "$(ls "$TMPDIR")" ""

elsewhere="$(UDON_HOME="$SANDBOX/else where" UDON_BLOOD="$HOME/.blood/toolchains/v1.2.4/blood" "$COPY/install.sh")"
[[ "$elsewhere" == "$SANDBOX/else where/"*/udon && -x "$elsewhere" ]] || fail "UDON_HOME is not used: $elsewhere"
exits 1 "$COPY/install.sh" --paths
echo "test-install: all passed."
