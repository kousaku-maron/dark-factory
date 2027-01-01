# shellcheck shell=bash
# What each test entry point costs, and the turn on this machine
# (orca/lib/machine_gate.py) that tests that cost much need, so that several runs
# do not slow each other down. dev/run-all.sh sources this, and does not start
# when it cannot have a turn at once. So does dev/lib/system-bash.sh, for a test
# that is started directly, which waits for its turn for at most 45 minutes. A
# run that took a turn is stopped after 90 minutes. DARK_FACTORY_GATE=off skips
# all of this, and so does CI, whose machines have one run each. What the runs
# were like:
#
#   python3 orca/lib/machine_gate.py report

# cost_of <entry point>: prints the CPU seconds the entry point takes, measured
# on GitHub's ubuntu-latest or a six-CPU Linux machine, and the number of parts
# it splits into. A slower or busy machine takes up to 1.5 times as long. Only an
# entry point that reads TEST_PART splits. Name an entry point here when it costs
# more than the default: shards are balanced by these numbers, and a costly test
# that is missing here takes no turn.
cost_of() {
  # Without Blood, as in check.yml for a pull request, these skip what costs much.
  if has_blood; then
    case "$1" in
      apps/dark-factory/tests/test-stuck.sh) echo 300 1; return ;;
      apps/dark-factory/tests/test-dark-factory.sh) echo 80 1; return ;;
      apps/dark-factory/tests/test-github-read.sh) echo 90 1; return ;;
      apps/dark-factory/tests/test-notion-read.sh) echo 90 1; return ;;
      apps/dark-factory/tests/test-visit.sh) echo 100 1; return ;;
      apps/dark-factory/tests/test-server.sh) echo 65 1; return ;;
    esac
  fi
  case "$1" in
    orca/automations/crazy-diamond/tests/test-crazy-diamond.sh) echo 1200 5 ;;
    orca/automations/aerosmith/tests/test-aerosmith.sh) echo 900 2 ;;
    dev/test-check-repo.sh) echo 580 4 ;;
    orca/automations/harvest/tests/test-harvest.sh) echo 400 16 ;;
    orca/automations/moody-blues/tests/test-moody-blues.sh) echo 250 2 ;;
    # Without npm ci. It moves the relay's clock through whole days.
    apps/bot-network/tests/test-bot-network.sh) echo 180 1 ;;
    # Each part of these two also builds the wrapper: about 2s.
    apps/pstack-out-of-tree/tests/test-pre-tool-use.sh) echo 100 8 ;;
    apps/pstack-out-of-tree/tests/test-guardrail-runner.sh) echo 20 3 ;;
    orca/automations/hierophant-green/tests/test-hierophant-green.sh) echo 85 1 ;;
    orca/automations/sticky-fingers/tests/test-sticky-fingers.sh) echo 85 1 ;;
    orca/automations/tests/test-new-automation.sh) echo 60 1 ;;
    orca/lib/tests/test-orca-lib.sh) echo 55 1 ;;
    orca/automations/tests/test-stack-order-of-both-bots.sh) echo 25 1 ;;
    dev/test-scan-secrets.sh) echo 30 1 ;;
    dev/check-repo.sh | dev/test-auto-merge.sh | dev/test-select-tests.sh) echo 20 1 ;;
    dev/test-remote-run.sh | dev/test-run-all.sh | dev/test-selection-size.sh) echo 12 1 ;;
    apps/pstack-out-of-tree/tests/test-install-wrapper.sh) echo 12 1 ;;
    # These wait more than they compute, so the cost is the time they take.
    dev/test-run-queue.sh) echo 95 1 ;;
    plugins/mstack/tests/test-image-skills.sh) echo 18 1 ;;
    apps/pstack-out-of-tree/tests/test-opencode-plugin.sh) echo 12 1 ;;
    plugins/mstack/tests/test-add-pr-supplements.sh) echo 10 1 ;;
    *) echo 5 1 ;;
  esac
}

# has_blood: whether the compiler Blood is where the tests look for it.
has_blood() {
  [[ -n "${DARK_FACTORY_BLOOD:-}" || -d "${HOME:-}/.blood/toolchains" ]]
}

# cost_of_part <entry point> <part>: prints the cost of the part <k>/<n>, or of
# the whole for any other <part> and for an entry point that does not split.
cost_of_part() {
  local cost parts n=1
  read -r cost parts <<<"$(cost_of "$1")"
  if [[ "$parts" -gt 1 && "$2" =~ ^[1-9][0-9]*/([1-9][0-9]*)$ ]]; then n="${BASH_REMATCH[1]}"; fi
  echo "$(((cost + n - 1) / n))"
}

# Tests that together cost at most this start at once. No test costs between 30
# and 55, and dev/check-repo.sh and dev/test-selection-size.sh, which are in
# every --changed, cost 32 together.
LIGHT=50

# take_turn <cost> <text> <command>...: returns when the caller may run tests of
# this cost. When they need a turn, it hands <command>, which starts the caller
# again in the same folder, to the gate, which runs it with DARK_FACTORY_GATE
# set. What runs inside a turn therefore takes no other. With an empty <text>
# the gate waits until it is its turn. With any other it runs <command> at once
# or not at all: then it prints <text>, which says what to do instead, and exits
# with 75 (dev/lib/start_now.py). A gate that cannot even start, for example
# without python3, leaves a line in its log, in the folder that Place names
# there.
take_turn() {
  local cost="$1" how="${2:-run}" gate=orca/lib/machine_gate.py root dir
  if [[ -n "$2" ]]; then gate=dev/lib/start_now.py; fi
  shift 2
  [[ -z "${DARK_FACTORY_GATE:-}" && -z "${GITHUB_ACTIONS:-}" && "$cost" -gt "$LIGHT" ]] || return 0
  root="$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
  # Python sets LC_CTYPE when no locale is set. The tests get the one from here.
  local env_args=(-u LC_CTYPE)
  if [[ -n "${LC_CTYPE+set}" ]]; then env_args=("LC_CTYPE=$LC_CTYPE"); fi
  if python3 -I "$root/$gate" check; then
    exec python3 -I "$root/$gate" "$how" env "${env_args[@]}" "$@"
  fi
  echo "take-turn: warning: $gate does not start, so the tests run without a turn." >&2
  export DARK_FACTORY_GATE=off
  dir="${DARK_FACTORY_GATE_DIR:-/tmp/dark-factory-gate-$(id -u)}"
  mkdir -m 700 "$dir" 2>/dev/null || true
  if [[ -d "$dir" && ! -L "$dir" && -O "$dir" ]]; then
    { echo "{\"event\": \"trouble\", \"kind\": \"gate-does-not-start\", \"at\": $(date +%s)}" >> "$dir/log.jsonl"; } 2>/dev/null || true
  fi
}
