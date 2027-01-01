#!/usr/bin/env bash
set -euo pipefail

# Opens an issue for each TLA+ model whose code has changed since the model was
# last checked against it, for .github/workflows/model-drift.yml. Run it from
# the root of the repository to check, in a full clone. It reads the models from
# the current directory.
#
# A model is a folder .agents/skills/<skill>/ that holds a *.tla. Its sync.txt
# says what to compare:
# - line 1: the full SHA of the commit the model was last checked against
# - every further line: one path the model covers, a file or a folder, from the
#   root of the repository, taken literally
#
# - The covered paths are the same in that commit and in HEAD: does nothing. A
#   change that was reverted since counts as no change.
# - They differ: opens the issue "TLA+ model <skill> is behind its code", unless
#   github-actions[bot] has one open. No limit holds an issue back.
# - The model cannot be checked: prints an error that names the model, goes on
#   with the next one, and exits 1 at the end. Having no model at all is an
#   error too.
#
#   REPO=o/r .github/scripts/model-drift.sh

: "${REPO:?}"
# For git diff and git log, which would take a path such as a[b] as a pattern.
export GIT_LITERAL_PATHSPECS=1

# fail <text>: prints the error for the model in $skill and returns 1, which a
# bare return after it passes on.
fail() {
  echo "::error::TLA+ model $skill: $1" >&2
  return 1
}

# open_issue <title>: prints the number of the bot's open issue with that title.
# The REST list, unlike search, includes an issue opened a moment ago.
open_issue() {
  local found
  found="$(gh api --paginate "repos/$REPO/issues?state=open&creator=github-actions%5Bbot%5D&per_page=100" \
    --jq ".[] | select(.pull_request == null and .title == \"$1\") | .number")" || return 1
  echo "${found%%$'\n'*}"
}

# issue_body: prints the text for the model in $skill. The commits are in a code
# block, so that a #N or an @name in a subject links and notifies nobody.
issue_body() {
  cat <<EOF
The code that the TLA+ model in \`$dir/\` describes has changed since the model was last checked against it. This is maintenance work on the model, and it needs a pull request, even when the model turns out to need no change.

- Last checked against: $sync
- Compared with: $head

These commits changed the code:

\`\`\`
$commits
\`\`\`

To list them again, run this from the root of the repository:

\`\`\`
$log_command
\`\`\`

## What to do

1. Follow the skill \`pstack:maintain-formal-verification-skill\`. Change only the model and its files.
2. Run long checks on GitHub with \`./dev/remote-run.sh tla $skill\`.
3. Set line 1 of \`$dir/sync.txt\` to the full SHA of the commit on main that you checked the model against. Do this also when the model needed no other change. Otherwise this issue opens again next week.
4. When covered code has moved, correct the paths in the other lines of \`sync.txt\`.
5. Put \`Closes #N\` in the description of the pull request, where N is the number of this issue.

When the code is wrong and not the model, do not fix the code. Report what is wrong and how the model shows it.
EOF
}

# check_model: checks the model in $skill. It runs as a condition, where set -e
# is off, so it checks each call itself.
check_model() {
  local dir=".agents/skills/$skill" title="TLA+ model $skill is behind its code"
  local sync="" line path rc=0 commits log_command issue body
  local paths=()

  [[ -f "$dir/sync.txt" ]] || { fail "$dir/sync.txt is missing. Write the full SHA of the commit the model was last checked against on line 1, and each path it covers on a line of its own."; return; }
  {
    IFS= read -r sync || true
    while IFS= read -r line || [[ -n "$line" ]]; do paths+=("$line"); done
  } < "$dir/sync.txt" || { fail "cannot read $dir/sync.txt."; return; }
  [[ "$sync" =~ ^[0-9a-f]{40}$ ]] || { fail "line 1 of $dir/sync.txt is \"$sync\". Set it to the full SHA, 40 hex digits, of the commit the model was last checked against."; return; }
  [[ ${#paths[@]} -gt 0 ]] || { fail "$dir/sync.txt names no covered path. Add each file or folder the model describes on a line of its own."; return; }
  for path in "${paths[@]}"; do
    [[ -n "$path" ]] || { fail "$dir/sync.txt has a blank line. Delete it."; return; }
    git cat-file -e "HEAD:$path" 2> /dev/null || { fail "the covered path \"$path\" in $dir/sync.txt is not in HEAD. Set it to where the code is now, or delete the line."; return; }
  done
  git merge-base --is-ancestor "$sync" HEAD || { fail "line 1 of $dir/sync.txt is $sync, which is not a commit in the history of HEAD. Set it to the commit on main the model was last checked against, and run this in a full clone."; return; }

  git diff --quiet "$sync" HEAD -- "${paths[@]}" || rc=$?
  case "$rc" in
    0) echo "TLA+ model $skill is in sync with its code."; return 0 ;;
    1) ;;
    *) fail "git diff from $sync to HEAD failed. See its message above."; return ;;
  esac

  issue="$(open_issue "$title")" || { fail "cannot read the open issues of $REPO. Run this again."; return; }
  if [[ -n "$issue" ]]; then
    echo "$title. Issue #$issue is already open."
    return 0
  fi
  commits="$(git log --oneline "$sync..HEAD" -- "${paths[@]}")" || { fail "git log from $sync to HEAD failed. See its message above."; return; }
  log_command="git log --oneline $sync..HEAD --$(printf ' %q' "${paths[@]}")"
  body="$(issue_body)"
  echo "$title. Opening an issue."
  gh issue create --repo "$REPO" --title "$title" --body "$body" || { fail "cannot open the issue \"$title\". Run this again."; return; }
}

head="$(git rev-parse HEAD)"
skill="" failed=""
for tla in .agents/skills/*/*.tla; do
  [[ -f "$tla" ]] || continue
  name="${tla#.agents/skills/}"
  name="${name%%/*}"
  # A folder may hold several *.tla, which the pattern lists one after another.
  [[ "$name" != "$skill" ]] || continue
  skill="$name"
  check_model || failed=1
done
if [[ -z "$skill" ]]; then
  echo "::error::No .agents/skills/<skill>/ holds a *.tla. Run this from the root of the repository, or delete .github/workflows/model-drift.yml when it has no model any more." >&2
  exit 1
fi
[[ -z "$failed" ]] || exit 1
