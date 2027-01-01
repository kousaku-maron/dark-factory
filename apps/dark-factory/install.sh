#!/bin/sh
set -eu

# Installs the newest dark-factory, or the version you name, for this user, on Linux with x86-64. It puts the command in
# place and does nothing else. Everything is fetched and tried before the installed version is touched.
#
#   install.sh [VERSION]            also says what to do next
#   install.sh --update [VERSION]   what `dark-factory update` runs
#
# DARK_FACTORY_HOME names another folder than ~/.dark-factory. Then no link is made in ~/.local/bin.
# DARK_FACTORY_RELEASES names another place with the same folders as GitHub Releases, such as file:///tmp/releases.
# Exit 1: it could not, and the installed version stays.

RELEASES=https://github.com/kousaku-maron/dark-factory/releases
ARCHIVE=dark-factory-linux-x86_64.tar.gz

say() { echo "$*" >&2; }
stop() {
  say "dark-factory: $*"
  if [ -n "${installed:-}" ]; then say "The installed version $installed stays."; else say "Nothing was installed."; fi
  exit 1
}

fetch() { # fetch NAME
  curl -fsSL --connect-timeout 20 --retry 2 -o "$work/$1" "$release/$1" || stop "$release/$1 could not be fetched."
}

# Sets $called to what starts the command from now on.
link_command() {
  called="$home/bin/dark-factory"
  [ -z "${DARK_FACTORY_HOME:-}" ] || return 0
  folder="$HOME/.local/bin"
  link="$folder/dark-factory"
  if [ -e "$link" ] || [ -L "$link" ]; then
    if [ "$(readlink "$link" || true)" != "$called" ]; then
      say "$link is something else and stays as it is, so \`dark-factory\` does not start this one. Delete it and run this again, or call $called."
      return 0
    fi
  else
    if ! mkdir -p "$folder" || ! ln -s "$called" "$link"; then
      say "$link could not be made. Call $called."
      return 0
    fi
  fi
  case ":$PATH:" in
    *":$folder:"*) ;;
    *)
      say "$folder is not in your PATH. Add this line to the file that your shell reads at its start, such as ~/.bashrc, and open a new terminal:"
      # shellcheck disable=SC2016
      say '  export PATH="$HOME/.local/bin:$PATH"'
      called=dark-factory
      return 0
      ;;
  esac
  found="$(command -v dark-factory || true)"
  if [ "$found" = "$link" ]; then
    called=dark-factory
  else
    say "\`dark-factory\` starts $found, which comes earlier in your PATH. Delete that, or call $called."
  fi
}

main() {
  update=""
  if [ "${1:-}" = --update ]; then
    update=yes
    shift
  fi
  wanted="${1:-}"
  case "$#$wanted" in
    0 | 1[0-9]*.[0-9]*.[0-9]*) ;;
    *)
      say "usage: install.sh [--update] [VERSION], with a version such as 0.0.1"
      exit 1
      ;;
  esac
  installed=""
  home="${DARK_FACTORY_HOME:-${HOME:?}/.dark-factory}"
  release="${DARK_FACTORY_RELEASES:-$RELEASES}"
  if [ -n "$wanted" ]; then release="$release/download/v$wanted"; else release="$release/latest/download"; fi
  case "$home" in /*) ;; *) stop "DARK_FACTORY_HOME has to be a full path, and it is $home." ;; esac
  system="$(uname -s) $(uname -m)"
  [ "$system" = "Linux x86_64" ] || stop "it runs on Linux with x86-64 only, and this is $system."
  for needed in curl tar gzip sha256sum flock; do
    command -v "$needed" >/dev/null || stop "$needed is missing. Install it and run this again."
  done

  versions="$home/versions"
  mkdir -p "$versions" "$home/bin"
  exec 9>"$versions/.lock"
  flock 9
  before="$(readlink "$home/bin/dark-factory" || true)"
  if [ -n "$before" ]; then installed="$(cat "${before%/*}/VERSION" 2>/dev/null || true)"; fi
  # What a run left that was killed.
  rm -rf "${versions:?}"/.new.*
  work="$(mktemp -d "$versions/.new.XXXXXX")"
  trap 'rm -rf "${work:?}"' EXIT
  trap 'exit 1' HUP INT TERM

  fetch "$ARCHIVE"
  fetch "$ARCHIVE.sha256"
  want="$(cut -d' ' -f1 "$work/$ARCHIVE.sha256")"
  have="$(sha256sum <"$work/$ARCHIVE" | cut -d' ' -f1)"
  [ "$want" = "$have" ] || stop "the checksum of $ARCHIVE is wrong: it is $have and has to be $want. Try it again in a few minutes."
  mkdir "$work/version"
  tar -xzof "$work/$ARCHIVE" -C "$work/version" || stop "$ARCHIVE could not be unpacked."
  version="$(cat "$work/version/VERSION" 2>/dev/null || true)"
  case "$version" in "" | .* | *[!A-Za-z0-9.+-]*) stop "$ARCHIVE does not say which version it is." ;; esac
  [ "${wanted:-$version}" = "$version" ] || stop "$release holds version $version instead of $wanted."
  said="$("$work/version/dark-factory" check 2>&1)" || stop "version $version cannot be used here: $said"

  target="$versions/$version"
  # Also when this version is there already, because a file of it can be broken.
  if [ -e "$target" ]; then mv "$target" "$work/before"; fi
  mv "$work/version" "$target"
  ln -s "$target/dark-factory" "$work/link"
  mv -f "$work/link" "$home/bin/dark-factory"
  for other in "$versions"/*; do
    if [ "$other" != "$target" ]; then rm -rf "${other:?}"; fi
  done

  if [ "$installed" = "$version" ]; then
    echo "dark-factory $version is installed already."
  else
    echo "dark-factory $version is installed${installed:+ and replaces $installed}."
  fi
  link_command
  [ -z "$update" ] || return 0
  cat <<NEXT
No server was started. What to do next:
  $called factory add OWNER/REPO --bot ID   register a repository
  $called serve                             start the server in this terminal
  $called status                            see how it goes, in another terminal
NEXT
}

# The last line, so that a download that broke off runs nothing.
main "$@"
