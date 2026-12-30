# shellcheck shell=bash
# Sourced by the automation-precheck.sh of an Automation, to run its Python. A
# crash of Python exits 1, like a precheck that finds nothing to do, and what
# would record a stop may be what is broken. So the shell tells them apart, and
# writes the note for the owner. It needs no Python that works.
#
#   run_python <state folder> <script> [<argument>...]
#
# It returns the exit code of the script. When the script crashed, it does not
# return, and ends the shell that called it: exit 0 wakes the agent, to tell the
# owner, and exit 1 wakes nobody. A crash is an exception that nobody caught, a
# script or a part of it that does not load, a kill, and a missing python3.
#
# Each crash has one note in <state folder>/crashes/, named by the kind of error
# and the lines of code it went through, without its message, which may change
# from run to run:
#
#   <id>.txt    what happened. The owner has not heard of it yet.
#   <id>.told   the owner has. The agent renames it, and removes it once the
#               owner says that the cause is fixed.
#
# The same crash wakes an agent again when the last one did not rename the note
# within AGENT_MINUTES, and after a time of FORGET_MINUTES without that crash.

CRASH_LIB="$(CDPATH='' cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
AGENT_MINUTES=15
FORGET_MINUTES=10080

run_python() {
  local crashes="$1/crashes" code
  shift
  local trace="$crashes/.trace.$$"
  rm -f "$trace" # of a run with the same process id that was stopped
  python3 "$CRASH_LIB/run_script.py" "$trace" "$@"
  code=$?
  case "$code" in
    0 | [1-9][0-9]) return "$code" ;;
    100) return 1 ;; # ENDED_WITH_1 of run_script.py
    129 | 130 | 143) exit 1 ;; # somebody stopped the run: HUP, INT, or TERM
  esac
  if note_crash "$crashes" "$trace" "$code" "$@"; then
    exit 0
  fi
  exit 1
}

# note_crash <crashes folder> <trace> <exit code> <script> [<argument>...]:
# whether the agent has to tell the owner of this crash now.
note_crash() {
  local crashes="$1" trace="$2" code="$3" note
  shift 3
  note="$crashes/$({
    printf '%s %s\n' "$1" "$code"
    [[ ! -f "$trace" ]] || sed -n 1p "$trace"
  } | cksum | cut -d ' ' -f 1)"
  if younger "$note.told" "$FORGET_MINUTES"; then
    touch "$note.told"
    rm -f "$trace"
    return 1
  fi
  if younger "$note.txt" "$AGENT_MINUTES"; then
    rm -f "$trace"
    return 1
  fi
  mkdir -p "$crashes" && {
    printf 'Crashed at %s with exit code %s:\n\n  python3' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$code"
    printf ' %q' "$@"
    printf '\n\n'
    if [[ -f "$trace" ]]; then
      sed 1d "$trace"
    else
      echo "It left no traceback: python3 did not start, or something killed it. Run the command to see more."
    fi
  } > "$note.tmp" && rm -f "$note.told" "$trace" && mv -f "$note.tmp" "$note.txt" || {
    echo "crash-notice: cannot write $note.txt, so nobody hears of this crash" >&2
    return 1
  }
  echo "crashed: $note.txt"
}

# younger <file> <minutes>: whether the file is there and changed since then.
younger() {
  [[ -f "$1" && -n "$(find "$1" -mmin "-$2")" ]]
}
