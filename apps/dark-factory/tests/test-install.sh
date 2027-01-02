#!/usr/bin/env bash
set -euo pipefail

# Tests install.sh with releases in a folder and a stand-in for the program, so it needs no Blood.
#
#   ./apps/dark-factory/tests/test-install.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/../../../dev/lib/system-bash.sh"
INSTALL="$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)/install.sh"
SANDBOX="$(mktemp -d)"
trap 'rm -rf "${SANDBOX:?}"' EXIT
export HOME="$SANDBOX/a home" SANDBOX TMPDIR="$SANDBOX/tmp"
mkdir -p "$HOME" "$TMPDIR" "$SANDBOX/bin" "$SANDBOX/elsewhere"
unset DARK_FACTORY_HOME DARK_FACTORY_RELEASES
case "$(uname -s) $(uname -m)" in
  "Linux x86_64") ARCHIVE=dark-factory-linux-x86_64.tar.gz ;;
  "Darwin arm64") ARCHIVE=dark-factory-macos-arm64.tar.gz ;;
  *) ARCHIVE="" ;;
esac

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

printf '#!/bin/sh\n[ "$1" = -m ] && echo x86_64 || echo Darwin\n' >"$SANDBOX/bin/uname"
chmod +x "$SANDBOX/bin/uname"
exits 1 env PATH="$SANDBOX/bin:$PATH" sh "$INSTALL"
says "on Linux with x86-64 and on macOS with Apple silicon only, and this is Darwin x86_64."
equal "what a refusal leaves" "$(ls -A "$HOME")" ""
rm "$SANDBOX/bin/uname"
if [[ -z "$ARCHIVE" ]]; then
  echo "test-install: SKIPPED the rest, because install.sh does not run on this system."
  exit 0
fi

# Nothing of this may run.
for name in systemctl loginctl; do
  printf '#!/bin/sh\necho "%s $*" >>"$SANDBOX/forbidden"\n' "$name" >"$SANDBOX/bin/$name"
  chmod +x "$SANDBOX/bin/$name"
done
CLEAN_PATH="$SANDBOX/bin:$PATH"
export PATH="$SANDBOX/bin:$HOME/.local/bin:$PATH"

RELEASES="$SANDBOX/releases"
NEWEST="$RELEASES/latest/download"
export DARK_FACTORY_RELEASES="file://$RELEASES"
release() { # release VERSION [EXIT CODE OF CHECK]: a new newest release, as GitHub Releases shows it
  rm -rf "${SANDBOX:?}/version"
  mkdir -p "$SANDBOX/version/stations" "$NEWEST" "$RELEASES/download/v$1"
  cat >"$SANDBOX/version/dark-factory" <<FAKE
#!/bin/sh
echo "$1 \$*" >>"\$SANDBOX/calls"
echo "version $1 says \$*"
[ "\$1" != check ] || exit ${2:-0}
FAKE
  chmod +x "$SANDBOX/version/dark-factory"
  cp "$INSTALL" "$SANDBOX/version/"
  echo "$1" >"$SANDBOX/version/VERSION"
  echo "$1" >"$SANDBOX/version/stations/version"
  tar -czf "$NEWEST/$ARCHIVE" -C "$SANDBOX/version" dark-factory install.sh VERSION stations
  (cd "$NEWEST" && sha256sum "$ARCHIVE" >"$ARCHIVE.sha256")
  cp "$NEWEST/"* "$RELEASES/download/v$1/"
}
ROOT="$HOME/.dark-factory"
files() { (cd "$HOME" && find . ! -name .lock | sort && find . -type f ! -name .lock -exec cksum {} + | sort && readlink .local/bin/dark-factory .dark-factory/bin/dark-factory .dark-factory/current); }
runs() { # runs VERSION: the command and the stations are both of this version
  exits 0 dark-factory status
  says "version $1 says status"
  equal "the version of the stations" "$(cat "$ROOT/current/stations/version")" "$1"
  equal "the link current" "$(readlink "$ROOT/current")" "versions/$1"
}

release 0.1.0
echo "# mine" >"$HOME/.bashrc"
exits 0 sh "$INSTALL"
says "dark-factory 0.1.0 is installed."
says "No server was started."
says "  dark-factory factory add OWNER/REPO --bot ID"
silent_on "PATH"
equal "what was called" "$(cat "$SANDBOX/calls")" "0.1.0 check"
equal "what is there" "$(cd "$HOME" && find . ! -type d | LC_ALL=C sort)" "./.bashrc
./.dark-factory/bin/dark-factory
./.dark-factory/current
./.dark-factory/versions/.lock
./.dark-factory/versions/0.1.0/VERSION
./.dark-factory/versions/0.1.0/dark-factory
./.dark-factory/versions/0.1.0/install.sh
./.dark-factory/versions/0.1.0/stations/version
./.local/bin/dark-factory"
cd "$SANDBOX/elsewhere"
runs 0.1.0
first="$(files)"
exits 0 sh "$INSTALL"
says "dark-factory 0.1.0 is installed already."
equal "the files after a second run" "$(files)" "$first"
: >"$ROOT/versions/0.1.0/dark-factory"
exits 0 sh "$INSTALL"
equal "the files after the program was broken" "$(files)" "$first"
exits 0 env PATH="$CLEAN_PATH" sh "$INSTALL"
# shellcheck disable=SC2016
says 'export PATH="$HOME/.local/bin:$PATH"'
equal "the file of the shell" "$(cat "$HOME/.bashrc")" "# mine"
echo "test-install: installing passed."

mkdir -p "$ROOT/factories/my-app"
echo "repository: OWNER/my-app" >"$ROOT/factories/my-app/config.yaml"
release 0.2.0
exits 0 sh "$ROOT/versions/0.1.0/install.sh" --update
says "dark-factory 0.2.0 is installed and replaces 0.1.0."
silent_on "What to do next"
runs 0.2.0
equal "the versions" "$(ls "$ROOT/versions")" 0.2.0
[[ -s "$ROOT/factories/my-app/config.yaml" ]] || fail "the settings of a box are gone"

exits 0 sh "$ROOT/versions/0.2.0/install.sh" --update 0.1.0
says "dark-factory 0.1.0 is installed and replaces 0.2.0."
equal "the versions after going back" "$(ls "$ROOT/versions")" 0.1.0
runs 0.1.0
exits 0 sh -s 0.2.0 <"$INSTALL"
says "dark-factory 0.2.0 is installed and replaces 0.1.0."
says "What to do next"
for wrong in v0.1.0 0.1 ../0.1.0 latest ""; do
  exits 1 sh "$INSTALL" "$wrong"
  says "usage: install.sh"
done

before="$(files)"
stays() { # stays WHY [VERSION]
  exits 1 sh "$INSTALL" --update ${2:+"$2"}
  says "$1"
  says "The installed version 0.2.0 stays."
  equal "the files after: $1" "$(files)" "$before"
}
release 0.3.0 1
stays "version 0.3.0 cannot be used here: version 0.3.0 says check"
release 0.3.0
echo x >>"$NEWEST/$ARCHIVE"
stays "the checksum of $ARCHIVE is wrong"
release 0.3.0
: >"$NEWEST/$ARCHIVE.sha256"
stays "the checksum of $ARCHIVE is wrong"
stays "download/v0.9.0/$ARCHIVE could not be fetched" 0.9.0
cp "$RELEASES/download/v0.1.0/"* "$RELEASES/download/v0.3.0/"
stays "holds version 0.1.0 instead of 0.3.0" 0.3.0
rm "$NEWEST/$ARCHIVE"
stays "$ARCHIVE could not be fetched"
release 0.3.0/x
stays "does not say which version it is"
echo "test-install: updating, and each way it can fail, passed."

# What the first update from 0.0.1 leaves, because the install.sh of 0.0.1 makes it.
rm "$ROOT/current" "$ROOT/bin/dark-factory"
ln -s "$ROOT/versions/0.2.0/dark-factory" "$ROOT/bin/dark-factory"
release 0.3.0
mkdir -p "$ROOT/current/folder"
exits 1 sh "$INSTALL" --update
says "$ROOT/current could not be changed to version 0.3.0."
says "The installed version 0.2.0 stays."
exits 0 dark-factory status
says "version 0.2.0 says status"
rmdir "$ROOT/current/folder" "$ROOT/current"
exits 0 sh "$INSTALL" --update
says "dark-factory 0.3.0 is installed and replaces 0.2.0."
runs 0.3.0

# A folder that only root can delete.
mkdir "$ROOT/versions/0.3.0/kept"
touch "$ROOT/versions/0.3.0/kept/file"
chmod 500 "$ROOT/versions/0.3.0/kept"
release 0.4.0
exits 0 sh "$INSTALL" --update
runs 0.4.0
if [[ -d "$ROOT/versions/0.3.0/kept" ]]; then chmod 700 "$ROOT/versions/0.3.0/kept"; fi
exits 0 sh "$INSTALL" --update
equal "the versions after the next run" "$(ls "$ROOT/versions")" 0.4.0
echo "test-install: the links and the version from before passed."

release 0.3.0
rm "$HOME/.local/bin/dark-factory"
echo "another program" >"$HOME/.local/bin/dark-factory"
exits 0 sh "$INSTALL"
says "$HOME/.local/bin/dark-factory is something else and stays as it is"
says "  $ROOT/bin/dark-factory serve"
equal "the other program" "$(cat "$HOME/.local/bin/dark-factory")" "another program"
rm "$HOME/.local/bin/dark-factory"
printf '#!/bin/sh\n' >"$SANDBOX/bin/dark-factory"
chmod +x "$SANDBOX/bin/dark-factory"
exits 0 sh "$INSTALL"
says "\`dark-factory\` starts $SANDBOX/bin/dark-factory, which comes earlier in your PATH."
rm "$SANDBOX/bin/dark-factory" "$HOME/.local/bin/dark-factory"
mkdir "$SANDBOX/no-folder"
: >"$SANDBOX/no-folder/.local"
exits 0 env HOME="$SANDBOX/no-folder" sh "$INSTALL" --update
says "$SANDBOX/no-folder/.local/bin/dark-factory could not be made. Call $SANDBOX/no-folder/.dark-factory/bin/dark-factory."
exits 0 env DARK_FACTORY_HOME="$SANDBOX/trial" sh "$INSTALL"
says "  $SANDBOX/trial/bin/dark-factory serve"
[[ ! -e "$HOME/.local/bin/dark-factory" ]] || fail "a trial home got a link in ~/.local/bin"
[[ ! -e "$SANDBOX/forbidden" ]] || fail "install.sh called: $(cat "$SANDBOX/forbidden")"

# The example of launchd, as a person runs it.
if [[ "$(uname -s)" == Darwin ]]; then
  for readme in README.md README.ja.md; do
    rm -rf "${HOME:?}/Library"
    awk '/^   mkdir -p ~\/Library\/LaunchAgents$/ { on = 1 } /^   ```$/ { on = 0 } on { print substr($0, 4) }' "${INSTALL%/*}/$readme" >"$SANDBOX/example.sh"
    exits 0 bash "$SANDBOX/example.sh"
    says "$HOME/Library/LaunchAgents/dark-factory.plist: OK"
  done
  echo "test-install: the example of launchd passed."
fi
echo "test-install: all passed."
