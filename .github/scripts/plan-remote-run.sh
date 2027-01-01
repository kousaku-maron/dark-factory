#!/usr/bin/env bash
set -euo pipefail

# Checks the names given to a remote run and says which jobs it gets. It is the
# one place that knows the allowed names: dev/remote-run.sh asks it before
# anything starts, and .github/workflows/remote-run.yml asks it again, because
# anyone who may start the workflow can send it any text.
#
#   .github/scripts/plan-remote-run.sh tests <entry point>...
#   .github/scripts/plan-remote-run.sh tla <skill>[/<config>]...
#   .github/scripts/plan-remote-run.sh --list   # "tests <name>" and "tla <name>" lines
#
# An entry point is one that ./dev/run-all.sh --list prints. A skill is a folder
# .agents/skills/<skill>/ with a check.sh and configs/*.cfg, and without a config
# it stands for all of them. It prints GitHub step outputs:
#
#   tests=<the entry points, each once>
#   shards=["1/<n>",...], as run-all.sh --shard takes them, or [] for tla
#   configs=["<skill>/<config>",...], each once, or [] for tests
#   blood=<yes when one of the entry points uses the compiler Blood, or no>
#
# A name it does not know, or no name, exits 2 and prints nothing on stdout.

# One shard per BUDGET of cost, as in dev/select-tests.sh. At most five, because
# the jobs of check.yml need the account's runners too.
BUDGET=60 MAX_SHARDS=5
# GitHub starts no matrix with more jobs.
MAX_CONFIGS=256

cd "$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)"

refuse() {
  echo "plan-remote-run: $1" >&2
  exit 2
}

# names_of <kind>: prints every allowed name, one per line.
names_of() {
  local skill cfg
  case "$1" in
    tests) ./dev/run-all.sh --list ;;
    tla)
      for cfg in .agents/skills/*/configs/*.cfg; do
        skill="${cfg%/configs/*}"
        [[ -f "$cfg" && -f "$skill/check.sh" ]] || continue
        cfg="${cfg##*/}"
        echo "${skill##*/}/${cfg%.cfg}"
      done
      ;;
  esac
}

# expand <kind> <allowed names> <name>: prints the allowed names that <name>
# stands for, or nothing for an unknown one.
expand() {
  local allowed
  if grep -qxF -- "$3" <<<"$2"; then
    echo "$3"
  elif [[ "$1" == tla && "$3" != */* ]]; then
    while IFS= read -r allowed; do
      if [[ "$allowed" == "$3"/* ]]; then echo "$allowed"; fi
    done <<<"$2"
  fi
}

# json_list <line>...: prints the lines as a JSON list. Allowed names hold
# nothing to escape.
json_list() {
  local item list=""
  for item in "$@"; do list="$list${list:+,}\"$item\""; done
  echo "[$list]"
}

# shards <entry point>...: prints one "<k>/<n>" line per shard.
shards() {
  local cost parts n k=1
  # The jobs have Blood when a test uses it, and a test costs more with it.
  cost="$(DARK_FACTORY_BLOOD=installed ./dev/run-all.sh --cost "$@")" || return 1
  read -r cost parts <<<"$cost"
  n=$(((cost + BUDGET - 1) / BUDGET))
  if [[ "$n" -gt "$MAX_SHARDS" ]]; then n="$MAX_SHARDS"; fi
  if [[ "$n" -gt "$parts" ]]; then n="$parts"; fi
  if [[ "$n" -lt 1 ]]; then n=1; fi
  while [[ "$k" -le "$n" ]]; do
    echo "$k/$n"
    k=$((k + 1))
  done
}

# blood <entry point>...: prints yes when one of them uses the compiler Blood, or
# no. Each test that does skips something without it, and says so in these words.
blood() {
  if grep -qF 'there is no Blood at' -- "$@"; then echo yes; else echo no; fi
}

kind="${1:-}"
case "$kind" in
  --list)
    names_of tests | sed 's/^/tests /'
    names_of tla | sed 's/^/tla /'
    exit 0
    ;;
  tests | tla) shift ;;
  *) refuse "say tests or tla first, not '$kind'." ;;
esac

LIST_HINT="./dev/remote-run.sh --list prints the names."
[[ $# -gt 0 ]] || refuse "no name after $kind. $LIST_HINT"
allowed="$(names_of "$kind")"
picked=""
for name in "$@"; do
  # Before grep, which would take each line of a name as a name of its own.
  case "$name" in "" | *[[:space:]]*) refuse "'$name' is empty or has whitespace in it. Give each name as one argument. $LIST_HINT" ;; esac
  found="$(expand "$kind" "$allowed" "$name")"
  [[ -n "$found" ]] || refuse "'$name' is not a name for $kind. $LIST_HINT"
  picked="$picked$found"$'\n'
done
picked="$(printf '%s' "$picked" | awk '!seen[$0]++')"

# Everything is worked out before the first line is printed, so a failure prints
# no half of a plan. Names hold no whitespace.
if [[ "$kind" == tests ]]; then
  # shellcheck disable=SC2086
  list="$(shards $picked)"
  # shellcheck disable=SC2086
  plan="tests=$(paste -sd ' ' - <<<"$picked")
shards=$(json_list $list)
configs=[]
blood=$(blood $picked)"
else
  count="$(grep -c . <<<"$picked")"
  [[ "$count" -le "$MAX_CONFIGS" ]] || refuse "$count configs are more than the $MAX_CONFIGS jobs one run can have. Name fewer."
  # shellcheck disable=SC2086
  plan="tests=
shards=[]
configs=$(json_list $picked)
blood=no"
fi
echo "$plan"
