#!/usr/bin/env bash
set -euo pipefail

# Tests .github/scripts/model-drift.sh on a scratch repository with three TLA+
# models, against a fake gh that keeps issues: each model whose code has changed
# gets one issue that says what changed and what to do, and none while that
# issue is open. A model in sync gets none. A model that cannot be checked fails
# the run and is named, and the others still get their issue. Also checks that
# model-drift.yml runs the script on main with the full history.
#
#   ./dev/test-model-drift.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/lib/system-bash.sh"
ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)"
DRIFT="$ROOT/.github/scripts/model-drift.sh"
SANDBOX="$(mktemp -d)"
trap 'rm -rf "${SANDBOX:?}"' EXIT
export HOME="$SANDBOX/home"
mkdir -p "$HOME" "$SANDBOX/bin"
export PATH="$SANDBOX/bin:$PATH" REPO=o/r GIT_CONFIG_NOSYSTEM=1
FAILURES=0

# The fake gh keeps the bot's issues in FAKE/issues, one
# "<number> <open|closed> <issue|pull> <title>" line each, with tabs between,
# and the body of each issue it opens in FAKE/body-<number>. It answers as gh
# does after --jq. A call that has the text in FAKE/down fails, and so does any
# call but the two the script needs.
FAKE="$SANDBOX/fake"
export FAKE
cat > "$SANDBOX/bin/gh" <<'GH'
#!/usr/bin/env bash
set -euo pipefail
fail() { echo "fake gh: $*" >&2; exit 1; }
if [[ -f "$FAKE/down" && "$*" == *"$(cat "$FAKE/down")"* ]]; then fail "HTTP 502"; fi
case "$1 $2 $3" in
  "api --paginate repos/o/r/issues?state=open&creator=github-actions%5Bbot%5D&per_page=100")
    title="$(sed -n 's/.*\.title == "\([^"]*\)".*/\1/p' <<<"$5")"
    pulls=yes
    if [[ "$5" == *".pull_request == null"* ]]; then pulls=no; fi
    awk -F'\t' -v title="$title" -v pulls="$pulls" \
      '$2 == "open" && $4 == title && (pulls == "yes" || $3 == "issue") { print $1 }' "$FAKE/issues" ;;
  "issue create --repo")
    [[ $# -eq 8 && "$4 $5 $7" == "o/r --title --body" ]] || fail "unexpected $*"
    number=$(($(grep -c . "$FAKE/issues" || true) + 1))
    printf '%s\topen\tissue\t%s\n' "$number" "$6" >> "$FAKE/issues"
    echo "$8" > "$FAKE/body-$number" ;;
  *) fail "unexpected $*" ;;
esac
GH
chmod +x "$SANDBOX/bin/gh"

check() {
  if [[ "$2" == "$3" ]]; then
    echo "ok   - $1"
  else
    printf 'FAIL - %s\n  want: %s\n  got:  %s\n' "$1" "$2" "$3"
    FAILURES=$((FAILURES + 1))
  fi
}

# The scratch repository. Since the commit SYNC, the code of alpha and beta has
# changed, and the code of gamma has changed and changed back. gamma also covers
# a file whose name, as a pattern, would match the code of alpha.
WORK="$SANDBOX/repo"
SUBJECT='Change alpha for @someone (#12)'
git -c init.defaultBranch=main init -q "$WORK"
cd "$WORK"
git config user.name test
git config user.email test@example.invalid
commit() { git add -A && git commit -q -m "$1"; }
mkdir -p code/beta .agents/skills/alpha .agents/skills/beta .agents/skills/gamma .agents/skills/no-model
touch .agents/skills/alpha/Alpha.tla .agents/skills/alpha/AlphaStack.tla .agents/skills/beta/Beta.tla \
  .agents/skills/gamma/Gamma.tla .agents/skills/no-model/SKILL.md
for file in alpha.sh "[a]lpha.sh" beta/one.sh gamma.sh; do echo old > "code/$file"; done
commit "Start"
SYNC="$(git rev-parse HEAD)"
echo new > code/alpha.sh
commit "$SUBJECT"
echo new > code/beta/two.sh
echo new > code/gamma.sh
commit "Change beta and gamma"
echo old > code/gamma.sh
commit "Change gamma back"
HEAD_SHA="$(git rev-parse HEAD)"
SIDE="$(git commit-tree -m "Not on main" "$SYNC^{tree}")"

# sync <skill> [<line>...]: writes its sync.txt.
sync() {
  local file=".agents/skills/$1/sync.txt"
  shift
  : > "$file"
  [[ $# -eq 0 ]] || printf '%s\n' "$@" > "$file"
}

# fresh: no issue on GitHub, and each model with a good sync.txt.
fresh() {
  rm -rf "${SANDBOX:?}/fake"
  mkdir -p "$FAKE"
  : > "$FAKE/issues"
  sync alpha "$SYNC" code/alpha.sh
  sync beta "$SYNC" code/beta
  sync gamma "$SYNC" code/gamma.sh "code/[a]lpha.sh"
}
# add <number> <open|closed> <issue|pull> <title>
add() { printf '%s\t%s\t%s\t%s\n' "$@" >> "$FAKE/issues"; }

# run: runs the script. Prints its exit code and the issues it opened.
run() {
  local rc=0 before
  before="$(grep -c . "$FAKE/issues" || true)"
  "$DRIFT" > "$FAKE/out" 2>&1 || rc=$?
  echo "$rc $(tail -n "+$((before + 1))" "$FAKE/issues" | cut -f4 | tr '\n' ';')"
}
has() { if grep -qF -- "$1" "$2"; then echo yes; else echo no; fi; }
ALPHA="TLA+ model alpha is behind its code"
BETA="TLA+ model beta is behind its code"

fresh
check "each model behind its code gets one issue, and the one in sync none" "0 $ALPHA;$BETA;" "$(run)"
check "the log names the model in sync" yes "$(has "TLA+ model gamma is in sync" "$FAKE/out")"
check "the commits are in a code block, and only those that changed the code" \
  "\`\`\`;$(git rev-parse --short HEAD~2) $SUBJECT;\`\`\`;" \
  "$(grep -B1 -A1 -F "$SUBJECT" "$FAKE/body-1" | tr '\n' ';')"
while IFS= read -r part; do
  check "the issue has: $part" yes "$(has "$part" "$FAKE/body-1")"
done <<EOF
\`.agents/skills/alpha/\`
it needs a pull request
Last checked against: $SYNC
Compared with: $HEAD_SHA
git log --oneline $SYNC..HEAD -- code/alpha.sh
\`pstack:maintain-formal-verification-skill\`. Change only the model and its files
Set line 1 of \`.agents/skills/alpha/sync.txt\`
Otherwise this issue opens again next week
correct the paths
do not fix the code. Report
\`./dev/remote-run.sh tla alpha\`
\`Closes #N\`
EOF
check "while the issues are open, none opens" "0 " "$(run)"
check "and the log says which is open" yes "$(has "$ALPHA. Issue #1 is already open." "$FAKE/out")"
sed '1s/open/closed/' "$FAKE/issues" > "$FAKE/issues.new"
mv "$FAKE/issues.new" "$FAKE/issues"
check "once one is closed, it opens again" "0 $ALPHA;" "$(run)"

fresh
add 1 open issue "$ALPHA again"
add 2 open pull "$ALPHA"
add 3 open issue "$BETA"
check "only an open issue with the same title counts" "0 $ALPHA;" "$(run)"

# broken <what> <text in the error>: alpha, as the lines before left it, fails
# the run with one error that names it, and beta still gets its issue.
broken() {
  check "$1 fails the run, and the other model still gets its issue" "1 $BETA;" "$(run)"
  check "its one error names the model and says: $2" "1 1" \
    "$(grep -c '^::error::' "$FAKE/out") $(grep '^::error::TLA+ model alpha: ' "$FAKE/out" | grep -cF -- "$2")"
  fresh
}
fresh
rm .agents/skills/alpha/sync.txt
broken "no sync.txt" "sync.txt is missing"
sync alpha
broken "an empty sync.txt" "40 hex digits"
sync alpha "${SYNC%?}" code/alpha.sh
broken "a short SHA" "40 hex digits"
sync alpha "$SYNC"
broken "no covered path" "names no covered path"
sync alpha "$SYNC" code/alpha.sh ""
broken "a blank line" "has a blank line"
touch code/untracked.sh
sync alpha "$SYNC" code/alpha.sh code/untracked.sh
broken "a covered path that is not in HEAD" "\"code/untracked.sh\""
sync alpha 1234567890123456789012345678901234567890 code/alpha.sh
broken "a commit that does not exist" "not a commit in the history of HEAD"
sync alpha "$SIDE" code/alpha.sh
broken "a commit that is not an ancestor of HEAD" "not a commit in the history of HEAD"
echo "title == \"$ALPHA" > "$FAKE/down"
broken "a failed read of the issues" "cannot read the open issues"
echo "--title $ALPHA" > "$FAKE/down"
broken "a failed issue create" "cannot open the issue"

git clone -q --depth 1 "file://$WORK" "$SANDBOX/shallow"
cd "$SANDBOX/shallow"
fresh
check "a shallow clone without the commits fails and opens nothing" "1 " "$(run)"
check "with an error for each model" 3 "$(grep -c "^::error::.* full clone" "$FAKE/out")"

rm -rf "${SANDBOX:?}/shallow/.agents/skills/"{alpha,beta,gamma}
check "a repository without a model fails" "1 " "$(run)"
check "and says so" yes "$(has "::error::No .agents/skills/<skill>/ holds a *.tla" "$FAKE/out")"

WF="$ROOT/.github/workflows/model-drift.yml"
for line in "    if: github.ref == 'refs/heads/main'" "          fetch-depth: 0" "        run: .github/scripts/model-drift.sh"; do
  check "the workflow has:$line" yes "$(grep -qxF -- "$line" "$WF" && echo yes || echo no)"
done

if [[ "$FAILURES" -gt 0 ]]; then
  echo "test-model-drift: $FAILURES failure(s)." >&2
  exit 1
fi
echo "test-model-drift: all passed."
