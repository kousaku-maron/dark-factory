#!/usr/bin/env bash
set -euo pipefail

# Tests that dev/select-tests.sh, which .github/workflows/check.yml and
# run-all.sh --changed run, picks the entry points each kind of change needs: a
# pull request runs the tests of the components it changes, and of what uses
# the files it changes, on ubuntu, and in the Bash 3.2 jobs only for a file
# that needs them, and never runs macOS, while any other event selects every entry
# point for ubuntu and for macOS. Neither macOS nor the
# Bash 3.2 jobs run orca/'s tests, and the Bash 3.2 jobs skip the relay's too.
#
#   ./dev/test-select-tests.sh
#
# The other paths and comments below are of the made-up repository:
# test-reads-only: dev/select-tests.sh dev/lib/test-users.awk dev/lib/repo-files.sh dev/lib/take-turn.sh dev/run-all.sh dev/lib/system-bash.sh .github/workflows/check.yml

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/lib/system-bash.sh"
ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)"
SANDBOX="$(mktemp -d)"
trap 'rm -rf "$SANDBOX"' EXIT
export HOME="$SANDBOX/home"
mkdir -p "$HOME"
export GIT_CONFIG_NOSYSTEM=1 GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.com \
  GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.com
FAILURES=0

check() {
  if [[ "$2" == "$3" ]]; then
    echo "ok   - $1"
  else
    printf 'FAIL - %s\n  want: %s\n  got:  %s\n' "$1" "$2" "$3"
    FAILURES=$((FAILURES + 1))
  fi
}

# A sandbox repository with stand-ins for this repository's entry points.
REPO="$SANDBOX/repo"
mkdir -p "$REPO/dev/lib"
cp "$ROOT/dev/run-all.sh" "$ROOT/dev/select-tests.sh" "$REPO/dev/"
cp "$ROOT/dev/lib/repo-files.sh" "$ROOT/dev/lib/take-turn.sh" "$ROOT/dev/lib/test-users.awk" "$REPO/dev/lib/"
for t in dev/check-repo.sh dev/test-auto-merge.sh dev/test-check-repo.sh dev/test-marketplace.sh dev/test-release-dark-factory.sh \
  orca/lib/tests/test-lib.sh \
  orca/automations/tests/test-owner-contact.sh \
  orca/automations/bot-a/tests/test-bot-a.sh \
  orca/automations/bot-b/tests/test-bot-b.sh \
  orca/plugins/panel/tests/test-panel.sh \
  apps/dark-factory/tests/test-install.sh \
  apps/pstack-out-of-tree/tests/test-framework.sh \
  plugins/mstack/tests/test-add-formal-verification-oracle.sh \
  plugins/mstack/tests/test-mstack.sh \
  apps/bot-network/tests/test-bot-network.sh; do
  mkdir -p "$REPO/$(dirname "$t")"
  printf '#!/usr/bin/env bash\n' > "$REPO/$t"
  chmod +x "$REPO/$t"
done
ALL="dev/check-repo.sh apps/bot-network/tests/test-bot-network.sh apps/dark-factory/tests/test-install.sh apps/pstack-out-of-tree/tests/test-framework.sh dev/test-auto-merge.sh dev/test-check-repo.sh dev/test-marketplace.sh dev/test-release-dark-factory.sh orca/automations/bot-a/tests/test-bot-a.sh orca/automations/bot-b/tests/test-bot-b.sh orca/automations/tests/test-owner-contact.sh orca/lib/tests/test-lib.sh orca/plugins/panel/tests/test-panel.sh plugins/mstack/tests/test-add-formal-verification-oracle.sh plugins/mstack/tests/test-mstack.sh"
MAC_ALL="dev/check-repo.sh apps/bot-network/tests/test-bot-network.sh apps/dark-factory/tests/test-install.sh apps/pstack-out-of-tree/tests/test-framework.sh dev/test-auto-merge.sh dev/test-check-repo.sh dev/test-marketplace.sh dev/test-release-dark-factory.sh plugins/mstack/tests/test-add-formal-verification-oracle.sh plugins/mstack/tests/test-mstack.sh"
# workerd, which the relay's tests start, does not run in the container.
BASH32_ALL="dev/check-repo.sh apps/dark-factory/tests/test-install.sh apps/pstack-out-of-tree/tests/test-framework.sh dev/test-auto-merge.sh dev/test-check-repo.sh dev/test-marketplace.sh dev/test-release-dark-factory.sh plugins/mstack/tests/test-add-formal-verification-oracle.sh plugins/mstack/tests/test-mstack.sh"
# A shell script known only by its shebang, outside orca/.
mkdir -p "$REPO/.agents/skills/s"
printf '#!/bin/sh\necho run\n' > "$REPO/.agents/skills/s/run"
# Who uses whom under orca/: bot-a uses mid, which uses base, and shelled; bot-b
# uses pkg. In orca/automations/tests/, test-owner-contact.sh reads one script and
# the README of every bot, and runs cards.test.js, which uses panel.
# Nothing uses lone: bot-b has its name only in comments, in Markdown, and in
# longer words.
file() {
  mkdir -p "$REPO/$(dirname "$1")"
  printf '%s\n' "${@:2}" > "$REPO/$1"
}
for readme in README orca/README plugins/README apps/bot-network/README apps/pstack-out-of-tree/README; do
  file "$readme.md" "lone"
  file "$readme.ja.md" "lone"
done
file apps/bot-network/assets/flow.svg "lone"
file orca/lib/base.py "X = 1"
file orca/lib/mid.py "from base import X"
file orca/lib/shelled.py "print(1)"
file orca/lib/lone.py "X = 2"
file orca/lib/pkg/__init__.py ""
file orca/lib/pkg/inner.py "X = 3"
file orca/lib/data.json "{}"
file orca/lib/tests/test_lib.py "import base"
file orca/automations/bot-a/scripts/run.py "import mid"
file orca/automations/bot-a/install.sh '#!/usr/bin/env bash' 'exec python3 "$HERE/../../lib/shelled.py" "$@"'
file orca/automations/bot-a/scripts/more.py "X = 5"
file orca/automations/bot-a/README.md "bot-a"
file orca/automations/bot-a/README.ja.md "bot-a"
file orca/automations/bot-a/skills/bot-a/SKILL.md "bot-a"
file orca/automations/bot-a/assets/flow.svg "bot-a"
file orca/plugins/panel/README.md "panel"
file orca/automations/bot-b/scripts/run.py "# lone" "  # import lone" "from pkg.inner import X" "alone = loner = lone_2 = X"
file orca/automations/bot-b/scripts/page.js "  // lone"
file orca/automations/bot-b/README.md "lone"
file orca/automations/bot-b/skills/bot-b/SKILL.md "lone"
file orca/automations/tests/cards.test.js 'open("../../plugins/panel/panel.js")'
OWNER_CONTACT=orca/automations/tests/test-owner-contact.sh
owner_contact() { file "$OWNER_CONTACT" '#!/usr/bin/env bash' 'node "$HERE/cards.test.js"' "$@"; }
owner_contact "# test-reads: orca/automations/<bot>/scripts/run.py orca/automations/<bot>/README.md" 'for bot in "$DIR"/*/; do cat "$bot/README.md"; done'
file orca/plugins/panel/panel.js "show()"
file apps/bot-network/scripts/deploy.ts "export {}"
# The tools: dev/test-check-repo.sh copies the repository to run check-repo.sh,
# which reads two files and names new-automation.sh, and that copies the
# template. dev/test-auto-merge.sh reads the gate and every workflow.
file dev/check-repo.sh '#!/usr/bin/env bash' 'perl "$SCRIPT_DIR/lib/check-words.pl" dev/japanese-allowlist.txt' 'echo "Run dev/new-automation.sh."'
file dev/lib/check-words.pl '# no-one.sh' 'print 1'
file dev/japanese-allowlist.txt "a.md"
file dev/new-automation.sh '#!/usr/bin/env bash' 'cp -R dev/automation-template "$1"' 'echo "Add it to orca/README.md."'
file dev/automation-template/README.md "x"
file dev/automation-template/run.py "x"
file dev/test-check-repo.sh '#!/usr/bin/env bash' "# test-reads-only: dev/check-repo.sh" 'cp "$ROOT/$f" "$SANDBOX/$f"' 'cat "$ROOT/README.md"' 'rm playbooks/gone-too.md'
file dev/test-auto-merge.sh '#!/usr/bin/env bash' 'GATE="$ROOT/.github/scripts/gate.sh"' 'grep name "$ROOT"/.github/workflows/*.yml' 'echo dev/check-repo.sh dev/new-automation.sh README.md'
file .github/scripts/gate.sh '#!/usr/bin/env bash' '. "$HERE/words.sh"'
file .github/scripts/words.sh 'WORDS=1'
file .github/scripts/no-one.sh '#!/usr/bin/env bash' 'dev/test-marketplace.sh'
file .github/workflows/gate.yml 'run: .github/scripts/no-one.sh'
file apps/pstack-out-of-tree/tests/test-framework.sh '#!/usr/bin/env bash' 'cat "$ROOT/recipes/ja/README.md"'
file apps/pstack-out-of-tree/recipes/ja/README.md "x"
# Files that only have to be here, because a deleted one runs more tests.
for path in AGENTS.md CLAUDE.md docs/guide.md .agents/capture/page.mjs .agents/skills/bot-a/SKILL.md .agents/skills/bot-a-model/Model.tla \
  .agents/skills/bot-a-model/check.sh .agents/skills/bot-ab-model/SKILL.md .claude/skills/bot-a-model .claude-plugin/marketplace.json \
  .github/dependabot.yml apps/bot-network/src/index.ts apps/pstack-out-of-tree/playbooks/wrapper-pr.md apps/pstack-out-of-tree/scripts/install.sh \
  apps/pstack-out-of-tree/scripts/lib/cleanliness.sh apps/vscode-extension-review-desk/src/extension.ts dev/flow-picture.mjs dev/flow-picture/a.mjs \
  apps/dark-factory/VERSION apps/dark-factory/install.sh apps/dark-factory/src/commands/main.blood \
  plugins/mstack/skills/capture/SKILL.md plugins/mstack/skills/capture/scripts/capture.mjs plugins/mstack/y; do
  file "$path" "x"
done
printf 'ignored.txt\n' > "$REPO/.gitignore"
git -C "$REPO" init -q -b main
git -C "$REPO" add -A
git -C "$REPO" commit -qm base

# shard_list <n>: the JSON list of n shards.
shard_list() {
  local k=1 list=""
  while [[ "$k" -le "$1" ]]; do
    list="$list${list:+,}\"$k/$1\""
    k=$((k + 1))
  done
  echo "[$list]"
}

# outputs <ubuntu tests> <Bash 3.2 tests> [<macOS tests>]: the lines
# select-tests.sh prints when ubuntu runs the first list, the Bash 3.2 jobs the
# second and macOS the third, an empty one meaning they do not run, in
# $UBUNTU_SHARDS, $BASH32_SHARDS and $MACOS_SHARDS shards, by default one each.
outputs() {
  local bash32_shards=0 mac_shards=0
  [[ -z "$2" ]] || bash32_shards="${BASH32_SHARDS:-1}"
  [[ -z "${3:-}" ]] || mac_shards="${MACOS_SHARDS:-1}"
  echo "ubuntu_tests=$1"
  echo "ubuntu_shards=$(shard_list "${UBUNTU_SHARDS:-1}")"
  echo "macos_tests=${3:-}"
  echo "macos_shards=$(shard_list "$mac_shards")"
  echo "bash32_tests=$2"
  echo "bash32_shards=$(shard_list "$bash32_shards")"
}

# changed <what> <ubuntu tests> <Bash 3.2 tests> <path>...: checks a pull request
# that changes the paths.
changed() {
  local what="$1" ubuntu="$2" bash32="$3"
  shift 3
  check "$what" "$(outputs "$ubuntu" "$bash32")" "$(printf '%s\n' "$@" | "$REPO/dev/select-tests.sh" --changed)"
}

BOT_A="dev/check-repo.sh orca/automations/bot-a/tests/test-bot-a.sh"
BOT_A_RUN="$BOT_A $OWNER_CONTACT"
ORCA="dev/check-repo.sh orca/automations/bot-a/tests/test-bot-a.sh orca/automations/bot-b/tests/test-bot-b.sh orca/automations/tests/test-owner-contact.sh orca/lib/tests/test-lib.sh orca/plugins/panel/tests/test-panel.sh"
# Every test under orca/, and the two that check that orca/ files exist.
ORCA_GONE="dev/check-repo.sh dev/test-auto-merge.sh ${ORCA#* } plugins/mstack/tests/test-add-formal-verification-oracle.sh"
MSTACK="dev/check-repo.sh dev/test-marketplace.sh plugins/mstack/tests/test-add-formal-verification-oracle.sh plugins/mstack/tests/test-mstack.sh"
FRAMEWORK="dev/check-repo.sh apps/pstack-out-of-tree/tests/test-framework.sh"

changed "one bot: its tests, ubuntu only" "$BOT_A" "" orca/automations/bot-a/scripts/more.py
changed "a bot's instructions to its agent: its tests, ubuntu only" "$BOT_A" "" orca/automations/bot-a/skills/bot-a/SKILL.md
changed "a file of a bot that a test reads for every bot: that test too" "$BOT_A_RUN" "" orca/automations/bot-a/scripts/run.py
changed "the README of a bot: only the test that reads it" "dev/check-repo.sh $OWNER_CONTACT" "" orca/automations/bot-a/README.md
changed "the README of a bot that no test reads, and pictures: dev/check-repo.sh" dev/check-repo.sh "" \
  orca/automations/bot-a/README.ja.md orca/automations/bot-a/assets/flow.svg orca/plugins/panel/README.md
changed "the README of an app, and its pictures: dev/check-repo.sh" dev/check-repo.sh "" \
  apps/bot-network/README.md apps/bot-network/assets/flow.svg apps/pstack-out-of-tree/README.md plugins/README.md plugins/README.ja.md
changed "a deleted picture of a README: the test that checks that files exist" "dev/check-repo.sh dev/test-auto-merge.sh" "" \
  apps/bot-network/assets/gone.svg
changed "a README that a test of the app names: that app's tests, ubuntu only" "$FRAMEWORK" "" apps/pstack-out-of-tree/recipes/ja/README.md
changed "the shared bot test: itself, ubuntu only" "dev/check-repo.sh orca/automations/tests/test-owner-contact.sh" "" \
  orca/automations/tests/test-owner-contact.sh
LIB_A="dev/check-repo.sh orca/automations/bot-a/tests/test-bot-a.sh orca/lib/tests/test-lib.sh"
changed "a module a bot imports: that bot and orca/lib" "$LIB_A" "" orca/lib/mid.py
changed "a module a bot uses through another module: that bot and orca/lib" "$LIB_A" "" orca/lib/base.py
changed "a module a bot's shell script runs by path: that bot and orca/lib" "$LIB_A" "" orca/lib/shelled.py
changed "a file of a package: the bot that imports the package, and orca/lib" \
  "dev/check-repo.sh orca/automations/bot-b/tests/test-bot-b.sh orca/lib/tests/test-lib.sh" "" orca/lib/pkg/inner.py
changed "a module named only in comments, Markdown, and longer words: orca/lib" \
  "dev/check-repo.sh orca/lib/tests/test-lib.sh" "" orca/lib/lone.py
changed "orca/lib/tests/: itself" "dev/check-repo.sh orca/lib/tests/test-lib.sh" "" orca/lib/tests/test_lib.py
changed "a plugin: its tests and those that name it" \
  "dev/check-repo.sh orca/automations/tests/test-owner-contact.sh orca/plugins/panel/tests/test-panel.sh" "" orca/plugins/panel/panel.js
file orca/plugins/panel/src/tests/test-deep.sh '#!/usr/bin/env bash'
changed "an entry point deeper in a plugin: itself too" \
  "dev/check-repo.sh orca/automations/tests/test-owner-contact.sh orca/plugins/panel/src/tests/test-deep.sh orca/plugins/panel/tests/test-panel.sh" "" \
  orca/plugins/panel/src/tests/test-deep.sh
rm -r "$REPO/orca/plugins/panel/src"
changed "the orca/ README: dev/check-repo.sh" dev/check-repo.sh "" orca/README.md orca/README.ja.md
changed "a data file in orca/lib/: every orca/ test" "$ORCA" "" orca/lib/data.json
UBUNTU_SHARDS=2
changed "a deleted module: every orca/ test and the two that check that files exist" "$ORCA_GONE" "" orca/lib/gone.py
changed "a deleted file of a package: every orca/ test and the two that check that files exist" "$ORCA_GONE" "" orca/lib/pkg/gone.py
changed "a renamed module: every orca/ test and the two that check that files exist" "$ORCA_GONE" "" orca/lib/gone.py orca/lib/lone.py
unset UBUNTU_SHARDS
changed "a deleted file of a bot: as another file of that bot, and the two that check that files exist" \
  "dev/check-repo.sh dev/test-auto-merge.sh ${BOT_A#* } plugins/mstack/tests/test-add-formal-verification-oracle.sh" "" orca/automations/bot-a/scripts/gone.py
changed "a deleted instruction to its agent: the same" \
  "dev/check-repo.sh dev/test-auto-merge.sh ${BOT_A#* } plugins/mstack/tests/test-add-formal-verification-oracle.sh" "" orca/automations/bot-a/skills/bot-a/gone.md
UBUNTU_SHARDS=2
changed "a deleted bot: every orca/ test and the two that check that files exist" "$ORCA_GONE" "" orca/automations/bot-gone/scripts/run.py
changed "a file of no bot, module, or plugin: every orca/ test and, deleted, those two" "$ORCA_GONE" "" orca/automations/notes.txt
unset UBUNTU_SHARDS

PANEL=orca/plugins/panel/
panel_reason() { echo "${1:-orca/lib/lone.py}" | "$REPO/dev/select-tests.sh" --changed --why | sed -n "s|^${PANEL}tests/test-panel.sh$(printf '\t')||p"; }
for code in 'importlib.import_module(name)' 'from importlib import import_module' 'import runpy as r' '__import__(name)' 'runpy.run_path(p)' 'pkgutil.iter_modules()' \
  'open(f"{name}.py")' 'open(name + ".py")' "open(name + '.py')" 'python3 "$1/$name.py"' 'python3 "$dir"/*.py' \
  'open("%s.py" % name)' 'cat lib/$name' 'cat "$ROOT/lib/"$name' 'cat lib/{a,b}' 'cat lib/*'; do
  file orca/plugins/panel/panel.js "$code"
  check "a file with $code uses every module" "${PANEL}panel.js computes a module name; changed orca/lib/lone.py" "$(panel_reason)"
done
for code in 'open("state.py")' 'open(name + ".pyc")' '# importlib.import_module(name)' $'import runpy\nimport importlib.util' 'cat lib/name' \
  "open(name + '.py')  # test-reads: nothing" "# test-reads: orca/lib/base.py"$'\n'"open(name + '.py')"; do
  file orca/plugins/panel/panel.js "$code"
  check "a file with $code does not" "" "$(panel_reason)"
done
file orca/plugins/panel/panel.js "# test-reads: orca/lib/lone.py" "open(name + '.py')"
check "a computed name with a comment on what it reads uses that" "${PANEL}panel.js reads orca/lib/lone.py; changed orca/lib/lone.py" "$(panel_reason)"
file orca/plugins/panel/panel.js "# test-reads: orca/lib/lone.py" "open(name + '.py')" "open(name + '.py')"
check "and does not stand for another line" "${PANEL}panel.js computes a module name; changed orca/lib/mid.py" "$(panel_reason orca/lib/mid.py)"
file orca/plugins/panel/panel.js "# test-reads: orca/lib/base.py" "# test-reads: orca/lib/lone.py" "open(name + '.py')"
check "of two such comments in a row, the first counts" "${PANEL}panel.js reads orca/lib/base.py; changed orca/lib/base.py" "$(panel_reason orca/lib/base.py)"
check "and the second" "${PANEL}panel.js reads orca/lib/lone.py; changed orca/lib/lone.py" "$(panel_reason)"
check "and they stand for the line below them" "" "$(panel_reason orca/lib/mid.py)"
file orca/plugins/panel/panel.js "# test-reads: orca/lib/base.py" "open(name + '.py')  # test-reads: orca/lib/lone.py" "open(name + '.py')"
check "a comment above a line that ends in one stands for that line alone" "${PANEL}panel.js computes a module name; changed orca/lib/mid.py" "$(panel_reason orca/lib/mid.py)"
file orca/plugins/panel/panel.js "# test-reads: orca/lib/renamed.py" "open(name + '.py')"
check "a comment on a file that is gone uses every module" "${PANEL}panel.js names orca/lib/renamed.py, which no file has; changed orca/lib/lone.py" "$(panel_reason)"
file orca/plugins/panel/panel.js 'read("automations/bot-b/scripts/run.py")'
check "a file that names a bot uses that bot" "${PANEL}panel.js names bot-b; changed orca/automations/bot-b/scripts/run.py" \
  "$(panel_reason orca/automations/bot-b/scripts/run.py)"
check "but not for the bot's instructions to its agent" "" "$(panel_reason orca/automations/bot-b/skills/bot-b/SKILL.md)"
check "and what that bot uses" "${PANEL}panel.js names bot-b; orca/automations/bot-b/scripts/run.py names pkg; changed orca/lib/pkg/inner.py" \
  "$(panel_reason orca/lib/pkg/inner.py)"
check "and no other bot" "" "$(panel_reason orca/automations/bot-a/scripts/run.py)"
git -C "$REPO" checkout -q orca/plugins/panel/panel.js

# A bot that a file only mentions is not used. bot-b mentions bot-a here.
RUN_B=orca/automations/bot-b/scripts/run.py
INNER=orca/lib/pkg/inner.py
BOT_A_AND_B="$BOT_A orca/automations/bot-b/tests/test-bot-b.sh"
of_bot_a() { changed "$1" "$2" "" orca/automations/bot-a/scripts/more.py; }
file "$INNER" '"""What bot-a and its like call."""' "X = 3"
of_bot_a "a bot named in the docstring of a module: not what uses the module" "$BOT_A"
git -C "$REPO" checkout -q "$INNER"
file "$RUN_B" 'print("bot-a has not run yet")'
of_bot_a "a bot named in a message of another bot: not that one" "$BOT_A"
for code in 'join(ORCA, "automations", name)' $'join(\n    ORCA,\n    "automations",\n    name)' 'ORCA / "automations" / name' 'DIR="$ROOT/orca/automations"' 'x = root + "/automations/"' \
  'cat orca/automations/bot-a/run' 'cat automations/bot-b-2/run' 'cat automations/$name/run' 'f"see automations/{name}/run"' 'cat automations/*/run' '"cat automations/%s/run" % name' \
  '"cat automations/" + name' 'sh -c "cat automations/"$name' 'cat ../../bot-a/run' 'join(HERE, "..", "bot-a")' 'cat "$HERE/../$name/run"' 'cat "$HERE/../"$name' 'cat ../*/run' \
  'f"{HERE}/../{name}/run"' 'join(HERE, "..", name)' 'path.resolve(HERE, "..", name)' 'cat "$DIR/bot-a/scripts/run"' 'join(DIR, "bot-a", "tests")' 'cat "$DIR/bot-a/skills/x"'; do
  file "$RUN_B" 'name = "bot-a"' "$code"
  of_bot_a "a bot that names another and has $code: that one too" "$BOT_A_AND_B"
done
for code in 'state["automations"]' 'run(["automations", "list"])' 'orca("automations", "list")' '{"bots": [], "automations": []}' '"""Reads orca/automations/<name>/."""' \
  'print("see orca/automations")' '"orca/automations holds the bots"' "f\"it is '../{SHA}'\"" "f\"a path without '..', not {bad}\"" 'join(HERE, "..", "skills")' 'cat "$HERE/../notes.txt"' 'cat ../bot-a-notes' \
  'cat "$ROOT/orca/automations/bot-b/scripts/run"' 'join(ORCA, "automations", "bot-b", "scripts")' 'join(DIR, "bot-b", "scripts")' 'cat ../bot-b/run' \
  'join(HOME, "config", "automations", name)' 'cat "$HOME/config/automations/$name.yaml"'; do
  file "$RUN_B" 'name = "bot-a"' "$code"
  of_bot_a "a bot that names another and has $code: not that one" "$BOT_A"
done
file "$RUN_B" "from pkg.inner import NAME" 'join(ORCA, "automations", NAME)'
file "$INNER" 'NAME = "bot-a"'
of_bot_a "the name in a module and the path in the bot that uses it: that bot too" "$BOT_A_AND_B"
file "$RUN_B" "from pkg.inner import folder" 'folder("bot-a")'
file "$INNER" 'def folder(name): return join(ORCA, "automations", name)'
of_bot_a "the path in the module and the name in the bot: that bot too" "$BOT_A_AND_B"
git -C "$REPO" checkout -q "$INNER"
file "$RUN_B" 'name = "bot-a"'
file "${PANEL}panel.js" 'run("orca/automations/bot-b/scripts/run.py")'
of_bot_a "a bot named in one that a plugin runs: the plugin's tests, and not that bot's" "$BOT_A orca/automations/tests/test-owner-contact.sh orca/plugins/panel/tests/test-panel.sh"
check "--why names the files between them" "${PANEL}panel.js names bot-b; $RUN_B names bot-a; changed orca/automations/bot-a/scripts/more.py" \
  "$(panel_reason orca/automations/bot-a/scripts/more.py)"
git -C "$REPO" checkout -q "$RUN_B" "${PANEL}panel.js"
owner_contact "# test-reads: nothing" 'for bot in "$DIR"/*/; do :; done' 'check bot-a'
of_bot_a "a bot that a shared test names: that test too" "$BOT_A $OWNER_CONTACT"
git -C "$REPO" checkout -q "$OWNER_CONTACT"

mkdir "$SANDBOX/no-awk"
printf '#!/bin/sh\nexit 1\n' > "$SANDBOX/no-awk/awk"
chmod +x "$SANDBOX/no-awk/awk"
rc=0; echo orca/lib/lone.py | PATH="$SANDBOX/no-awk:$PATH" "$REPO/dev/select-tests.sh" --changed --why > "$SANDBOX/out" || rc=$?
check "a failing awk fails the run and picks nothing" "1 " "$rc $(cat "$SANDBOX/out")"
owner_contact 'for bot in "$DIR"/*/; do cat "$bot/README.md"; done'
changed "a shared test that lists the bots without saying what it reads: it uses every bot" "$BOT_A_RUN" "" orca/automations/bot-a/scripts/more.py
owner_contact "# test-skips: orca/automations/<bot>/" 'for bot in "$DIR"/*/; do cat "$bot/README.md"; done'
changed "a shared test that skips the bots: not for a bot" "$BOT_A" "" orca/automations/bot-a/scripts/more.py
changed "and still for another file" "${LIB_A% *} $OWNER_CONTACT ${LIB_A##* }" "" orca/lib/mid.py
git -C "$REPO" checkout -q "$OWNER_CONTACT"

# settings.py: orca/lib/settings.py loads the one of every bot by its path, and
# each imports that module. That does not make every bot use every other.
file orca/lib/settings.py "importlib.util.spec_from_file_location('settings', path)  # test-reads: orca/automations/<bot>/settings.py"
file orca/automations/bot-a/settings.py "import settings"
file orca/automations/bot-b/settings.py "import settings"
file orca/plugins/panel/panel.js 'run("orca/lib/settings.py")'
SETTINGS_USERS="$OWNER_CONTACT orca/lib/tests/test-lib.sh orca/plugins/panel/tests/test-panel.sh"
changed "a bot whose settings a module loads: what uses that module, and no other bot" "$BOT_A $SETTINGS_USERS" "" orca/automations/bot-a/scripts/more.py
changed "the settings of a bot: what loads them, and not the bot's own tests" "dev/check-repo.sh $SETTINGS_USERS" "" orca/automations/bot-a/settings.py
changed "the module that loads them: what uses it, and no bot" "dev/check-repo.sh $SETTINGS_USERS" "" orca/lib/settings.py
rm "$REPO/orca/lib/settings.py" "$REPO"/orca/automations/bot-*/settings.py
git -C "$REPO" checkout -q orca/plugins/panel/panel.js

changed "a shell script in a bot: ubuntu only" "$BOT_A" "" orca/automations/bot-a/install.sh
changed "plugins/mstack code: its tests and the marketplace test, ubuntu and Bash 3.2" "$MSTACK" "$MSTACK" \
  plugins/mstack/skills/capture/scripts/capture.mjs
changed "plugins/mstack Markdown: its tests and the marketplace test, ubuntu only" "$MSTACK" "" \
  plugins/mstack/skills/capture/SKILL.md
file plugins/notes/skills/take-notes/SKILL.md "x"
file plugins/notes/README.md "x"
for path in plugins/notes/skills/take-notes/SKILL.md plugins/notes/README.md; do
  changed "Markdown of a new plugin, $path: the marketplace test, ubuntu only" "dev/check-repo.sh dev/test-marketplace.sh" "" "$path"
done
file plugins/notes/tests/test-notes.sh '#!/usr/bin/env bash'
chmod +x "$REPO/plugins/notes/tests/test-notes.sh"
changed "and the tests of that plugin, when it has some" "dev/check-repo.sh dev/test-marketplace.sh plugins/notes/tests/test-notes.sh" "" \
  plugins/notes/skills/take-notes/SKILL.md
rm -r "$REPO/plugins/notes"
changed "the framework: its tests, ubuntu and Bash 3.2" "$FRAMEWORK" "$FRAMEWORK" \
  apps/pstack-out-of-tree/scripts/install.sh
UBUNTU_SHARDS=6 BASH32_SHARDS=3
changed "a script of the framework that dev/test-check-repo.sh rewrites: that test too" "$FRAMEWORK dev/test-check-repo.sh" \
  "$FRAMEWORK dev/test-check-repo.sh" apps/pstack-out-of-tree/scripts/lib/cleanliness.sh
UBUNTU_SHARDS=7
changed "a deleted file that dev/test-check-repo.sh names: that test too, and the one that checks that files exist" \
  "$FRAMEWORK dev/test-auto-merge.sh dev/test-check-repo.sh" "" apps/pstack-out-of-tree/playbooks/gone-too.md
rm "$REPO/apps/pstack-out-of-tree/recipes/ja/README.md"
changed "a deleted README that tests name: those too" "$FRAMEWORK dev/test-auto-merge.sh dev/test-check-repo.sh" "" apps/pstack-out-of-tree/recipes/ja/README.md
git -C "$REPO" checkout -q apps/pstack-out-of-tree/recipes/ja/README.md
unset UBUNTU_SHARDS BASH32_SHARDS
changed "a deleted file of the framework: its tests, and the one that checks that files exist" "$FRAMEWORK dev/test-auto-merge.sh" \
  "$FRAMEWORK dev/test-auto-merge.sh" apps/pstack-out-of-tree/scripts/gone.py
changed "framework Markdown: its tests, ubuntu only" "$FRAMEWORK" "" apps/pstack-out-of-tree/playbooks/wrapper-pr.md
changed "review-desk: dev/check-repo.sh, ubuntu only" dev/check-repo.sh "" \
  apps/vscode-extension-review-desk/src/extension.ts
# The relay's tests and dev/check-repo.sh cost more than one shard's budget.
UBUNTU_SHARDS=2
changed "the relay: its tests, ubuntu only" "dev/check-repo.sh apps/bot-network/tests/test-bot-network.sh" "" \
  apps/bot-network/src/index.ts
changed "the relay's shell script: its tests, and only dev/check-repo.sh under Bash 3.2" \
  "dev/check-repo.sh apps/bot-network/tests/test-bot-network.sh" dev/check-repo.sh apps/bot-network/tests/test-bot-network.sh
UBUNTU_SHARDS=3
RELAY_AND_GATE="dev/check-repo.sh apps/bot-network/tests/test-bot-network.sh dev/test-auto-merge.sh"
changed "a deleted file of the relay: its tests, and the one that checks that the files the gate names exist" "$RELAY_AND_GATE" "" \
  apps/bot-network/src/gone.ts
changed "a renamed file of the relay: as a deleted one" "$RELAY_AND_GATE" "" \
  apps/bot-network/scripts/gone.ts apps/bot-network/src/index.ts
changed "the relay's deploy.ts: its tests, and the one that compares its list with the gate's" "$RELAY_AND_GATE" "" \
  apps/bot-network/scripts/deploy.ts
unset UBUNTU_SHARDS
FACTORY="dev/check-repo.sh apps/dark-factory/tests/test-install.sh"
changed "dark-factory: its tests, ubuntu only" "$FACTORY" "" apps/dark-factory/src/commands/main.blood
changed "a shell script of dark-factory: its tests, ubuntu and Bash 3.2" "$FACTORY" "$FACTORY" apps/dark-factory/install.sh
changed "the version of dark-factory: its tests, and the one of the script that releases it" "$FACTORY dev/test-release-dark-factory.sh" "" \
  apps/dark-factory/VERSION
changed "a deleted file of dark-factory: its tests, and the one that checks that files exist" "$FACTORY dev/test-auto-merge.sh" "" \
  apps/dark-factory/src/gone.blood
changed "orca/ and plugins/mstack together: both sets, and Bash 3.2 without orca/'s" \
  "dev/check-repo.sh dev/test-marketplace.sh orca/automations/bot-a/tests/test-bot-a.sh plugins/mstack/tests/test-add-formal-verification-oracle.sh plugins/mstack/tests/test-mstack.sh" \
  "$MSTACK" orca/automations/bot-a/scripts/more.py plugins/mstack/y
for path in README.md README.ja.md AGENTS.md CLAUDE.md docs/guide.md \
  .agents/capture/page.mjs; do
  changed "$path: dev/check-repo.sh, ubuntu only" dev/check-repo.sh "" "$path"
done
# dev/test-check-repo.sh costs more than a shard's budget in each of its four
# parts, so a change that runs it takes five shards on ubuntu and three under
# Bash 3.2.
CHECK_REPO="dev/check-repo.sh dev/test-check-repo.sh"
UBUNTU_SHARDS=5 BASH32_SHARDS=3
for path in dev/check-repo.sh dev/lib/check-words.pl dev/japanese-allowlist.txt dev/new-automation.sh dev/automation-template/README.md dev/automation-template/run.py; do
  changed "$path: dev/test-check-repo.sh, which uses it, under Bash 3.2 too" "$CHECK_REPO" "$CHECK_REPO" "$path"
done
unset UBUNTU_SHARDS BASH32_SHARDS
GATE="dev/check-repo.sh dev/test-auto-merge.sh"
for path in dev/test-auto-merge.sh .github/scripts/gate.sh .github/scripts/words.sh .github/workflows/gate.yml; do
  changed "$path: dev/test-auto-merge.sh, which uses it, under Bash 3.2 too" "$GATE" "$GATE" "$path"
done
changed "the script that draws the pictures, and Dependabot's settings: dev/check-repo.sh, ubuntu only" dev/check-repo.sh "" \
  dev/flow-picture.mjs dev/flow-picture/a.mjs .github/dependabot.yml
changed ".claude-plugin/marketplace.json: the marketplace test, ubuntu only" "dev/check-repo.sh dev/test-marketplace.sh" "" .claude-plugin/marketplace.json
SKILL_A="dev/check-repo.sh orca/automations/bot-a/tests/test-bot-a.sh plugins/mstack/tests/test-add-formal-verification-oracle.sh"
changed "a project skill named after a bot: that bot's tests and the oracle skill's, ubuntu only" \
  "$SKILL_A" "" .agents/skills/bot-a-model/Model.tla
changed "a project skill symlink under .claude/skills: that bot's tests and the oracle skill's, ubuntu only" \
  "$SKILL_A" "" .claude/skills/bot-a-model
changed "a project skill named as a bot: that bot's tests and the oracle skill's, ubuntu only" \
  "$SKILL_A" "" .agents/skills/bot-a/SKILL.md
changed "a project skill whose name only starts like a bot's: the oracle skill's tests, ubuntu only" \
  "dev/check-repo.sh plugins/mstack/tests/test-add-formal-verification-oracle.sh" "" .agents/skills/bot-ab-model/SKILL.md
changed "a shell script in a bot's project skill: those tests, and Bash 3.2 with the oracle skill's" \
  "$SKILL_A" "dev/check-repo.sh plugins/mstack/tests/test-add-formal-verification-oracle.sh" .agents/skills/bot-a-model/check.sh
changed "a shell script known by its shebang: Bash 3.2 too" \
  "dev/check-repo.sh plugins/mstack/tests/test-add-formal-verification-oracle.sh" \
  "dev/check-repo.sh plugins/mstack/tests/test-add-formal-verification-oracle.sh" .agents/skills/s/run
UBUNTU_SHARDS=10 BASH32_SHARDS=3 MACOS_SHARDS=2
# The jobs run every test through the first four. A workflow and a script that is not a
# test do not use what they name, so no test uses no-one.sh.
for path in dev/run-all.sh .github/workflows/check.yml .github/scripts/run-bash32.sh .github/scripts/install-shellcheck.sh .github/scripts/no-one.sh dev/new.sh dev/lib/gone.pl .github/workflows/new.txt apps/other/a newfolder/a; do
  changed "$path: everything, and Bash 3.2 without orca/'s and the relay's tests" "$ALL" "$BASH32_ALL" orca/lib/lone.py "$path"
done

# A test that counts as using every file says nothing about whether another one
# needs the file.
file dev/test-marketplace.sh '#!/usr/bin/env bash' 'cat "$ROOT/$path"'
changed "a file that only a test with a computed path reaches: everything" "$ALL" "$BASH32_ALL" .github/scripts/no-one.sh
UBUNTU_SHARDS=1 BASH32_SHARDS=1
changed "a file that a test names: that test, and the one with a computed path" \
  "$GATE dev/test-marketplace.sh" "$GATE dev/test-marketplace.sh" .github/scripts/words.sh
git -C "$REPO" checkout -q dev/test-marketplace.sh
owner_contact 'for bot in "$DIR"/*/; do cat "$bot/README.md"; done'
file orca/automations/tests/unused.js "x"
changed "a file that only a test that lists the bots reaches: every orca/ test" "$ORCA" "" orca/automations/tests/unused.js
rm "$REPO/orca/automations/tests/unused.js"
git -C "$REPO" checkout -q "$OWNER_CONTACT"
UBUNTU_SHARDS=10 BASH32_SHARDS=3

for event in schedule workflow_dispatch; do
  check "a $event run: everything, and macOS without orca/'s tests" "$(outputs "$ALL" "" "$MAC_ALL")" "$("$REPO/dev/select-tests.sh" --event "$event")"
done
check "a pull request with no parent to diff: everything, and Bash 3.2 without orca/'s and the relay's tests" "$(outputs "$ALL" "$BASH32_ALL")" \
  "$("$REPO/dev/select-tests.sh" --event pull_request 2> /dev/null)"
unset UBUNTU_SHARDS BASH32_SHARDS MACOS_SHARDS
changed "no change: dev/check-repo.sh, ubuntu only" dev/check-repo.sh ""

# --ubuntu-shard <k>: what the k-th ubuntu job runs.
shard_of() { printf '%s\n' "$2" | "$REPO/dev/select-tests.sh" --changed --ubuntu-shard "$1"; }
# The first shard holds the relay's tests, which cost the most, and the next ones
# dev/check-repo.sh or a part of dev/test-check-repo.sh. Of the rest, the tests of
# the plugins need Node and the others nothing.
k=0
for needs in "node bot-network" shellcheck shellcheck shellcheck shellcheck shellcheck "" node node node; do
  k=$((k + 1))
  check "everything, ubuntu job $k of the 10 shards: its shard, and what it fetches" \
    "$(printf 'shard=%s\ntests=%s\nneeds=%s' "$k/10" "$ALL" "$needs")" "$(shard_of "$k" newfolder/a)"
done
check "one bot, ubuntu job 1: the one shard, with shellcheck for dev/check-repo.sh" \
  "$(printf 'shard=1/1\ntests=%s\nneeds=shellcheck' "$BOT_A")" "$(shard_of 1 orca/automations/bot-a/scripts/more.py)"
check "one bot, ubuntu job 2: nothing to run or to fetch" "$(printf 'shard=\ntests=%s\nneeds=' "$BOT_A")" "$(shard_of 2 orca/automations/bot-a/scripts/more.py)"
rc=0; shard_of 0 README.md > /dev/null 2>&1 || rc=$?
check "--ubuntu-shard 0 is a usage error" 2 "$rc"

T=$'\t'
check "--why names the chain of files from the entry point's component to the change" \
  "dev/check-repo.sh${T}it always runs
orca/automations/bot-a/tests/test-bot-a.sh${T}orca/automations/bot-a/scripts/run.py names mid; orca/lib/mid.py names base; changed orca/lib/base.py
orca/lib/tests/test-lib.sh${T}changed orca/lib/base.py" \
  "$(echo orca/lib/base.py | "$REPO/dev/select-tests.sh" --changed --why)"
check "--why gives every entry point of a full run a reason" "$(tr ' ' '\n' <<<"$ALL" | sed '1d')" \
  "$("$REPO/dev/select-tests.sh" --event schedule --why | sed -n "s/${T}a schedule run takes every entry point\$//p")"
rc=0; "$REPO/dev/select-tests.sh" --changed --why --ubuntu-shard 1 < /dev/null > /dev/null 2>&1 || rc=$?
check "--why with --ubuntu-shard is a usage error" 2 "$rc"

# --needs <k>/<n> <entry point>...: what a macOS or Bash 3.2 job fetches.
check "--needs: a shard with the relay's tests" "needs=node bot-network" \
  "$("$REPO/dev/select-tests.sh" --needs 1/2 dev/check-repo.sh apps/bot-network/tests/test-bot-network.sh)"
check "--needs: the other shard" "needs=shellcheck" \
  "$("$REPO/dev/select-tests.sh" --needs 2/2 dev/check-repo.sh apps/bot-network/tests/test-bot-network.sh)"
rc=0; "$REPO/dev/select-tests.sh" --needs 1/2 > /dev/null 2>&1 || rc=$?
check "--needs without an entry point is a usage error" 2 "$rc"

# A name that check.yml does not know would fetch nothing, and the tests would
# download it themselves.
# shellcheck disable=SC2046 # entry points hold no spaces
needed="$("$ROOT/dev/select-tests.sh" --needs 1/1 $("$ROOT/dev/run-all.sh" --list) | sed 's/^needs=//' | tr ' ' '\n' | sort)"
check "check.yml has a step for each thing that the entry points need, and for nothing else" "$needed" \
  "$(sed -n "s/^ *if: contains(steps.plan.outputs.needs, '\(.*\)')\$/\1/p" "$ROOT/.github/workflows/check.yml" | sort -u)"

check "check.yml installs Blood only in test-ubuntu, outside a pull request, before it chooses the tests" \
  "test-ubuntu: installs Blood if github.event_name != 'pull_request'
test-ubuntu: chooses its tests" \
  "$(awk '
    /^ *#/ { next }
    /^  [^ ].*:$/ { job = $1 }
    /^      - / { when = "always" }
    /^ *(- )?if: / { when = $0; sub(/^ *(- )?if: /, "", when) }
    /install-blood\.sh/ { print job, "installs Blood if", when }
    /--ubuntu-shard/ { print job, "chooses its tests" }' "$ROOT/.github/workflows/check.yml")"

# check.yml starts one ubuntu job for each of the UBUNTU_MAX shards.
max="$(sed -n 's/^UBUNTU_BUDGET=[0-9]* UBUNTU_MAX=\([0-9]*\)$/\1/p' "$ROOT/dev/select-tests.sh")"
jobs="$(sed -n 's/^ *k: \[\(.*\)\]$/\1/p' "$ROOT/.github/workflows/check.yml" | tr ',' '\n' | grep -c .)"
check "check.yml starts UBUNTU_MAX ubuntu jobs" "$max" "$jobs"

# A pull request run checks out the merge commit, whose first parent is the base.
git -C "$REPO" switch -q -c topic
echo change >> "$REPO/orca/automations/bot-b/tests/test-bot-b.sh"
git -C "$REPO" commit -qam "change bot-b"
git -C "$REPO" switch -q main
echo change >> "$REPO/plugins/mstack/tests/test-mstack.sh"
git -C "$REPO" commit -qam "change main"
git -C "$REPO" merge -q --no-ff -m merge topic
check "a pull request run reads what the merge commit adds to the base" \
  "$(outputs "dev/check-repo.sh orca/automations/bot-b/tests/test-bot-b.sh" "")" \
  "$("$REPO/dev/select-tests.sh" --event pull_request)"
git -C "$REPO" switch -q -c rename
git -C "$REPO" mv orca/lib/lone.py orca/lib/moved.py
git -C "$REPO" commit -qm "rename lone"
git -C "$REPO" switch -q main
git -C "$REPO" merge -q --no-ff -m merge rename
check "a pull request run reads the old name of a rename too" "$(UBUNTU_SHARDS=2 outputs "$ORCA_GONE" "")" \
  "$("$REPO/dev/select-tests.sh" --event pull_request)"

# --branch: what the branch, the index, and the work tree change since the
# branch left origin/main.
branch() { "$REPO/dev/select-tests.sh" --branch; }
UBUNTU_SHARDS=10 BASH32_SHARDS=3
check "--branch without origin/main: everything" "$(outputs "$ALL" "$BASH32_ALL")" "$(branch 2> "$SANDBOX/err")"
check "--branch without origin/main says why" yes "$(grep -q "no commit shared with origin/main" "$SANDBOX/err" && echo yes || echo no)"
unset UBUNTU_SHARDS BASH32_SHARDS
git -C "$REPO" switch -q -c work
echo change >> "$REPO/plugins/mstack/tests/test-mstack.sh"
git -C "$REPO" commit -qam "change main again"
git -C "$REPO" update-ref refs/remotes/origin/main HEAD
git -C "$REPO" reset -q --hard main
echo x > "$REPO/ignored.txt"
check "--branch with no change, behind origin/main: dev/check-repo.sh" "$(outputs dev/check-repo.sh "")" "$(branch)"
echo "# more" >> "$REPO/orca/lib/base.py"
check "--branch reads an uncommitted change" "$(outputs "$LIB_A" "")" "$(branch)"
git -C "$REPO" add -A
check "--branch reads a staged change" "$(outputs "$LIB_A" "")" "$(branch)"
git -C "$REPO" commit -qm "change base"
check "--branch reads a committed change" "$(outputs "$LIB_A" "")" "$(branch)"
git -C "$REPO" reset -q --hard main
file orca/automations/bot-a/scripts/new.py "X = 4"
check "--branch reads an untracked file" "$(outputs "$BOT_A" "")" "$(branch)"
rm "$REPO/orca/automations/bot-a/scripts/new.py"
git -C "$REPO" mv orca/lib/base.py orca/lib/ground.py
check "--branch reads the old name of a rename" "$(UBUNTU_SHARDS=2 outputs "$ORCA_GONE" "")" "$(branch)"

if [[ "$FAILURES" -gt 0 ]]; then
  echo "test-select-tests: $FAILURES failure(s)." >&2
  exit 1
fi
echo "test-select-tests: all passed."
