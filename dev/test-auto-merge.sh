#!/usr/bin/env bash
set -euo pipefail

# Tests .github/scripts/auto-merge-gate.sh, .github/workflows/auto-merge.yml,
# and .github/workflows/auto-merge-base-change.yml against a fake gh that keeps the pull request's Auto-merge and label state:
# which pull requests get Auto-merge turned on, which get it turned off, and
# when the gate changes nothing.
#
#   ./dev/test-auto-merge.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/lib/system-bash.sh"
ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)"
GATE="$ROOT/.github/scripts/auto-merge-gate.sh"
WF="$ROOT/.github/workflows/auto-merge.yml"
SANDBOX="$(mktemp -d)"
trap 'rm -rf "$SANDBOX"' EXIT
export HOME="$SANDBOX/home"
mkdir -p "$HOME" "$SANDBOX/bin"
export PATH="$SANDBOX/bin:$PATH" REPO=o/r PR_NUMBER=7 HEAD_SHA=abc123 OWNER=o
FAILURES=0

# The fake gh prints what the real one prints after --jq. The pull request is
# FAKE/<field> files: head_sha, author, head_repo, base, draft, opted_out, count
# (overrides the file count), other_commits (the commits that are not verified
# Dependabot ones, "<sha>\t<author>" lines, after one that is), commit_count
# (overrides the number of commits), pushes (who pushed which head to
# its branch, "<sha>\t<login>" lines), and files
# ("<status>\t<path>[\t<previous path>]" lines). FAKE/auto and FAKE/labeled
# exist while Auto-merge is on and the auto-merge label is set; the fake's merge
# and label calls change them. FAKE/rules holds the names of the required checks
# in main's rules. Every write is appended to FAKE/calls.
FAKE="$SANDBOX/fake"
export FAKE
cat > "$SANDBOX/bin/gh" <<'GH'
#!/usr/bin/env bash
set -euo pipefail
get() { cat "$FAKE/$1" 2>/dev/null || echo "$2"; }
has() { if [ -f "$FAKE/$1" ]; then echo true; else echo false; fi; }
case "$*" in
  "api repos/o/r/pulls/7 --jq "*)
    if [ -f "$FAKE/api-down" ]; then echo "fake gh: HTTP 502" >&2; exit 1; fi
    count=$(get count "$(grep -c . "$FAKE/files" || true)")
    commits=$(get commit_count "$(get other_commits "" | awk 'NF { n++ } END { print n + 1 }')")
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$(get head_sha abc123)" a/branch "$(get author o)" "$(get head_repo o/r)" \
      "$(get base main)" "$(get draft false)" "$(get opted_out false)" \
      "$(has labeled)" "$(has auto)" "$count" "$commits"
    ;;
  "api --paginate repos/o/r/pulls/7/files?per_page=100 --jq "*)
    if [ -f "$FAKE/lists-down" ]; then echo "fake gh: HTTP 502" >&2; exit 1; fi
    cat "$FAKE/files" ;;
  # Each commit, and whether it is a verified Dependabot one.
  "api --paginate repos/o/r/pulls/7/commits?per_page=100 --jq "*)
    if [ -f "$FAKE/lists-down" ]; then echo "fake gh: HTTP 502" >&2; exit 1; fi
    printf 'fed000\tdependabot[bot]\ttrue\n'
    get other_commits "" | awk 'NF { print $0 "\tfalse" }' ;;
  "api --paginate --method GET repos/o/r/activity -f ref=refs/heads/a/branch -F per_page=100 --jq "*)
    if [ -f "$FAKE/lists-down" ]; then echo "fake gh: HTTP 502" >&2; exit 1; fi
    get pushes "abc123	dependabot[bot]" ;;
  "api repos/o/r/rules/branches/main --jq "*) get rules "check
crazy-diamond" ;;
  "pr merge 7 --repo o/r --auto "*) echo "$*" >> "$FAKE/calls"; touch "$FAKE/auto" ;;
  "pr merge 7 --repo o/r --disable-auto") echo "$*" >> "$FAKE/calls"; rm -f "$FAKE/auto" ;;
  "api --method POST repos/o/r/issues/7/labels -f labels[]=auto-merge --silent")
    echo "label +" >> "$FAKE/calls"; touch "$FAKE/labeled" ;;
  "api --method DELETE repos/o/r/issues/7/labels/auto-merge --silent")
    echo "label -" >> "$FAKE/calls"; rm -f "$FAKE/labeled" ;;
  *) echo "fake gh: unexpected: $*" >&2; exit 2 ;;
esac
GH
chmod +x "$SANDBOX/bin/gh"

# f <status> <path> [<previous path>]: one line of the fake file list.
f() { if [ -n "${3:-}" ]; then printf '%s\t%s\t%s\n' "$1" "$2" "$3"; else printf '%s\t%s\n' "$1" "$2"; fi; }

# fresh <files>: a new fake pull request. Each VAR=value in the environment
# named after a FAKE field (HEAD_SHA_NOW, AUTHOR, OTHER_COMMITS, PUSHES, HEAD_REPO, BASE, DRAFT, OPTED_OUT, COUNT,
# COMMIT_COUNT, RULES) sets that field; AUTO=1 starts with Auto-merge on and the label set.
fresh() {
  rm -rf "$FAKE"
  mkdir -p "$FAKE"
  printf '%s\n' "$1" | sed '/^$/d' > "$FAKE/files"
  [ -z "${HEAD_SHA_NOW:-}" ] || echo "$HEAD_SHA_NOW" > "$FAKE/head_sha"
  [ -z "${AUTHOR:-}" ] || echo "$AUTHOR" > "$FAKE/author"
  [ -z "${OTHER_COMMITS:-}" ] || echo "$OTHER_COMMITS" > "$FAKE/other_commits"
  [ -z "${PUSHES:-}" ] || echo "$PUSHES" > "$FAKE/pushes"
  [ -z "${HEAD_REPO:-}" ] || echo "$HEAD_REPO" > "$FAKE/head_repo"
  [ -z "${BASE:-}" ] || echo "$BASE" > "$FAKE/base"
  [ -z "${DRAFT:-}" ] || echo "$DRAFT" > "$FAKE/draft"
  [ -z "${OPTED_OUT:-}" ] || echo "$OPTED_OUT" > "$FAKE/opted_out"
  [ -z "${COUNT:-}" ] || echo "$COUNT" > "$FAKE/count"
  [ -z "${COMMIT_COUNT:-}" ] || echo "$COMMIT_COUNT" > "$FAKE/commit_count"
  [ -z "${RULES+x}" ] || printf '%s' "$RULES" > "$FAKE/rules"
  [ -z "${API_DOWN:-}" ] || touch "$FAKE/api-down"
  [ -z "${LISTS_DOWN:-}" ] || touch "$FAKE/lists-down"
  [ -z "${AUTO:-}" ] || touch "$FAKE/auto" "$FAKE/labeled"
}

# run_cmd <command...>: runs it against the current fake, setting RC, OUT, GOT.
# GOT is what the run did: on (turned Auto-merge on and set the label), off
# (turned it off and removed the label), none (no write), or refused (exited
# non-zero without a write). Anything else is spelled out.
run_cmd() {
  rm -f "$FAKE/calls"
  OUT="$("$@" 2>&1)" && RC=0 || RC=$?
  CALLS="$(cat "$FAKE/calls" 2>/dev/null || true)"
  if [ "$RC" -eq 0 ] && [ "$CALLS" = "pr merge 7 --repo o/r --auto --merge --match-head-commit abc123
label +" ]; then GOT=on
  elif [ "$RC" -eq 0 ] && [ "$CALLS" = "pr merge 7 --repo o/r --disable-auto
label -" ]; then GOT=off
  elif [ "$RC" -eq 0 ] && [ -z "$CALLS" ]; then GOT=none
  elif [ -z "$CALLS" ]; then GOT=refused
  else GOT="exit $RC with calls: $(printf '%s' "$CALLS" | tr '\n' ';')"
  fi
}

report() {
  # report <want> <description>
  if [ "$GOT" = "$1" ]; then
    echo "ok   - $2"
  else
    echo "FAIL - $2 (want $1, got $GOT)"
    printf '%s\n' "$OUT" | sed 's/^/       /'
    FAILURES=$((FAILURES + 1))
  fi
}

# expect <on|off|none|refused> <description> <files>: the gate on a fresh fake.
expect() {
  fresh "$3"
  run_cmd "$GATE"
  report "$1" "$2"
}

# The held list. Every pull request starts with Auto-merge on, so a held file
# shows that the gate turns it off.
held() { AUTO=1 expect "$1" "held list: $2" "$3"; }
FREE="$(f modified README.md; f modified README.ja.md; f modified AGENTS.md; f modified CLAUDE.md
  f modified dev/check-repo.sh; f modified dev/run-all.sh; f modified dev/lib/check-language.pl
  f modified dev/japanese-allowlist.txt; f modified .claude-plugin/marketplace.json; f modified .claude/settings.json
  f modified apps/vscode-extension-review-desk/package.json; f modified apps/vscode-extension-review-desk/package-lock.json
  f modified plugins/mstack/skills/x-read/SKILL.md; f modified plugins/other/skills/x/SKILL.md
  f modified apps/pstack-out-of-tree/README.md; f modified apps/pstack-out-of-tree/playbooks/wrapper-pr.md
  f modified apps/pstack-out-of-tree/recipes/ja-pr/ja-pr.md; f modified apps/pstack-out-of-tree/wrapper-template/AGENTS.md
  f modified apps/pstack-out-of-tree/tests/test-install-wrapper.sh; f added apps/pstack-out-of-tree/tests/fixtures/hook.json
  f modified orca/lib/install.py; f modified orca/lib/codex_connector/__init__.py; f modified orca/lib/notion_codex.py
  f modified orca/lib/locked_files.py; f modified orca/lib/pr_stack.py; f modified orca/lib/worker_runs.py
  f modified orca/lib/report_pages.py; f modified orca/lib/report_sender.py; f modified orca/automations/moody-blues/scripts/send_reports.py
  f modified orca/automations/aerosmith/skills/aerosmith/SKILL.md; f added orca/automations/new-bot/skills/new-bot/SKILL.md
  f modified orca/automations/aerosmith/scripts/notion_codex_adapter.py; f modified orca/automations/aerosmith/scripts/pr_links.py
  f modified orca/automations/aerosmith/scripts/issues.py
  f modified orca/automations/harvest/scripts/notion_adapter.py; f modified orca/automations/harvest/scripts/precheck.py
  f modified orca/automations/harvest/scripts/state_writer.py; f modified orca/automations/harvest/scripts/ledger.py
  f modified orca/automations/hierophant-green/scripts/slack_codex.py; f modified orca/automations/hierophant-green/scripts/hierophant.py
  f modified orca/automations/crazy-diamond/scripts/precheck.py; f modified orca/automations/crazy-diamond/scripts/status_text.py
  f modified orca/automations/crazy-diamond/scripts/automation-precheck.sh; f modified orca/automations/moody-blues/scripts/turns.py
  f modified orca/automations/crazy-diamond/tests/test_commit_statuses.py; f modified orca/lib/tests/test_pr_authors.py
  f renamed orca/lib/notion_free.py orca/lib/notion_codex.py
  f modified apps/bot-network/README.md; f modified apps/bot-network/README.ja.md; f modified apps/bot-network/tests/deploy.test.ts
  f modified apps/bot-network/assets/hero.svg; f added apps/bot-network/tests/fixtures/new.json; f modified apps/bot-network/tsconfig.node.json
  f modified apps/bot-network/scripts/bots.ts; f modified apps/bot-network/scripts/printable.ts
  f modified apps/bot-network/scripts/webhook-input.ts
  f modified orca/automations/harvest/README.md; f modified orca/automations/harvest/config.example.yaml
  f added orca/automations/crazy-diamond/tests/test-new.py; f added orca/lib/tests/test_notion_codex.py
  f modified apps/dark-factory/src/commands/main.blood; f modified apps/dark-factory/install.sh
  f removed dev/test-old.sh; f renamed plugins/mstack/b.mjs plugins/mstack/a.mjs; f changed dev/select-tests.sh)"
held on "a pull request of 1000 files with no held file" "$(i=0; while [ "$i" -lt 970 ]; do f added "plugins/mstack/gen/$i.md"; i=$((i + 1)); done; printf '%s\n' "$FREE")"
held on "agent rules, checks, dependencies, plugins, bots and their skills, and the Markdown and tests of the framework and the relay" "$FREE"
held on "only an image of the relay's README" "$(f modified apps/bot-network/assets/hero.svg)"
held off "no files" ""
COUNT=3001 held off "a file list cut short by GitHub" "$FREE"
# hold <group> <description> <files> [<held path>]: the free files plus <files>
# turn Auto-merge off, and the notice names each held file under <group>: every
# path in <files>, or only <held path> when given.
hold() {
  fresh "$FREE
$3"
  touch "$FAKE/auto" "$FAKE/labeled"
  run_cmd "$GATE"
  want=$(printf '%s\n' "$3" | awk -F'\t' -v g="$1" -v only="${4:-}" 'NF {
    for (i = 2; i <= NF; i++) if (only == "" || $i == only) print g ": " $1 " " $i }')
  missing=$(printf '%s\n' "$want" | while IFS= read -r line; do grep -qxF "$line" <<< "$OUT" || echo "$line"; done)
  extra=$(printf '%s\n' "$OUT" | grep -E '^(hook|mark|leak|deploy|release|github): ' | grep -vxF "$want" || true)
  if [ -n "$missing" ] || [ -n "$extra" ]; then GOT="notice missing [$missing] extra [$extra]"; fi
  report off "held list ($1): $2"
}
hold hook "install.sh" "$(f modified apps/pstack-out-of-tree/scripts/install.sh)"
hold hook "the agent PreToolUse hook" "$(f modified apps/pstack-out-of-tree/scripts/agent-hooks/pre-tool-use)"
hold hook "the claude worktree hook" "$(f modified apps/pstack-out-of-tree/scripts/claude-hooks/worktree-create)"
hold hook "a git hook" "$(f added apps/pstack-out-of-tree/scripts/git-hooks/pre-push)"
hold hook "a helper the hooks source" "$(f modified apps/pstack-out-of-tree/scripts/lib/exceptions.sh)"
hold hook "a recipe gate and its hook registration" "$(f modified apps/pstack-out-of-tree/recipes/ja-pr/ja-pr-gate.sh; f modified apps/pstack-out-of-tree/recipes/ja-pr/claude-settings.json)"
hold hook "the wrapper's hook registrations" "$(f modified apps/pstack-out-of-tree/wrapper-template/.claude/settings.json; f modified apps/pstack-out-of-tree/wrapper-template/.opencode/plugins/pstack-out-of-tree.js)"
hold hook "the wrapper's guardrail shim" "$(f modified apps/pstack-out-of-tree/wrapper-template/scripts/guardrail-runner.sh)"
hold hook "a removed hook" "$(f removed apps/pstack-out-of-tree/scripts/opencode/pre-tool-use.mjs)"
hold mark "the code that writes a commit status" "$(f modified orca/lib/commit_status.py)"
hold mark "the state of each bot's commit status" "$(f modified orca/automations/crazy-diamond/scripts/pr_statuses.py; f modified orca/automations/moody-blues/scripts/pr_statuses.py)"
hold mark "whose pull requests a worker takes" "$(f modified orca/lib/pr_authors.py)"
hold mark "whose issues a worker takes" "$(f modified orca/automations/aerosmith/scripts/issue_trust.py)"
hold mark "what the owner allowed sticky-fingers to merge" "$(for i in actions github merge_question readiness; do f modified "orca/automations/sticky-fingers/scripts/$i.py"; done)"
hold mark "a held file renamed out of the list" "$(f renamed orca/lib/status_free.py orca/lib/commit_status.py)" orca/lib/commit_status.py
hold mark "a free file renamed into the list" "$(f renamed orca/lib/commit_status.py orca/lib/other.py)" orca/lib/commit_status.py
hold leak "whether a report may reach GitHub" "$(f modified orca/lib/pr_artifact.py; f modified orca/lib/repo_visibility.py; f modified orca/lib/report_to.py)"
hold deploy "the relay's code" "$(f modified apps/bot-network/src/relay.ts)"
hold deploy "the relay's packages and settings" "$(f modified apps/bot-network/package.json; f modified apps/bot-network/package-lock.json; f modified apps/bot-network/wrangler.jsonc; f modified apps/bot-network/tsconfig.json)"
hold deploy "the scripts of the deploy" "$(f modified apps/bot-network/scripts/deploy.ts; f modified apps/bot-network/scripts/check-deployed.ts)"
hold deploy "a new file that npm or wrangler reads" "$(f added apps/bot-network/.npmrc; f added apps/bot-network/.env)"
hold deploy "the relay's code moved into its tests" "$(f renamed apps/bot-network/tests/relay.ts apps/bot-network/src/relay.ts)" apps/bot-network/src/relay.ts
hold deploy "the relay's code moved into its images" "$(f renamed apps/bot-network/assets/relay.ts apps/bot-network/src/relay.ts)" apps/bot-network/src/relay.ts
hold deploy "a file moved out of the relay" "$(f renamed dev/relay.ts apps/bot-network/src/relay.ts)" apps/bot-network/src/relay.ts
hold deploy "the workflow that deploys the relay" "$(f modified .github/workflows/deploy-bot-network.yml)"
hold release "the version of dark-factory" "$(f modified apps/dark-factory/VERSION)"
hold github "a workflow" "$(f modified .github/workflows/check.yml)"
hold github "the ruleset" "$(f modified .github/rulesets/main.json)"
hold github "the gate itself" "$(f modified .github/scripts/auto-merge-gate.sh)"
hold github "a new file in .github/" "$(f added .github/README.md)"
hold github "a removed workflow" "$(f removed .github/workflows/security.yml)"

# Every HELD pattern still matches a file of the repository, so a move updates
# the list in the same change.
patterns=$(awk '/^HELD="$/ { on = 1; next } on && /^"$/ { exit } on' "$GATE")
files=$(git -C "$ROOT" ls-files)
stale=""
while IFS="$(printf '\t')" read -r _ pattern; do
  [ -n "$pattern" ] || continue
  hit=""
  while IFS= read -r file; do
    # shellcheck disable=SC2254 # the pattern is a glob on purpose
    case "$file" in $pattern) hit=1; break ;; esac
  done <<EOT2
$files
EOT2
  [ -n "$hit" ] || stale="$stale $pattern;"
done <<EOT
$patterns
EOT
if [ -n "$patterns" ] && [ -z "$stale" ]; then
  echo "ok   - every HELD pattern matches a file of the repository"
else
  echo "FAIL - every HELD pattern matches a file of the repository (none for:$stale)"
  FAILURES=$((FAILURES + 1))
fi

# deploy.ts must leave out exactly the relay's files that may merge on their own.
# A file only the gate passes could make a run skip a deploy that no later run
# makes good.
passed=$(printf '%s\n' "$patterns" | sed -n 's|^pass	apps/bot-network/||p')
not_deployed=$(sed -n 's/^const NOT_DEPLOYED = \[\(.*\)\];$/\1/p' "$ROOT/apps/bot-network/scripts/deploy.ts" | tr -d '" ' | tr ',' '\n')
if [ -n "$passed" ] && [ "$passed" = "$not_deployed" ]; then
  echo "ok   - NOT_DEPLOYED in deploy.ts lists the files of the relay that the gate passes"
else
  echo "FAIL - NOT_DEPLOYED in deploy.ts lists the files of the relay that the gate passes (gate: $passed; deploy.ts: $not_deployed)"
  FAILURES=$((FAILURES + 1))
fi

# The pull request itself. Each starts with Auto-merge on and an allowed file.
README="$(f modified README.md)"
AUTO=1 HEAD_SHA_NOW=def456 expect off "a head that moved after the event" "$README"
AUTO=1 HEAD_REPO=fork/r expect off "a branch from a fork" "$README"
AUTO=1 BASE=release expect off "a base other than main" "$README"
AUTO=1 DRAFT=true expect off "a draft" "$README"
AUTO=1 OPTED_OUT=true expect off "the no-auto-merge label" "$README"
OPTED_OUT=true expect none "the no-auto-merge label: Auto-merge never comes on" "$README"
AUTO=1 AUTHOR=someone expect off "an author who is neither the owner nor Dependabot" "$README"
AUTO=1 AUTHOR=o-impostor expect off "an author whose name only starts like the owner's" "$README"
# The owner's pull request waits for the owner while main's rules do not require
# the status that says a change was verified, whatever it touches.
for rules in check crazy-diamond-2 ''; do
  AUTO=1 RULES="$rules" expect off "the owner: only Markdown while main's rules require '$rules'" "$README"
  RULES="$rules" expect none "the owner: Auto-merge never comes on while main's rules require '$rules'" "$README"
done
AUTO=1 RULES=check expect off "the owner: a bot's code and skill while main's rules do not require crazy-diamond" \
  "$(f modified orca/automations/crazy-diamond/scripts/precheck.py; f modified orca/automations/aerosmith/skills/aerosmith/SKILL.md)"
RULES=crazy-diamond expect on "the owner: main's rules require crazy-diamond" "$README"
WORKFLOW="$(f modified .github/workflows/check.yml)"
REVIEW_DESK="$(f modified apps/vscode-extension-review-desk/package.json; f modified apps/vscode-extension-review-desk/package-lock.json)"
# dependabot <on|off|none> <ecosystem> <size> <description> <files>
dependabot() {
  AUTHOR='dependabot[bot]' ECOSYSTEM="$2" UPDATE_TYPE="${3:+version-update:semver-$3}" expect "$1" "Dependabot: $4" "$5"
}
for size in patch minor major; do
  dependabot on npm_and_yarn "$size" "a $size update of npm" "$REVIEW_DESK"
done
for size in patch minor; do
  dependabot on github_actions "$size" "a $size update of an action" "$WORKFLOW"
done
AUTO=1 dependabot off github_actions major "a major update of an action" "$WORKFLOW"
AUTO=1 dependabot off "" "" "an update fetch-metadata could not verify" "$REVIEW_DESK"
AUTO=1 dependabot off npm_and_yarn "" "an update of no known size" "$REVIEW_DESK"
AUTO=1 dependabot off "" patch "an update of no known ecosystem" "$REVIEW_DESK"
AUTO=1 dependabot off docker patch "an update of another ecosystem" "$REVIEW_DESK"
AUTO=1 dependabot off npm_and_yarn invalid "an update of a size nobody knows" "$REVIEW_DESK"
AUTO=1 OPTED_OUT=true dependabot off npm_and_yarn patch "the no-auto-merge label" "$REVIEW_DESK"
AUTO=1 HEAD_REPO=fork/r dependabot off npm_and_yarn patch "a branch from a fork" "$REVIEW_DESK"
# Without the status that says an update was verified, nothing but CI would stand
# between a major update and main.
AUTO=1 RULES=check dependabot off npm_and_yarn major "a major update while main's rules do not require crazy-diamond" "$REVIEW_DESK"
AUTO=1 RULES=crazy-diamond-2 dependabot off npm_and_yarn major "a major update while main's rules require a longer name" "$REVIEW_DESK"
RULES=check dependabot on npm_and_yarn minor "a minor update needs no crazy-diamond in main's rules" "$REVIEW_DESK"

# A worker pushes as the owner. Such a pull request may touch no held file.
WORKED="def456	dependabot[bot]
abc123	o"
FIX="abc123	o"
for size in minor major; do
  PUSHES="$WORKED" OTHER_COMMITS="$FIX" dependabot on npm_and_yarn "$size" "a $size update with a commit of the owner" "$REVIEW_DESK"
done
AUTO=1 PUSHES="$WORKED" OTHER_COMMITS="$FIX" dependabot off npm_and_yarn minor "the owner's commit adds a held file" "$REVIEW_DESK
$(f modified orca/lib/commit_status.py)"
AUTO=1 PUSHES="$WORKED" OTHER_COMMITS="$FIX" dependabot off github_actions patch "a commit of the owner on an update of an action" "$WORKFLOW"
AUTO=1 PUSHES="$WORKED" OTHER_COMMITS="$FIX
fed789	someone" dependabot off npm_and_yarn minor "a commit of someone else that the owner pushed" "$REVIEW_DESK"
AUTO=1 PUSHES="$WORKED" OTHER_COMMITS="abc123	-" dependabot off npm_and_yarn minor "a commit of an author GitHub does not know" "$REVIEW_DESK"
# Whoever pushes writes the author, so a commit that says it is the owner's
# counts only when the owner pushed it.
AUTO=1 PUSHES="def456	dependabot[bot]
abc123	someone" OTHER_COMMITS="$FIX" dependabot off npm_and_yarn minor "a commit in the owner's name that someone else pushed" "$REVIEW_DESK"
AUTO=1 PUSHES="def456	someone
$WORKED" OTHER_COMMITS="$FIX" dependabot off npm_and_yarn minor "a push of someone else before the owner's" "$REVIEW_DESK"
AUTO=1 PUSHES="def456	dependabot[bot]" OTHER_COMMITS="$FIX" dependabot off npm_and_yarn minor "a head nobody is known to have pushed" "$REVIEW_DESK"

# A merge deploys the relay, so its updates wait for the owner at any size.
RELAY_LOCK="$(f modified apps/bot-network/package-lock.json)"
for size in patch minor major; do
  AUTO=1 dependabot off npm_and_yarn "$size" "a $size update of the relay" "$RELAY_LOCK"
  dependabot none npm_and_yarn "$size" "a $size update of the relay never turns Auto-merge on" "$RELAY_LOCK"
  AUTO=1 dependabot off github_actions "$size" "a $size update of an action that the deploy workflow uses" "$WORKFLOW
$(f modified .github/workflows/deploy-bot-network.yml)"
done
AUTO=1 COUNT=3 dependabot off npm_and_yarn patch "a file list cut short by GitHub" "$REVIEW_DESK"
AUTO=1 UPDATE_TYPE=version-update:semver-patch expect off "the owner: an update type does not release a held file" "$WORKFLOW"

# The first and the last commit count as much as any other, however many there are.
# many_commits <on|off> <description> <first author> <last author>: the owner
# wrote every commit between the two.
many_commits() {
  AUTO="$([ "$1" = on ] || echo 1)" AUTHOR='dependabot[bot]' PUSHES="$WORKED" fresh "$REVIEW_DESK"
  awk -v first="$3" -v last="$4" 'BEGIN {
    n = 100000
    for (i = 1; i <= n; i++) print i "\t" (i == 1 ? first : i == n ? last : "o")
  }' > "$FAKE/other_commits"
  ECOSYSTEM=npm_and_yarn UPDATE_TYPE=version-update:semver-minor run_cmd "$GATE"
  report "$1" "Dependabot: many commits, $2"
}
many_commits on "all of the owner" o o
many_commits off "the first of someone else" someone o
many_commits off "the last of someone else" o someone
AUTO=1 COMMIT_COUNT=2 dependabot off npm_and_yarn minor "a commit list cut short by GitHub" "$REVIEW_DESK"
AUTO=1 COMMIT_COUNT=3 PUSHES="$WORKED" OTHER_COMMITS="$FIX" dependabot off npm_and_yarn minor "a commit list with the owner's commit cut short by GitHub" "$REVIEW_DESK"

# What the gate writes.
expect none "a rejected pull request with Auto-merge off is left alone" "$WORKFLOW"
RULES='' dependabot none npm_and_yarn patch "no required check on main: nothing is turned on" "$REVIEW_DESK"
AUTO=1 LISTS_DOWN=1 expect off "no file list from GitHub: Auto-merge goes off" "$README"
AUTO=1 LISTS_DOWN=1 dependabot off npm_and_yarn patch "no list of pushes from GitHub: Auto-merge goes off" "$REVIEW_DESK"
API_DOWN=1 AUTO=1 expect refused "no pull request from GitHub: the run fails before any change" "$README"
# A later push: the same pull request, decided again after a push adds a held
# file.
fresh "$README"
run_cmd "$GATE"
report on "a later push: the first event turns Auto-merge on"
printf '%s\n' "$(f modified apps/pstack-out-of-tree/scripts/install.sh)" >> "$FAKE/files"
run_cmd "$GATE"
report off "a later push: adding install.sh turns Auto-merge off"
if [ ! -f "$FAKE/auto" ] && [ ! -f "$FAKE/labeled" ]; then
  echo "ok   - a later push: Auto-merge and the label end up off"
else
  echo "FAIL - a later push: Auto-merge and the label end up off"
  FAILURES=$((FAILURES + 1))
fi

# The no-auto-merge label added after Auto-merge came on turns it off.
fresh "$README"
run_cmd "$GATE"
report on "the label added later: the first event turns Auto-merge on"
echo true > "$FAKE/opted_out"
run_cmd "$GATE"
report off "the label added later: the labeled event turns Auto-merge off"
rm "$FAKE/opted_out"
run_cmd "$GATE"
report on "the label removed: the unlabeled event turns Auto-merge on again"

# main's rules require crazy-diamond again: the next event decides again.
RULES=check fresh "$README"
run_cmd "$GATE"
report none "the status required again: Auto-merge stays off before"
rm "$FAKE/rules"
run_cmd "$GATE"
report on "the status required again: the next event turns Auto-merge on"

# A stacked pull request: its base becomes main once the one below it merges,
# and later another branch again.
BASE=below fresh "$README"
run_cmd "$GATE"
report none "a stacked pull request: Auto-merge stays off while its base is another branch"
rm "$FAKE/base"
run_cmd "$GATE"
report on "a stacked pull request: deciding again after its base became main turns Auto-merge on"
echo below > "$FAKE/base"
run_cmd "$GATE"
report off "a stacked pull request: deciding again after its base left main turns Auto-merge off"
if grep -qE '^    types: \[.*synchronize, .*labeled, unlabeled\]$' "$WF"; then
  echo "ok   - auto-merge.yml runs on a push, labeled, and unlabeled"
else
  echo "FAIL - auto-merge.yml runs on a push, labeled, and unlabeled"
  FAILURES=$((FAILURES + 1))
fi

# The workflow runs the script of the base commit, never the pull request's.
checkouts=$(grep -c 'uses: actions/checkout@' "$WF" || true)
base_refs=$(grep -cx '          ref: ${{ github.event.pull_request.base.sha }}' "$WF" || true)
if [ "$checkouts" -eq 1 ] && [ "$base_refs" -eq "$checkouts" ]; then
  echo "ok   - the checkout in auto-merge.yml takes the base commit"
else
  echo "FAIL - the checkout in auto-merge.yml takes the base commit ($base_refs of $checkouts)"
  FAILURES=$((FAILURES + 1))
fi

# step <base dir>: runs the run: block of the gate job's last step inside
# <base dir>, which stands for the base checkout.
step() {
  local block
  block=$(awk '
    /^        run: \|$/ { grab = 1; out = ""; next }
    grab && /^          / { out = out substr($0, 11) "\n"; next }
    grab { grab = 0 }
    END { printf "%s", out }' "$WF")
  (cd "$1" && bash -e -c "$block")
}
NO_SCRIPT="$SANDBOX/base-without-script"
WITH_SCRIPT="$SANDBOX/base-with-script"
mkdir -p "$NO_SCRIPT" "$WITH_SCRIPT/.github"
cp -R "$ROOT/.github/scripts" "$WITH_SCRIPT/.github/scripts"
AUTO=1 fresh "$README"
run_cmd step "$NO_SCRIPT"
report none "workflow: a base without the script changes nothing"
fresh "$README"
run_cmd step "$WITH_SCRIPT"
report on "workflow: the base script turns Auto-merge on for an allowed change"
AUTO=1 fresh "$(f modified .github/scripts/auto-merge-gate.sh; f modified README.md)"
run_cmd step "$WITH_SCRIPT"
report off "workflow: a pull request that rewrites the base's held list is turned off"

# A new base arrives as the event edited, and so does a new title or text. GitHub
# reads a required check only from the newest run of its workflow, so a run of
# auto-merge.yml for a new title would replace the gate's result, and a skipped
# job counts as passed. So another workflow follows edited, and calls
# auto-merge.yml only for a new base.
BASE_WF="$ROOT/.github/workflows/auto-merge-base-change.yml"
# same <want> <got> <description>
same() {
  if [ "$1" = "$2" ]; then
    echo "ok   - $3"
  else
    printf 'FAIL - %s\n  want: %s\n  got:  %s\n' "$3" "$1" "$2"
    FAILURES=$((FAILURES + 1))
  fi
}
# part <file> <first line>: the lines under <first line> that are indented more
# than it, without comments and blank lines.
part() {
  awk -v first="$2" '
    { line = $0; sub(/[ ]*#.*/, "", line); if (line == "") next; match(line, /^ */) }
    on && RLENGTH <= depth { exit }
    on { print line }
    line == first { on = 1; depth = RLENGTH }' "$1" 2>/dev/null || true
}
same 0 "$(part "$WF" on: | grep -c edited || true)" "auto-merge.yml does not run on edited, so a new title leaves the required check alone"
same 1 "$(part "$WF" on: | grep -cx '  workflow_call:' || true)" "auto-merge.yml can be called"
same "  pull_request:
    types: [edited]" "$(part "$BASE_WF" on:)" "auto-merge-base-change.yml runs on edited and nothing else"
same "  decide:
    name: Decide again for the new base
    if: github.event.changes.base
    permissions:
$(part "$WF" '    permissions:')
    uses: \$/.github/workflows/auto-merge.yml" "$(part "$BASE_WF" jobs:)" \
  "auto-merge-base-change.yml only calls auto-merge.yml, for a new base, and with the gate job's permissions"

# A cancelled decision for a new base stays on the head as a check that did not
# succeed, because no later run of auto-merge.yml replaces the check of another
# workflow. So nothing may cancel it. Two decisions at once could end with the
# older one's write, so every gate job of a pull request takes its turn. The last
# one then fits the pull request, because the gate reads the base and the labels
# itself, as the cases with a later label and a stacked pull request show.
same '  group: ${{ github.workflow }}-${{ github.event.action == '"'edited'"' && github.run_id || github.event.pull_request.number }}
  cancel-in-progress: true' "$(part "$WF" concurrency:)" \
  "a run of auto-merge.yml cancels only an older run of its own, never a decision for a new base"
same '      group: auto-merge-gate-${{ github.event.pull_request.number }}
      cancel-in-progress: false
      queue: max' "$(part "$WF" '    concurrency:')" \
  "the gate jobs of a pull request, for a new base too, take turns, and none loses its turn"
if grep -qF '"context": "Decide again for the new base' "$ROOT/.github/rulesets/main.json"; then
  echo "FAIL - main.json does not require the job of auto-merge-base-change.yml, which a new title skips"
  FAILURES=$((FAILURES + 1))
else
  echo "ok   - main.json does not require the job of auto-merge-base-change.yml, which a new title skips"
fi

# The ruleset requires only checks some workflow job reports, by name, and the
# status crazy-diamond writes. The gate lets a major update and the owner's
# changes through only where main's rules require that one. Its line names no
# app, because a person's token writes it, while GitHub Actions has to report
# every other.
MARK="$(sed -n 's/^MARK="\(.*\)"$/\1/p' "$GATE")"
RULESET="$ROOT/.github/rulesets/main.json"
contexts=$(grep -o '"context": "[^"]*"' "$RULESET" | sed 's/^"context": "//; s/"$//')
missing=""
while IFS= read -r ctx; do
  [ "$ctx" != "$MARK" ] || continue
  grep -qxF "    name: $ctx" "$ROOT"/.github/workflows/*.yml || missing="$missing $ctx;"
done <<EOT
$contexts
EOT
if [ -n "$contexts" ] && [ -z "$missing" ]; then
  echo "ok   - every required check in main.json but $MARK is a job a workflow runs"
else
  echo "FAIL - every required check in main.json but $MARK is a job a workflow runs (missing:$missing)"
  FAILURES=$((FAILURES + 1))
fi
appless=$(grep '"context": ' "$RULESET" | grep -v '"integration_id": 15368' || true)
if [ -n "$MARK" ] && [ "$(printf '%s' "$appless" | tr -d ' ,')" = "{\"context\":\"$MARK\"}" ]; then
  echo "ok   - main.json requires the status $MARK from anyone, and every other check from GitHub Actions"
else
  echo "FAIL - main.json requires the status $MARK from anyone, and every other check from GitHub Actions (without an app: $appless)"
  FAILURES=$((FAILURES + 1))
fi

# The required check-repo (ubuntu-latest) job waits for every test job a pull
# request runs, so one failed shard fails it. Only macOS, which runs on main,
# stays out.
CHECK="$ROOT/.github/workflows/check.yml"
test_jobs=$(sed -n 's/^  \(test-[a-z0-9-]*\):$/\1/p' "$CHECK" | grep -vx test-macos)
needs=$(awk '/^  check-repo-ubuntu:$/ { on = 1; next } on && /^  [a-z]/ { exit } on && /^    needs:/ { print }' "$CHECK")
unawaited=""
for job in $test_jobs; do
  grep -qE "[[ ,]${job}[],]" <<< "$needs" || unawaited="$unawaited $job"
done
if grep -qxF '    name: check-repo (ubuntu-latest)' "$CHECK" && [ -n "$test_jobs" ] && [ -z "$unawaited" ] \
  && grep -qxF 'check-repo (ubuntu-latest)' <<< "$contexts"; then
  echo "ok   - main.json requires check-repo (ubuntu-latest), which waits for$(printf ' %s' $test_jobs)"
else
  echo "FAIL - main.json requires check-repo (ubuntu-latest), which waits for every test job but macOS (missing:$unawaited)"
  FAILURES=$((FAILURES + 1))
fi

# A gate run that failed, or that has not yet turned Auto-merge off after a
# push, stops the merge only while the ruleset requires the gate job.
gate_name=$(sed -n 's/^    name: //p' "$WF")
if [ -n "$gate_name" ] && grep -qxF "$gate_name" <<< "$contexts"; then
  echo "ok   - main.json requires the gate job ($gate_name)"
else
  echo "FAIL - main.json requires the gate job ('$gate_name')"
  FAILURES=$((FAILURES + 1))
fi

if [[ "$FAILURES" -gt 0 ]]; then
  echo "test-auto-merge: $FAILURES failure(s)." >&2
  exit 1
fi
echo "test-auto-merge: all passed."
