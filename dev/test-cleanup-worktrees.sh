#!/usr/bin/env bash
set -euo pipefail

# Tests dev/cleanup-worktrees.py against real temporary git repositories,
# linked worktrees, and a stubbed gh CLI.
#
#   ./dev/test-cleanup-worktrees.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/lib/system-bash.sh"
TOOL="$SCRIPT_DIR/cleanup-worktrees.py"

SANDBOX="$(mktemp -d)"
trap 'rm -rf "$SANDBOX"' EXIT
export HOME="$SANDBOX/home"
mkdir -p "$HOME" "$SANDBOX/bin"

export GIT_CONFIG_NOSYSTEM=1
export GIT_AUTHOR_NAME="Test User"
export GIT_AUTHOR_EMAIL="test@example.com"
export GIT_COMMITTER_NAME="Test User"
export GIT_COMMITTER_EMAIL="test@example.com"
export PATH="$SANDBOX/bin:$PATH"

cat >"$SANDBOX/bin/gh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
if [[ -n "${FAKE_GH_FAIL:-}" ]]; then
  echo "simulated gh failure" >&2
  exit 1
fi
if [[ -n "${FAKE_GH_HOOK:-}" ]]; then
  bash "$FAKE_GH_HOOK"
fi
if [[ -n "${FAKE_GH_ARGS_LOG:-}" ]]; then
  printf '%s\n' "$*" >>"$FAKE_GH_ARGS_LOG"
fi
cat "${FAKE_GH_JSON:?FAKE_GH_JSON is not set}"
EOF
chmod +x "$SANDBOX/bin/gh"

FAILURES=0

pass() {
  echo "ok   - $1"
}

fail() {
  echo "FAIL - $1" >&2
  FAILURES=$((FAILURES + 1))
}

assert_eq() {
  local desc="$1" got="$2" want="$3"
  if [[ "$got" == "$want" ]]; then
    pass "$desc"
  else
    fail "$desc (got '$got', want '$want')"
  fi
}

assert_exists() {
  local desc="$1" path="$2"
  if [[ -e "$path" ]]; then
    pass "$desc"
  else
    fail "$desc (missing: $path)"
  fi
}

assert_missing() {
  local desc="$1" path="$2"
  if [[ ! -e "$path" ]]; then
    pass "$desc"
  else
    fail "$desc (still exists: $path)"
  fi
}

assert_branch_exists() {
  local desc="$1" repo="$2" branch="$3"
  if git -C "$repo" show-ref --verify --quiet "refs/heads/$branch"; then
    pass "$desc"
  else
    fail "$desc (branch missing: $branch)"
  fi
}

assert_branch_missing() {
  local desc="$1" repo="$2" branch="$3"
  if ! git -C "$repo" show-ref --verify --quiet "refs/heads/$branch"; then
    pass "$desc"
  else
    fail "$desc (branch still exists: $branch)"
  fi
}

assert_branch_config_missing() {
  local desc="$1" repo="$2" branch="$3"
  if ! git -C "$repo" config --local --get "branch.$branch.remote" >/dev/null 2>&1 \
    && ! git -C "$repo" config --local --get "branch.$branch.merge" >/dev/null 2>&1; then
    pass "$desc"
  else
    fail "$desc (branch config still exists for: $branch)"
  fi
}

assert_branch_config_exists() {
  local desc="$1" repo="$2" branch="$3"
  if git -C "$repo" config --local --get "branch.$branch.remote" >/dev/null 2>&1; then
    pass "$desc"
  else
    fail "$desc (branch config missing for: $branch)"
  fi
}

json_query() {
  local json_file="$1" expr="$2"
  python3 - "$json_file" "$expr" <<'PY'
import json
import sys

with open(sys.argv[1], "r", encoding="utf-8") as fh:
    data = json.load(fh)
expr = sys.argv[2]
print(eval(expr, {"__builtins__": {}}, {"data": data}))
PY
}

decision_field() {
  local json_file="$1" kind="$2" target="$3" field="$4"
  python3 - "$json_file" "$kind" "$target" "$field" <<'PY'
import json
import os
import sys

with open(sys.argv[1], "r", encoding="utf-8") as fh:
    data = json.load(fh)
kind, target, field = sys.argv[2], sys.argv[3], sys.argv[4]
target_real = os.path.realpath(target) if kind == "worktree" else target
for item in data["decisions"]:
    item_target = os.path.realpath(item["target"]) if kind == "worktree" else item["target"]
    if item["kind"] == kind and item_target == target_real:
        val = item.get(field)
        print("" if val is None else val)
        sys.exit(0)
print("MISSING")
sys.exit(0)
PY
}

make_commit() {
  local dir="$1" file="$2" content="$3" msg="$4"
  mkdir -p "$(dirname -- "$dir/$file")"
  printf '%s\n' "$content" >"$dir/$file"
  git -C "$dir" add -- "$file"
  git -C "$dir" commit -q -m "$msg"
}

commit_sha() {
  git -C "$1" rev-parse HEAD
}

add_pr() {
  local file="$1" number="$2" state="$3" branch="$4" oid="$5" cross="${6:-false}"
  python3 - "$file" "$number" "$state" "$branch" "$oid" "$cross" <<'PY'
import json
import os
import sys

path, num, state, branch, oid, cross = sys.argv[1:7]
if os.path.exists(path):
    with open(path, "r", encoding="utf-8") as fh:
        items = json.load(fh)
else:
    items = []
items.append(
    {
        "number": int(num),
        "state": state,
        "headRefName": branch,
        "headRefOid": oid,
        "isCrossRepository": cross == "true",
        "url": f"https://github.com/acme/app/pull/{num}",
    }
)
with open(path, "w", encoding="utf-8") as fh:
    json.dump(items, fh, indent=2)
PY
}

# Build a real bare remote, primary clone, and linked worktrees covering every scenario.
ORIGIN="$SANDBOX/origin.git"
REPO="$SANDBOX/main-repo"
WT_DIR="$SANDBOX/wts"
PR_JSON="$SANDBOX/prs.json"
mkdir -p "$WT_DIR"
printf '[]\n' >"$PR_JSON"

git init --bare -q "$ORIGIN"
git -C "$ORIGIN" symbolic-ref HEAD refs/heads/main
git clone -q "$ORIGIN" "$REPO"
git -C "$REPO" checkout -q -b main
make_commit "$REPO" "README.md" "base" "initial commit"
git -C "$REPO" push -q -u origin main
git -C "$REPO" remote set-head origin main
MAIN_SHA="$(commit_sha "$REPO")"

# Fake PR marking main as MERGED must never remove main or primary worktree.
add_pr "$PR_JSON" 1 MERGED main "$MAIN_SHA"

# Custom --base branch.
git -C "$REPO" branch base-release main
add_pr "$PR_JSON" 2 MERGED base-release "$MAIN_SHA"

# Remote HEAD branch detection (also test with a second branch set as origin/HEAD later).
git -C "$REPO" branch trunk-head main
git -C "$REPO" push -q origin trunk-head
add_pr "$PR_JSON" 3 MERGED trunk-head "$MAIN_SHA"

# 1. Merged PR worktree with slash branch name and spaces in path (regular merge).
WT_MERGED="$WT_DIR/wt merged regular"
git -C "$REPO" worktree add -q -b aerosmith/issue-123-1 "$WT_MERGED" main
make_commit "$WT_MERGED" "merged.txt" "ok" "merged regular"
git -C "$WT_MERGED" push -q -u origin aerosmith/issue-123-1
MERGED_SHA="$(commit_sha "$WT_MERGED")"
add_pr "$PR_JSON" 10 MERGED aerosmith/issue-123-1 "$MERGED_SHA"
git -C "$REPO" merge -q --no-ff aerosmith/issue-123-1 -m "merge PR 10"
git -C "$REPO" push -q origin main

# 2. Squash-merged PR worktree where origin/<branch> was deleted.
WT_SQUASH="$WT_DIR/wt-squash"
git -C "$REPO" worktree add -q -b feat/squash "$WT_SQUASH" main
make_commit "$WT_SQUASH" "squash.txt" "sq" "squash commit"
git -C "$WT_SQUASH" push -q -u origin feat/squash
SQUASH_SHA="$(commit_sha "$WT_SQUASH")"
add_pr "$PR_JSON" 11 MERGED feat/squash "$SQUASH_SHA"
git -C "$ORIGIN" update-ref -d refs/heads/feat/squash
git -C "$REPO" fetch -q --prune origin

# 3. Closed PR worktree matching headRefOid.
WT_CLOSED="$WT_DIR/wt-closed"
git -C "$REPO" worktree add -q -b feat/closed "$WT_CLOSED" main
make_commit "$WT_CLOSED" "closed.txt" "cl" "closed commit"
git -C "$WT_CLOSED" push -q -u origin feat/closed
CLOSED_SHA="$(commit_sha "$WT_CLOSED")"
add_pr "$PR_JSON" 12 CLOSED feat/closed "$CLOSED_SHA"

# 4. Standalone local branches for MERGED and CLOSED PRs.
git -C "$REPO" branch solo/merged main
SOLO_MERGED_SHA="$(git -C "$REPO" rev-parse solo/merged)"
add_pr "$PR_JSON" 13 MERGED solo/merged "$SOLO_MERGED_SHA"

git -C "$REPO" branch solo/closed main
SOLO_CLOSED_SHA="$(git -C "$REPO" rev-parse solo/closed)"
add_pr "$PR_JSON" 14 CLOSED solo/closed "$SOLO_CLOSED_SHA"

# 5. Current worktree (invoked from its subdirectory) with MERGED PR.
WT_CURRENT="$WT_DIR/wt-current"
git -C "$REPO" worktree add -q -b feat/current "$WT_CURRENT" main
mkdir -p "$WT_CURRENT/sub/dir"
make_commit "$WT_CURRENT" "current.txt" "cur" "current commit"
CURRENT_SHA="$(commit_sha "$WT_CURRENT")"
add_pr "$PR_JSON" 15 MERGED feat/current "$CURRENT_SHA"

# 6. Dirty staged, unstaged, and untracked worktrees (each separate).
WT_STAGED="$WT_DIR/wt-staged"
git -C "$REPO" worktree add -q -b feat/staged "$WT_STAGED" main
make_commit "$WT_STAGED" "a.txt" "one" "staged base"
STAGED_SHA="$(commit_sha "$WT_STAGED")"
add_pr "$PR_JSON" 16 MERGED feat/staged "$STAGED_SHA"
printf 'staged\n' >"$WT_STAGED/staged.txt"
git -C "$WT_STAGED" add staged.txt

WT_UNSTAGED="$WT_DIR/wt-unstaged"
git -C "$REPO" worktree add -q -b feat/unstaged "$WT_UNSTAGED" main
make_commit "$WT_UNSTAGED" "b.txt" "one" "unstaged base"
UNSTAGED_SHA="$(commit_sha "$WT_UNSTAGED")"
add_pr "$PR_JSON" 17 MERGED feat/unstaged "$UNSTAGED_SHA"
printf 'modified\n' >"$WT_UNSTAGED/b.txt"

WT_UNTRACKED="$WT_DIR/wt-untracked"
git -C "$REPO" worktree add -q -b feat/untracked "$WT_UNTRACKED" main
make_commit "$WT_UNTRACKED" "c.txt" "one" "untracked base"
UNTRACKED_SHA="$(commit_sha "$WT_UNTRACKED")"
add_pr "$PR_JSON" 18 MERGED feat/untracked "$UNTRACKED_SHA"
printf 'untracked\n' >"$WT_UNTRACKED/new.txt"

# 7. Hidden edits: skip-worktree and assume-unchanged.
WT_SKIP="$WT_DIR/wt-skip-worktree"
git -C "$REPO" worktree add -q -b feat/skip "$WT_SKIP" main
make_commit "$WT_SKIP" "skip.txt" "one" "skip base"
SKIP_SHA="$(commit_sha "$WT_SKIP")"
add_pr "$PR_JSON" 19 MERGED feat/skip "$SKIP_SHA"
git -C "$WT_SKIP" update-index --skip-worktree skip.txt

WT_ASSUME="$WT_DIR/wt-assume-unchanged"
git -C "$REPO" worktree add -q -b feat/assume "$WT_ASSUME" main
make_commit "$WT_ASSUME" "assume.txt" "one" "assume base"
ASSUME_SHA="$(commit_sha "$WT_ASSUME")"
add_pr "$PR_JSON" 20 MERGED feat/assume "$ASSUME_SHA"
git -C "$WT_ASSUME" update-index --assume-unchanged assume.txt

# 8. Locked worktree.
WT_LOCKED="$WT_DIR/wt-locked"
git -C "$REPO" worktree add -q -b feat/locked "$WT_LOCKED" main
make_commit "$WT_LOCKED" "locked.txt" "one" "locked base"
LOCKED_SHA="$(commit_sha "$WT_LOCKED")"
add_pr "$PR_JSON" 21 MERGED feat/locked "$LOCKED_SHA"
git -C "$REPO" worktree lock --reason "in use" "$WT_LOCKED"

# 9. In-progress operation (MERGE_HEAD).
WT_MERGEOP="$WT_DIR/wt-mergeop"
git -C "$REPO" worktree add -q -b feat/mergeop "$WT_MERGEOP" main
make_commit "$WT_MERGEOP" "op.txt" "one" "op base"
MERGEOP_SHA="$(commit_sha "$WT_MERGEOP")"
add_pr "$PR_JSON" 22 MERGED feat/mergeop "$MERGEOP_SHA"
WT_MERGEOP_GITDIR="$(git -C "$WT_MERGEOP" rev-parse --git-dir)"
case "$WT_MERGEOP_GITDIR" in
  /*) ;;
  *) WT_MERGEOP_GITDIR="$WT_MERGEOP/$WT_MERGEOP_GITDIR" ;;
esac
printf '%s\n' "$MAIN_SHA" >"$WT_MERGEOP_GITDIR/MERGE_HEAD"

# 10. Detached HEAD worktree.
WT_DETACHED="$WT_DIR/wt-detached"
git -C "$REPO" worktree add -q --detach "$WT_DETACHED" main

# 11. Unpushed commits vs origin/<branch> (even if PR matches local SHA).
WT_UNPUSHED="$WT_DIR/wt-unpushed"
git -C "$REPO" worktree add -q -b feat/unpushed "$WT_UNPUSHED" main
make_commit "$WT_UNPUSHED" "u.txt" "1" "pushed base"
git -C "$WT_UNPUSHED" push -q -u origin feat/unpushed
make_commit "$WT_UNPUSHED" "u.txt" "2" "unpushed commit"
UNPUSHED_SHA="$(commit_sha "$WT_UNPUSHED")"
add_pr "$PR_JSON" 23 MERGED feat/unpushed "$UNPUSHED_SHA"

# 12. Diverged from origin/<branch> (even if PR matches local SHA).
WT_DIVERGED="$WT_DIR/wt-diverged"
git -C "$REPO" worktree add -q -b feat/diverged "$WT_DIVERGED" main
make_commit "$WT_DIVERGED" "d.txt" "remote" "remote commit"
git -C "$WT_DIVERGED" push -q -u origin feat/diverged
git -C "$WT_DIVERGED" reset -q --hard HEAD~1
make_commit "$WT_DIVERGED" "d.txt" "local" "local diverged commit"
DIVERGED_SHA="$(commit_sha "$WT_DIVERGED")"
add_pr "$PR_JSON" 24 MERGED feat/diverged "$DIVERGED_SHA"

# 13. Branch with OPEN PR after an older MERGED PR.
git -C "$REPO" branch feat/reopened main
REOPENED_SHA="$(git -C "$REPO" rev-parse feat/reopened)"
add_pr "$PR_JSON" 25 MERGED feat/reopened "$REOPENED_SHA"
add_pr "$PR_JSON" 26 OPEN feat/reopened "$REOPENED_SHA"

# 14. Branch with NO PR.
git -C "$REPO" branch feat/no-pr main

# 15. Branch with only a cross-repository (fork) MERGED PR.
git -C "$REPO" branch feat/fork-only main
FORK_SHA="$(git -C "$REPO" rev-parse feat/fork-only)"
add_pr "$PR_JSON" 27 MERGED feat/fork-only "$FORK_SHA" true

# 16. Branch with local commit added after merge (PR headRefOid mismatch).
WT_MISMATCH="$WT_DIR/wt-mismatch"
git -C "$REPO" worktree add -q -b feat/mismatch "$WT_MISMATCH" main
make_commit "$WT_MISMATCH" "m.txt" "1" "before merge"
MISMATCH_PR_SHA="$(commit_sha "$WT_MISMATCH")"
add_pr "$PR_JSON" 28 MERGED feat/mismatch "$MISMATCH_PR_SHA"
make_commit "$WT_MISMATCH" "m.txt" "2" "after merge"

# 17. Branch whose configured upstream differs from origin/<branch> and has unpushed commit.
git -C "$REPO" remote add upstream https://github.com/acme/app.git
WT_UPSTREAM="$WT_DIR/wt-upstream"
git -C "$REPO" worktree add -q -b feat/upstream "$WT_UPSTREAM" main
make_commit "$WT_UPSTREAM" "up.txt" "1" "upstream base"
UPSTREAM_BASE_SHA="$(commit_sha "$WT_UPSTREAM")"
git -C "$REPO" update-ref refs/remotes/upstream/feat-track "$UPSTREAM_BASE_SHA"
git -C "$WT_UPSTREAM" branch --set-upstream-to=upstream/feat-track
make_commit "$WT_UPSTREAM" "up.txt" "2" "ahead of upstream"
UPSTREAM_HEAD_SHA="$(commit_sha "$WT_UPSTREAM")"
add_pr "$PR_JSON" 29 MERGED feat/upstream "$UPSTREAM_HEAD_SHA"

# 18. Rename/copy porcelain status check + custom remote failure/success check.
# Rename in a clean-looking worktree must also be preserved.
WT_RENAME="$WT_DIR/wt-rename"
git -C "$REPO" worktree add -q -b feat/rename "$WT_RENAME" main
make_commit "$WT_RENAME" "old.txt" "rename content" "add old"
RENAME_SHA="$(commit_sha "$WT_RENAME")"
add_pr "$PR_JSON" 30 MERGED feat/rename "$RENAME_SHA"
git -C "$WT_RENAME" mv old.txt new.txt

# 19. Branch tracking origin/main (behind moved origin/main) with exact MERGED PR.
WT_TRACK_MAIN="$WT_DIR/wt-track-main"
git -C "$REPO" worktree add -q --track -b feat/track-main "$WT_TRACK_MAIN" origin/main
make_commit "$WT_TRACK_MAIN" "tm.txt" "tm" "track main commit"
TRACK_MAIN_SHA="$(commit_sha "$WT_TRACK_MAIN")"
add_pr "$PR_JSON" 31 MERGED feat/track-main "$TRACK_MAIN_SHA"

# 20. Real in-progress rebase (rebase-merge dir) is kept; stale REBASE_HEAD alone is removable.
WT_REBASE_ACTIVE="$WT_DIR/wt-rebase-active"
git -C "$REPO" worktree add -q -b feat/rebase-active "$WT_REBASE_ACTIVE" main
make_commit "$WT_REBASE_ACTIVE" "ra.txt" "1" "rebase active base"
REBASE_ACTIVE_SHA="$(commit_sha "$WT_REBASE_ACTIVE")"
add_pr "$PR_JSON" 32 MERGED feat/rebase-active "$REBASE_ACTIVE_SHA"
WT_REBASE_ACTIVE_GITDIR="$(git -C "$WT_REBASE_ACTIVE" rev-parse --git-dir)"
case "$WT_REBASE_ACTIVE_GITDIR" in
  /*) ;;
  *) WT_REBASE_ACTIVE_GITDIR="$WT_REBASE_ACTIVE/$WT_REBASE_ACTIVE_GITDIR" ;;
esac
mkdir -p "$WT_REBASE_ACTIVE_GITDIR/rebase-merge"

WT_REBASE_STALE="$WT_DIR/wt-rebase-stale"
git -C "$REPO" worktree add -q -b feat/rebase-stale "$WT_REBASE_STALE" main
make_commit "$WT_REBASE_STALE" "rs.txt" "1" "rebase stale base"
REBASE_STALE_SHA="$(commit_sha "$WT_REBASE_STALE")"
add_pr "$PR_JSON" 33 MERGED feat/rebase-stale "$REBASE_STALE_SHA"
WT_REBASE_STALE_GITDIR="$(git -C "$WT_REBASE_STALE" rev-parse --git-dir)"
case "$WT_REBASE_STALE_GITDIR" in
  /*) ;;
  *) WT_REBASE_STALE_GITDIR="$WT_REBASE_STALE/$WT_REBASE_STALE_GITDIR" ;;
esac
printf '%s\n' "$MAIN_SHA" >"$WT_REBASE_STALE_GITDIR/REBASE_HEAD"

# Test gh failure and invalid JSON fail closed.
OUT_ERR="$SANDBOX/err.txt"
if FAKE_GH_FAIL=1 FAKE_GH_JSON="$PR_JSON" python3 "$TOOL" --repo "$REPO" --apply >"$SANDBOX/out.txt" 2>"$OUT_ERR"; then
  fail "gh failure should exit non-zero"
else
  pass "gh failure exits non-zero"
fi
assert_exists "gh failure deletes no worktree" "$WT_MERGED"

INVALID_JSON="$SANDBOX/invalid.json"
printf '{not json\n' >"$INVALID_JSON"
if FAKE_GH_JSON="$INVALID_JSON" python3 "$TOOL" --repo "$REPO" --apply >"$SANDBOX/out.txt" 2>"$OUT_ERR"; then
  fail "invalid JSON should exit non-zero"
else
  pass "invalid JSON exits non-zero"
fi
assert_exists "invalid JSON deletes no worktree" "$WT_MERGED"

# Switch origin/HEAD temporarily to trunk-head to verify dynamic remote HEAD protection.
git -C "$REPO" remote set-head origin trunk-head

# Run default (implicit dry-run) and explicit --dry-run from subdirectory of WT_CURRENT.
DRY_JSON="$SANDBOX/dry.json"
(cd "$WT_CURRENT/sub/dir" && FAKE_GH_JSON="$PR_JSON" python3 "$TOOL" --repo "$REPO" --base base-release --json >"$DRY_JSON")
assert_eq "dry-run mode" "$(json_query "$DRY_JSON" 'data["mode"]')" "dry-run"
assert_eq "dry-run removes count" "$(json_query "$DRY_JSON" 'data["summary"]["remove"]')" "7"
assert_eq "dry-run removed count" "$(json_query "$DRY_JSON" 'data["summary"]["removed"]')" "0"
assert_eq "dry-run error count" "$(json_query "$DRY_JSON" 'data["summary"]["error"]')" "0"
assert_exists "default dry-run preserves merged worktree" "$WT_MERGED"
assert_branch_exists "default dry-run preserves solo merged branch" "$REPO" solo/merged

EXPLICIT_DRY="$SANDBOX/explicit-dry.txt"
(cd "$WT_CURRENT/sub/dir" && FAKE_GH_JSON="$PR_JSON" python3 "$TOOL" --repo "$REPO" --base base-release --dry-run >"$EXPLICIT_DRY")
if grep -q '^mode: dry-run$' "$EXPLICIT_DRY" && grep -q '^remove ' "$EXPLICIT_DRY"; then
  pass "explicit --dry-run reports mode and remove candidates"
else
  fail "explicit --dry-run output unexpected"
fi
assert_exists "explicit --dry-run preserves squash worktree" "$WT_SQUASH"

# Verify every keep reason in dry-run JSON.
assert_eq "primary worktree kept" "$(decision_field "$DRY_JSON" worktree "$REPO" reason)" "primary-worktree"
assert_eq "current worktree kept" "$(decision_field "$DRY_JSON" worktree "$WT_CURRENT" reason)" "current-worktree"
assert_eq "staged worktree kept" "$(decision_field "$DRY_JSON" worktree "$WT_STAGED" reason)" "uncommitted-changes"
assert_eq "unstaged worktree kept" "$(decision_field "$DRY_JSON" worktree "$WT_UNSTAGED" reason)" "uncommitted-changes"
assert_eq "untracked worktree kept" "$(decision_field "$DRY_JSON" worktree "$WT_UNTRACKED" reason)" "untracked-files"
assert_eq "skip-worktree kept" "$(decision_field "$DRY_JSON" worktree "$WT_SKIP" reason)" "hidden-changes"
assert_eq "assume-unchanged kept" "$(decision_field "$DRY_JSON" worktree "$WT_ASSUME" reason)" "hidden-changes"
assert_eq "locked worktree kept" "$(decision_field "$DRY_JSON" worktree "$WT_LOCKED" reason)" "locked-worktree"
assert_eq "merge-op worktree kept" "$(decision_field "$DRY_JSON" worktree "$WT_MERGEOP" reason)" "operation-in-progress:MERGE_HEAD"
assert_eq "detached worktree kept" "$(decision_field "$DRY_JSON" worktree "$WT_DETACHED" reason)" "detached-head"
assert_eq "unpushed worktree kept" "$(decision_field "$DRY_JSON" worktree "$WT_UNPUSHED" reason)" "unpushed-commits"
assert_eq "diverged worktree kept" "$(decision_field "$DRY_JSON" worktree "$WT_DIVERGED" reason)" "diverged-from-remote"
assert_eq "rename worktree kept" "$(decision_field "$DRY_JSON" worktree "$WT_RENAME" reason)" "uncommitted-changes"
assert_eq "mismatch worktree kept" "$(decision_field "$DRY_JSON" worktree "$WT_MISMATCH" reason)" "pr-head-mismatch"
assert_eq "upstream unpushed worktree kept" "$(decision_field "$DRY_JSON" worktree "$WT_UPSTREAM" reason)" "unpushed-commits"
assert_eq "base-release kept" "$(decision_field "$DRY_JSON" branch base-release reason)" "protected-branch"
assert_eq "trunk-head kept" "$(decision_field "$DRY_JSON" branch trunk-head reason)" "protected-branch"
assert_eq "reopened PR branch kept" "$(decision_field "$DRY_JSON" branch feat/reopened reason)" "open-pr"
assert_eq "no-pr branch kept" "$(decision_field "$DRY_JSON" branch feat/no-pr reason)" "no-pr"
assert_eq "fork-only PR branch kept" "$(decision_field "$DRY_JSON" branch feat/fork-only reason)" "no-pr"
assert_eq "merged worktree marked remove" "$(decision_field "$DRY_JSON" worktree "$WT_MERGED" action)" "remove"
assert_eq "squash worktree marked remove" "$(decision_field "$DRY_JSON" worktree "$WT_SQUASH" action)" "remove"
assert_eq "closed worktree marked remove" "$(decision_field "$DRY_JSON" worktree "$WT_CLOSED" action)" "remove"
assert_eq "solo merged marked remove" "$(decision_field "$DRY_JSON" branch solo/merged action)" "remove"
assert_eq "solo closed marked remove" "$(decision_field "$DRY_JSON" branch solo/closed action)" "remove"
assert_eq "track-main merged worktree marked remove" "$(decision_field "$DRY_JSON" worktree "$WT_TRACK_MAIN" action)" "remove"
assert_eq "rebase-active worktree kept" "$(decision_field "$DRY_JSON" worktree "$WT_REBASE_ACTIVE" reason)" "operation-in-progress:rebase-merge"
assert_eq "rebase-stale worktree marked remove" "$(decision_field "$DRY_JSON" worktree "$WT_REBASE_STALE" action)" "remove"

# Apply cleanup from subdirectory of WT_CURRENT with --repo pointing at primary REPO.
APPLY_JSON="$SANDBOX/apply.json"
(cd "$WT_CURRENT/sub/dir" && FAKE_GH_JSON="$PR_JSON" python3 "$TOOL" --repo "$REPO" --base base-release --apply --json >"$APPLY_JSON")
assert_eq "apply mode" "$(json_query "$APPLY_JSON" 'data["mode"]')" "apply"
assert_eq "apply removed count" "$(json_query "$APPLY_JSON" 'data["summary"]["removed"]')" "7"
assert_eq "apply error count" "$(json_query "$APPLY_JSON" 'data["summary"]["error"]')" "0"

# Verify removed targets are gone.
assert_missing "merged worktree removed" "$WT_MERGED"
assert_branch_missing "merged slash branch removed" "$REPO" aerosmith/issue-123-1
assert_branch_config_missing "merged slash branch config removed" "$REPO" aerosmith/issue-123-1
assert_missing "squash worktree removed" "$WT_SQUASH"
assert_branch_missing "squash branch removed" "$REPO" feat/squash
assert_branch_config_missing "squash branch config removed" "$REPO" feat/squash
assert_missing "closed worktree removed" "$WT_CLOSED"
assert_branch_missing "closed branch removed" "$REPO" feat/closed
assert_branch_config_missing "closed branch config removed" "$REPO" feat/closed
assert_branch_missing "solo merged branch removed" "$REPO" solo/merged
assert_branch_missing "solo closed branch removed" "$REPO" solo/closed
assert_missing "track-main worktree removed" "$WT_TRACK_MAIN"
assert_branch_missing "track-main branch removed" "$REPO" feat/track-main
assert_missing "rebase-stale worktree removed" "$WT_REBASE_STALE"
assert_branch_missing "rebase-stale branch removed" "$REPO" feat/rebase-stale
assert_exists "rebase-active worktree preserved" "$WT_REBASE_ACTIVE"
assert_branch_exists "rebase-active branch preserved" "$REPO" feat/rebase-active

# Verify preserved targets remain intact.
assert_exists "primary worktree preserved" "$REPO"
assert_branch_exists "main branch preserved" "$REPO" main
assert_branch_exists "base-release branch preserved" "$REPO" base-release
assert_branch_exists "trunk-head branch preserved" "$REPO" trunk-head
assert_exists "current worktree preserved" "$WT_CURRENT"
assert_branch_exists "current branch preserved" "$REPO" feat/current
assert_exists "staged worktree preserved" "$WT_STAGED"
assert_branch_exists "staged branch preserved" "$REPO" feat/staged
assert_exists "unstaged worktree preserved" "$WT_UNSTAGED"
assert_branch_exists "unstaged branch preserved" "$REPO" feat/unstaged
assert_exists "untracked worktree preserved" "$WT_UNTRACKED"
assert_branch_exists "untracked branch preserved" "$REPO" feat/untracked
assert_exists "skip-worktree preserved" "$WT_SKIP"
assert_branch_exists "skip-worktree branch preserved" "$REPO" feat/skip
assert_exists "assume-unchanged preserved" "$WT_ASSUME"
assert_branch_exists "assume-unchanged branch preserved" "$REPO" feat/assume
assert_exists "locked worktree preserved" "$WT_LOCKED"
assert_branch_exists "locked branch preserved" "$REPO" feat/locked
assert_exists "mergeop worktree preserved" "$WT_MERGEOP"
assert_branch_exists "mergeop branch preserved" "$REPO" feat/mergeop
assert_exists "detached worktree preserved" "$WT_DETACHED"
assert_exists "unpushed worktree preserved" "$WT_UNPUSHED"
assert_branch_exists "unpushed branch preserved" "$REPO" feat/unpushed
assert_exists "diverged worktree preserved" "$WT_DIVERGED"
assert_branch_exists "diverged branch preserved" "$REPO" feat/diverged
assert_exists "rename worktree preserved" "$WT_RENAME"
assert_branch_exists "rename branch preserved" "$REPO" feat/rename
assert_exists "mismatch worktree preserved" "$WT_MISMATCH"
assert_branch_exists "mismatch branch preserved" "$REPO" feat/mismatch
assert_exists "upstream worktree preserved" "$WT_UPSTREAM"
assert_branch_exists "upstream branch preserved" "$REPO" feat/upstream
assert_branch_exists "reopened branch preserved" "$REPO" feat/reopened
assert_branch_exists "no-pr branch preserved" "$REPO" feat/no-pr
assert_branch_exists "fork-only branch preserved" "$REPO" feat/fork-only

# Idempotency: second --apply removes nothing and exits 0.
APPLY2_JSON="$SANDBOX/apply2.json"
(cd "$WT_CURRENT/sub/dir" && FAKE_GH_JSON="$PR_JSON" python3 "$TOOL" --repo "$REPO" --base base-release --apply --json >"$APPLY2_JSON")
assert_eq "second apply removed count" "$(json_query "$APPLY2_JSON" 'data["summary"]["removed"]')" "0"
assert_eq "second apply remove count" "$(json_query "$APPLY2_JSON" 'data["summary"]["remove"]')" "0"
assert_eq "second apply error count" "$(json_query "$APPLY2_JSON" 'data["summary"]["error"]')" "0"

# Custom --remote passes --repo owner/name to gh.
GH_ARGS_LOG="$SANDBOX/gh-args.log"
EMPTY_JSON="$SANDBOX/empty.json"
printf '[]\n' >"$EMPTY_JSON"
FAKE_GH_ARGS_LOG="$GH_ARGS_LOG" FAKE_GH_JSON="$EMPTY_JSON" python3 "$TOOL" --repo "$REPO" --remote upstream --dry-run >"$SANDBOX/upstream-out.txt"
if grep -q -- '--repo acme/app' "$GH_ARGS_LOG"; then
  pass "custom --remote passes GitHub slug to gh"
else
  fail "custom --remote did not pass '--repo acme/app' to gh"
fi

# Race condition tests: commits added after probing (during gh pr list) must never be deleted.
RACE_PR_JSON="$SANDBOX/race-prs.json"
printf '[]\n' >"$RACE_PR_JSON"

WT_RACE="$WT_DIR/wt-race"
git -C "$REPO" worktree add -q -b feat/race-wt "$WT_RACE" main
make_commit "$WT_RACE" "race.txt" "before" "race wt base"
RACE_WT_OLD_SHA="$(commit_sha "$WT_RACE")"
add_pr "$RACE_PR_JSON" 40 MERGED feat/race-wt "$RACE_WT_OLD_SHA"

git -C "$REPO" branch solo/race-branch main
SOLO_RACE_OLD_SHA="$(git -C "$REPO" rev-parse solo/race-branch)"
add_pr "$RACE_PR_JSON" 41 MERGED solo/race-branch "$SOLO_RACE_OLD_SHA"

RACE_WT_SHA_FILE="$SANDBOX/race-wt-new-sha.txt"
SOLO_RACE_SHA_FILE="$SANDBOX/solo-race-new-sha.txt"
RACE_HOOK="$SANDBOX/race-hook.sh"
cat >"$RACE_HOOK" <<EOF
#!/usr/bin/env bash
set -euo pipefail
printf 'after\n' >"$WT_RACE/race.txt"
git -C "$WT_RACE" add -- race.txt
git -C "$WT_RACE" commit -q -m "commit during gh pr list"
git -C "$WT_RACE" rev-parse HEAD >"$RACE_WT_SHA_FILE"

SOLO_TREE="\$(git -C "$REPO" rev-parse "$SOLO_RACE_OLD_SHA^{tree}")"
SOLO_NEW_SHA="\$(printf 'advance solo branch during gh pr list\n' | git -C "$REPO" commit-tree "\$SOLO_TREE" -p "$SOLO_RACE_OLD_SHA")"
git -C "$REPO" update-ref refs/heads/solo/race-branch "\$SOLO_NEW_SHA" "$SOLO_RACE_OLD_SHA"
printf '%s\n' "\$SOLO_NEW_SHA" >"$SOLO_RACE_SHA_FILE"
EOF

RACE_JSON="$SANDBOX/race.json"
RACE_ERR="$SANDBOX/race.err"
if FAKE_GH_HOOK="$RACE_HOOK" FAKE_GH_JSON="$RACE_PR_JSON" python3 "$TOOL" --repo "$REPO" --base base-release --apply --json >"$RACE_JSON" 2>"$RACE_ERR"; then
  fail "race apply should exit non-zero"
else
  pass "race apply exits non-zero"
fi

RACE_WT_NEW_SHA="$(cat "$RACE_WT_SHA_FILE")"
SOLO_RACE_NEW_SHA="$(cat "$SOLO_RACE_SHA_FILE")"

assert_eq "race worktree reported error" "$(decision_field "$RACE_JSON" worktree "$WT_RACE" action)" "error"
RACE_WT_REASON="$(decision_field "$RACE_JSON" worktree "$WT_RACE" reason)"
case "$RACE_WT_REASON" in
  worktree-head-changed:*) pass "race worktree reason reports head change" ;;
  *) fail "race worktree reason unexpected (got '$RACE_WT_REASON')" ;;
esac
assert_exists "race worktree preserved" "$WT_RACE"
assert_branch_exists "race worktree branch preserved" "$REPO" feat/race-wt
if git -C "$REPO" show-ref --verify --quiet refs/heads/feat/race-wt; then
  assert_eq "race worktree branch points to new commit" "$(git -C "$REPO" rev-parse refs/heads/feat/race-wt)" "$RACE_WT_NEW_SHA"
else
  fail "race worktree branch points to new commit (branch missing)"
fi

assert_eq "race solo branch reported error" "$(decision_field "$RACE_JSON" branch solo/race-branch action)" "error"
RACE_SOLO_REASON="$(decision_field "$RACE_JSON" branch solo/race-branch reason)"
case "$RACE_SOLO_REASON" in
  branch-delete-failed:*) pass "race solo branch reason reports delete failure" ;;
  *) fail "race solo branch reason unexpected (got '$RACE_SOLO_REASON')" ;;
esac
assert_branch_exists "race solo branch preserved" "$REPO" solo/race-branch
if git -C "$REPO" show-ref --verify --quiet refs/heads/solo/race-branch; then
  assert_eq "race solo branch points to new commit" "$(git -C "$REPO" rev-parse refs/heads/solo/race-branch)" "$SOLO_RACE_NEW_SHA"
else
  fail "race solo branch points to new commit (branch missing)"
fi

# Commit landing between worktree HEAD check and branch delete must preserve the branch and new commit.
WT_MID_RACE="$WT_DIR/wt-mid-race"
git -C "$REPO" worktree add -q -b feat/mid-race "$WT_MID_RACE" main
make_commit "$WT_MID_RACE" "mid.txt" "before" "mid race base"
MID_OLD_SHA="$(commit_sha "$WT_MID_RACE")"
MID_RACE_OUT="$SANDBOX/mid-race.txt"
if python3 - "$TOOL" "$REPO" "$WT_MID_RACE" "$MID_OLD_SHA" >"$MID_RACE_OUT" <<'PY'
import importlib.util
import subprocess
import sys

tool_path, repo_root, wt_path, old_sha = sys.argv[1:5]
spec = importlib.util.spec_from_file_location("cleanup_worktrees", tool_path)
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)

orig_run_cmd = mod._run_cmd
injected = {"done": False}

def wrapped_run_cmd(args, cwd=None):
    proc = orig_run_cmd(args, cwd=cwd)
    if (
        not injected["done"]
        and len(args) >= 5
        and args[3] == "worktree"
        and args[4] == "remove"
        and proc.returncode == 0
    ):
        injected["done"] = True
        tree = orig_run_cmd(["git", "-C", repo_root, "rev-parse", f"{old_sha}^{{tree}}"]).stdout.strip()
        commit = subprocess.run(
            ["git", "-C", repo_root, "commit-tree", tree, "-p", old_sha],
            input="commit after worktree remove\n",
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        subprocess.run(
            ["git", "-C", repo_root, "update-ref", "refs/heads/feat/mid-race", commit, old_sha],
            check=True,
        )
        print(f"NEW_SHA={commit}")
    return proc

mod._run_cmd = wrapped_run_cmd
decision = mod.Decision("worktree", wt_path, "feat/mid-race", "remove", "merged-pr", expected_sha=old_sha)
result = mod._apply_decisions(repo_root, [decision])[0]
print(f"ACTION={result.action}")
print(f"REASON={result.reason}")
PY
then
  pass "mid-race check executed"
else
  fail "mid-race check exited non-zero"
fi
MID_ACTION="$(sed -n 's/^ACTION=//p' "$MID_RACE_OUT")"
MID_REASON="$(sed -n 's/^REASON=//p' "$MID_RACE_OUT")"
MID_NEW_SHA="$(sed -n 's/^NEW_SHA=//p' "$MID_RACE_OUT")"
if [[ -n "$MID_ACTION" ]]; then
  assert_eq "mid-race worktree reported error" "$MID_ACTION" "error"
  case "$MID_REASON" in
    branch-delete-failed:*) pass "mid-race worktree reason reports delete failure" ;;
    *) fail "mid-race worktree reason unexpected (got '$MID_REASON')" ;;
  esac
else
  fail "mid-race check failed to execute (likely missing Decision.expected_sha)"
fi
assert_branch_exists "mid-race branch preserved" "$REPO" feat/mid-race
if [[ -n "$MID_NEW_SHA" ]] && git -C "$REPO" show-ref --verify --quiet refs/heads/feat/mid-race; then
  assert_eq "mid-race branch points to new commit" "$(git -C "$REPO" rev-parse refs/heads/feat/mid-race)" "$MID_NEW_SHA"
else
  fail "mid-race branch points to new commit (branch missing or commit not injected)"
fi

# Sibling branch config (solo/cfg vs solo/cfg.sub): deleting solo/cfg removes only its own section.
CFG_PR_JSON="$SANDBOX/cfg-prs.json"
printf '[]\n' >"$CFG_PR_JSON"
git -C "$REPO" branch solo/cfg main
CFG_SHA="$(git -C "$REPO" rev-parse solo/cfg)"
git -C "$REPO" config --local branch.solo/cfg.remote origin
git -C "$REPO" config --local branch.solo/cfg.merge refs/heads/solo/cfg
git -C "$REPO" config --local branch.solo/cfg.sub.remote origin
git -C "$REPO" config --local branch.solo/cfg.sub.merge refs/heads/solo/cfg.sub
add_pr "$CFG_PR_JSON" 42 MERGED solo/cfg "$CFG_SHA"
CFG_JSON="$SANDBOX/cfg.json"
FAKE_GH_JSON="$CFG_PR_JSON" python3 "$TOOL" --repo "$REPO" --base base-release --apply --json >"$CFG_JSON"
assert_eq "solo cfg branch removed" "$(decision_field "$CFG_JSON" branch solo/cfg action)" "removed"
assert_branch_missing "solo cfg ref removed" "$REPO" solo/cfg
assert_branch_config_missing "solo cfg config removed" "$REPO" solo/cfg
assert_branch_config_exists "solo cfg.sub config preserved" "$REPO" solo/cfg.sub

# Checked-out race (standalone branch opened without new commit during gh pr list).
CO_REPO="$SANDBOX/co-repo"
CO_WT="$SANDBOX/co-wt"
CO_PR_JSON="$SANDBOX/co-prs.json"
printf '[]\n' >"$CO_PR_JSON"
git clone -q "$ORIGIN" "$CO_REPO"
git -C "$CO_REPO" checkout -q main
git -C "$CO_REPO" branch solo/co-linked main
git -C "$CO_REPO" branch solo/co-primary main
CO_LINKED_SHA="$(git -C "$CO_REPO" rev-parse solo/co-linked)"
CO_PRIMARY_SHA="$(git -C "$CO_REPO" rev-parse solo/co-primary)"
git -C "$CO_REPO" config --local branch.solo/co-linked.remote origin
git -C "$CO_REPO" config --local branch.solo/co-linked.merge refs/heads/solo/co-linked
git -C "$CO_REPO" config --local branch.solo/co-primary.remote origin
git -C "$CO_REPO" config --local branch.solo/co-primary.merge refs/heads/solo/co-primary
add_pr "$CO_PR_JSON" 50 MERGED solo/co-linked "$CO_LINKED_SHA"
add_pr "$CO_PR_JSON" 51 MERGED solo/co-primary "$CO_PRIMARY_SHA"

CO_HOOK="$SANDBOX/co-hook.sh"
cat >"$CO_HOOK" <<EOF
#!/usr/bin/env bash
set -euo pipefail
git -C "$CO_REPO" worktree add -q "$CO_WT" solo/co-linked
git -C "$CO_REPO" checkout -q solo/co-primary
EOF

CO_JSON="$SANDBOX/co.json"
CO_ERR="$SANDBOX/co.err"
if FAKE_GH_HOOK="$CO_HOOK" FAKE_GH_JSON="$CO_PR_JSON" python3 "$TOOL" --repo "$CO_REPO" --apply --json >"$CO_JSON" 2>"$CO_ERR"; then
  fail "checked-out race apply should exit non-zero"
else
  pass "checked-out race apply exits non-zero"
fi

assert_eq "co-linked reported error" "$(decision_field "$CO_JSON" branch solo/co-linked action)" "error"
assert_branch_exists "co-linked branch preserved" "$CO_REPO" solo/co-linked
assert_eq "co-linked ref unchanged" "$(git -C "$CO_REPO" rev-parse refs/heads/solo/co-linked)" "$CO_LINKED_SHA"
assert_eq "co-linked worktree HEAD still attached" "$(git -C "$CO_WT" symbolic-ref HEAD)" "refs/heads/solo/co-linked"
assert_branch_config_exists "co-linked config preserved" "$CO_REPO" solo/co-linked

assert_eq "co-primary reported error" "$(decision_field "$CO_JSON" branch solo/co-primary action)" "error"
assert_branch_exists "co-primary branch preserved" "$CO_REPO" solo/co-primary
assert_eq "co-primary ref unchanged" "$(git -C "$CO_REPO" rev-parse refs/heads/solo/co-primary)" "$CO_PRIMARY_SHA"
assert_eq "co-primary worktree HEAD still attached" "$(git -C "$CO_REPO" symbolic-ref HEAD)" "refs/heads/solo/co-primary"
assert_branch_config_exists "co-primary config preserved" "$CO_REPO" solo/co-primary

# Worktree branch opened in another worktree between worktree remove and branch delete must stay intact.
WT_MID_CO="$WT_DIR/wt-mid-co"
WT_MID_CO_NEW="$WT_DIR/wt-mid-co-new"
git -C "$REPO" worktree add -q -b feat/mid-co "$WT_MID_CO" main
make_commit "$WT_MID_CO" "mid-co.txt" "before" "mid co base"
MID_CO_SHA="$(commit_sha "$WT_MID_CO")"
MID_CO_OUT="$SANDBOX/mid-co.txt"
python3 - "$TOOL" "$REPO" "$WT_MID_CO" "$WT_MID_CO_NEW" "$MID_CO_SHA" >"$MID_CO_OUT" <<'PY'
import importlib.util
import subprocess
import sys

tool_path, repo_root, wt_path, new_wt_path, old_sha = sys.argv[1:6]
spec = importlib.util.spec_from_file_location("cleanup_worktrees", tool_path)
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)

orig_run_cmd = mod._run_cmd
injected = {"done": False}

def wrapped_run_cmd(args, cwd=None):
    proc = orig_run_cmd(args, cwd=cwd)
    if (
        not injected["done"]
        and len(args) >= 5
        and args[3] == "worktree"
        and args[4] == "remove"
        and proc.returncode == 0
    ):
        injected["done"] = True
        subprocess.run(["git", "-C", repo_root, "worktree", "add", "-q", new_wt_path, "feat/mid-co"], check=True)
    return proc

mod._run_cmd = wrapped_run_cmd
decision = mod.Decision("worktree", wt_path, "feat/mid-co", "remove", "merged-pr", expected_sha=old_sha)
result = mod._apply_decisions(repo_root, [decision])[0]
print(f"ACTION={result.action}")
print(f"REASON={result.reason}")
PY
MID_CO_ACTION="$(sed -n 's/^ACTION=//p' "$MID_CO_OUT")"
MID_CO_REASON="$(sed -n 's/^REASON=//p' "$MID_CO_OUT")"
assert_eq "mid-checkout worktree reported error" "$MID_CO_ACTION" "error"
case "$MID_CO_REASON" in
  branch-delete-failed:*) pass "mid-checkout reason reports delete failure" ;;
  *) fail "mid-checkout reason unexpected (got '$MID_CO_REASON')" ;;
esac
assert_branch_exists "mid-checkout branch preserved" "$REPO" feat/mid-co
assert_eq "mid-checkout ref unchanged" "$(git -C "$REPO" rev-parse refs/heads/feat/mid-co)" "$MID_CO_SHA"
assert_eq "mid-checkout new worktree HEAD attached" "$(git -C "$WT_MID_CO_NEW" symbolic-ref HEAD)" "refs/heads/feat/mid-co"

# Branch under active rebase or bisect (detached HEAD) must not be deleted.
WT_RB_GUARD="$WT_DIR/wt-rb-guard"
git -C "$REPO" worktree add -q -b feat/rb-guard "$WT_RB_GUARD" main
RB_GUARD_SHA="$(commit_sha "$WT_RB_GUARD")"
git -C "$WT_RB_GUARD" checkout -q --detach
RB_GUARD_GITDIR="$(git -C "$WT_RB_GUARD" rev-parse --git-dir)"
case "$RB_GUARD_GITDIR" in
  /*) ;;
  *) RB_GUARD_GITDIR="$WT_RB_GUARD/$RB_GUARD_GITDIR" ;;
esac
mkdir -p "$RB_GUARD_GITDIR/rebase-merge"
printf 'refs/heads/feat/rb-guard\n' >"$RB_GUARD_GITDIR/rebase-merge/head-name"
RB_GUARD_ERR="$(python3 - "$TOOL" "$REPO" "$RB_GUARD_SHA" <<'PY'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("cleanup_worktrees", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)
print(mod._delete_branch(sys.argv[2], "feat/rb-guard", sys.argv[3]) or "")
PY
)"
case "$RB_GUARD_ERR" in
  branch-delete-failed:*) pass "rebase-merge branch delete refused" ;;
  *) fail "rebase-merge branch delete unexpected (got '$RB_GUARD_ERR')" ;;
esac
assert_branch_exists "rebase-merge branch preserved" "$REPO" feat/rb-guard

WT_BI_GUARD="$WT_DIR/wt-bi-guard"
git -C "$REPO" worktree add -q -b feat/bi-guard "$WT_BI_GUARD" main
BI_GUARD_SHA="$(commit_sha "$WT_BI_GUARD")"
git -C "$WT_BI_GUARD" checkout -q --detach
BI_GUARD_GITDIR="$(git -C "$WT_BI_GUARD" rev-parse --git-dir)"
case "$BI_GUARD_GITDIR" in
  /*) ;;
  *) BI_GUARD_GITDIR="$WT_BI_GUARD/$BI_GUARD_GITDIR" ;;
esac
printf 'feat/bi-guard\n' >"$BI_GUARD_GITDIR/BISECT_START"
BI_GUARD_ERR="$(python3 - "$TOOL" "$REPO" "$BI_GUARD_SHA" <<'PY'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("cleanup_worktrees", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)
print(mod._delete_branch(sys.argv[2], "feat/bi-guard", sys.argv[3]) or "")
PY
)"
case "$BI_GUARD_ERR" in
  branch-delete-failed:*) pass "bisect branch delete refused" ;;
  *) fail "bisect branch delete unexpected (got '$BI_GUARD_ERR')" ;;
esac
assert_branch_exists "bisect branch preserved" "$REPO" feat/bi-guard

# Ignored files and nested worktrees must be preserved on both dry-run and --apply.
if python3 - "$SCRIPT_DIR/lib/cleanup_worktree.py" <<'PY'
import os
import sys
sys.path.insert(0, os.path.dirname(sys.argv[1]))
from cleanup_worktree import find_nested_worktree_indices, is_nested_under, parse_status_z

assert parse_status_z("") == (False, False, False)
assert parse_status_z("!! .env\0") == (False, False, True)
assert parse_status_z("!! __pycache__/\0") == (False, False, True)
assert parse_status_z("?? new.txt\0!! .env\0") == (False, True, True)
assert parse_status_z("R  new\0old\0!! .env\0") == (True, False, True)
assert parse_status_z("C  copy\0src\0") == (True, False, False)
assert parse_status_z("X\0") == (True, False, False)
assert is_nested_under("/tmp/wt", "/tmp/wt/sub/child") is True
assert is_nested_under("/tmp/wt", "/tmp/wt") is False
assert is_nested_under("/tmp/wt", "/tmp/wt-other") is False
assert find_nested_worktree_indices(["/tmp/wt", "/tmp/wt-other", "/tmp/wt/child"]) == {0}
PY
then
  pass "cleanup_worktree helpers handle ignored and nested entries"
else
  fail "cleanup_worktree helper assertions failed"
fi

IGN_ORIGIN="$SANDBOX/ign-origin.git"
IGN_REPO="$SANDBOX/ign-repo"
IGN_WT_DIR="$SANDBOX/ign-wts"
IGN_PR_JSON="$SANDBOX/ign-prs.json"
mkdir -p "$IGN_WT_DIR"
printf '[]\n' >"$IGN_PR_JSON"

git init --bare -q "$IGN_ORIGIN"
git -C "$IGN_ORIGIN" symbolic-ref HEAD refs/heads/main
git clone -q "$IGN_ORIGIN" "$IGN_REPO"
git -C "$IGN_REPO" checkout -q -b main
make_commit "$IGN_REPO" ".gitignore" $'.env\n__pycache__/\n.claude/\nother-repo/\n' "add gitignore"
git -C "$IGN_REPO" push -q -u origin main
git -C "$IGN_REPO" remote set-head origin main

# (1) Merged worktree with ignored .env file.
WT_IGN_ENV="$IGN_WT_DIR/wt-env"
git -C "$IGN_REPO" worktree add -q -b feat/ign-env "$WT_IGN_ENV" main
printf 'SECRET=value\n' >"$WT_IGN_ENV/.env"
add_pr "$IGN_PR_JSON" 60 MERGED feat/ign-env "$(commit_sha "$WT_IGN_ENV")"

# (2) Merged worktree with temporary cache (__pycache__) only.
WT_IGN_CACHE="$IGN_WT_DIR/wt-cache"
git -C "$IGN_REPO" worktree add -q -b feat/ign-cache "$WT_IGN_CACHE" main
mkdir -p "$WT_IGN_CACHE/__pycache__"
printf 'bytecode\n' >"$WT_IGN_CACHE/__pycache__/mod.pyc"
add_pr "$IGN_PR_JSON" 61 MERGED feat/ign-cache "$(commit_sha "$WT_IGN_CACHE")"

# (3) Merged worktree containing a nested registered worktree under ignored .claude/worktrees/ with uncommitted changes.
WT_IGN_PARENT="$IGN_WT_DIR/wt-parent"
git -C "$IGN_REPO" worktree add -q -b feat/ign-parent "$WT_IGN_PARENT" main
WT_IGN_CHILD="$WT_IGN_PARENT/.claude/worktrees/child"
mkdir -p "$(dirname -- "$WT_IGN_CHILD")"
git -C "$IGN_REPO" worktree add -q -b feat/ign-child "$WT_IGN_CHILD" main
printf 'uncommitted wip\n' >"$WT_IGN_CHILD/wip.txt"
add_pr "$IGN_PR_JSON" 62 MERGED feat/ign-parent "$(commit_sha "$WT_IGN_PARENT")"
add_pr "$IGN_PR_JSON" 63 MERGED feat/ign-child "$(commit_sha "$WT_IGN_CHILD")"

# (4) Merged worktree containing an ignored standalone clone.
WT_IGN_CLONE="$IGN_WT_DIR/wt-clone"
git -C "$IGN_REPO" worktree add -q -b feat/ign-clone "$WT_IGN_CLONE" main
git clone -q "$IGN_ORIGIN" "$WT_IGN_CLONE/other-repo"
add_pr "$IGN_PR_JSON" 64 MERGED feat/ign-clone "$(commit_sha "$WT_IGN_CLONE")"

# (5) Control: clean merged worktree with a sibling sharing its path prefix.
WT_IGN_CLEAN="$IGN_WT_DIR/wt-clean"
git -C "$IGN_REPO" worktree add -q -b feat/ign-clean "$WT_IGN_CLEAN" main
add_pr "$IGN_PR_JSON" 65 MERGED feat/ign-clean "$(commit_sha "$WT_IGN_CLEAN")"
WT_IGN_CLEAN_SIBLING="$IGN_WT_DIR/wt-clean-sibling"
git -C "$IGN_REPO" worktree add -q -b feat/ign-clean-sibling "$WT_IGN_CLEAN_SIBLING" main

IGN_DRY_JSON="$SANDBOX/ign-dry.json"
FAKE_GH_JSON="$IGN_PR_JSON" python3 "$TOOL" --repo "$IGN_REPO" --dry-run --json >"$IGN_DRY_JSON"
assert_eq "ign dry-run mode" "$(json_query "$IGN_DRY_JSON" 'data["mode"]')" "dry-run"
assert_eq "ign dry-run env action" "$(decision_field "$IGN_DRY_JSON" worktree "$WT_IGN_ENV" action)" "keep"
assert_eq "ign dry-run env reason" "$(decision_field "$IGN_DRY_JSON" worktree "$WT_IGN_ENV" reason)" "ignored-files"
assert_eq "ign dry-run cache action" "$(decision_field "$IGN_DRY_JSON" worktree "$WT_IGN_CACHE" action)" "keep"
assert_eq "ign dry-run cache reason" "$(decision_field "$IGN_DRY_JSON" worktree "$WT_IGN_CACHE" reason)" "ignored-files"
assert_eq "ign dry-run parent action" "$(decision_field "$IGN_DRY_JSON" worktree "$WT_IGN_PARENT" action)" "keep"
assert_eq "ign dry-run parent reason" "$(decision_field "$IGN_DRY_JSON" worktree "$WT_IGN_PARENT" reason)" "nested-worktree"
assert_eq "ign dry-run child action" "$(decision_field "$IGN_DRY_JSON" worktree "$WT_IGN_CHILD" action)" "keep"
assert_eq "ign dry-run child reason" "$(decision_field "$IGN_DRY_JSON" worktree "$WT_IGN_CHILD" reason)" "untracked-files"
assert_eq "ign dry-run clone action" "$(decision_field "$IGN_DRY_JSON" worktree "$WT_IGN_CLONE" action)" "keep"
assert_eq "ign dry-run clone reason" "$(decision_field "$IGN_DRY_JSON" worktree "$WT_IGN_CLONE" reason)" "ignored-files"
assert_eq "ign dry-run clean action" "$(decision_field "$IGN_DRY_JSON" worktree "$WT_IGN_CLEAN" action)" "remove"
assert_eq "ign dry-run remove count" "$(json_query "$IGN_DRY_JSON" 'data["summary"]["remove"]')" "1"

IGN_APPLY_JSON="$SANDBOX/ign-apply.json"
FAKE_GH_JSON="$IGN_PR_JSON" python3 "$TOOL" --repo "$IGN_REPO" --apply --json >"$IGN_APPLY_JSON"
assert_eq "ign apply mode" "$(json_query "$IGN_APPLY_JSON" 'data["mode"]')" "apply"
assert_eq "ign apply env action" "$(decision_field "$IGN_APPLY_JSON" worktree "$WT_IGN_ENV" action)" "keep"
assert_eq "ign apply env reason" "$(decision_field "$IGN_APPLY_JSON" worktree "$WT_IGN_ENV" reason)" "ignored-files"
assert_eq "ign apply cache action" "$(decision_field "$IGN_APPLY_JSON" worktree "$WT_IGN_CACHE" action)" "keep"
assert_eq "ign apply cache reason" "$(decision_field "$IGN_APPLY_JSON" worktree "$WT_IGN_CACHE" reason)" "ignored-files"
assert_eq "ign apply parent action" "$(decision_field "$IGN_APPLY_JSON" worktree "$WT_IGN_PARENT" action)" "keep"
assert_eq "ign apply parent reason" "$(decision_field "$IGN_APPLY_JSON" worktree "$WT_IGN_PARENT" reason)" "nested-worktree"
assert_eq "ign apply child action" "$(decision_field "$IGN_APPLY_JSON" worktree "$WT_IGN_CHILD" action)" "keep"
assert_eq "ign apply child reason" "$(decision_field "$IGN_APPLY_JSON" worktree "$WT_IGN_CHILD" reason)" "untracked-files"
assert_eq "ign apply clone action" "$(decision_field "$IGN_APPLY_JSON" worktree "$WT_IGN_CLONE" action)" "keep"
assert_eq "ign apply clone reason" "$(decision_field "$IGN_APPLY_JSON" worktree "$WT_IGN_CLONE" reason)" "ignored-files"
assert_eq "ign apply clean action" "$(decision_field "$IGN_APPLY_JSON" worktree "$WT_IGN_CLEAN" action)" "removed"
assert_eq "ign apply removed count" "$(json_query "$IGN_APPLY_JSON" 'data["summary"]["removed"]')" "1"
assert_eq "ign apply error count" "$(json_query "$IGN_APPLY_JSON" 'data["summary"]["error"]')" "0"

assert_exists "ign env worktree preserved" "$WT_IGN_ENV"
assert_exists "ign env file preserved" "$WT_IGN_ENV/.env"
assert_branch_exists "ign env branch preserved" "$IGN_REPO" feat/ign-env
assert_exists "ign cache worktree preserved" "$WT_IGN_CACHE"
assert_exists "ign cache file preserved" "$WT_IGN_CACHE/__pycache__/mod.pyc"
assert_branch_exists "ign cache branch preserved" "$IGN_REPO" feat/ign-cache
assert_exists "ign parent worktree preserved" "$WT_IGN_PARENT"
assert_branch_exists "ign parent branch preserved" "$IGN_REPO" feat/ign-parent
assert_exists "ign child worktree preserved" "$WT_IGN_CHILD"
assert_exists "ign child wip file preserved" "$WT_IGN_CHILD/wip.txt"
assert_branch_exists "ign child branch preserved" "$IGN_REPO" feat/ign-child
if git -C "$IGN_REPO" worktree list --porcelain | grep -q '^prunable'; then
  fail "ign nested child worktree should not be prunable"
else
  pass "ign nested child worktree not prunable"
fi
assert_exists "ign clone worktree preserved" "$WT_IGN_CLONE"
assert_exists "ign clone git dir preserved" "$WT_IGN_CLONE/other-repo/.git"
assert_branch_exists "ign clone branch preserved" "$IGN_REPO" feat/ign-clone
assert_missing "ign clean worktree removed" "$WT_IGN_CLEAN"
assert_branch_missing "ign clean branch removed" "$IGN_REPO" feat/ign-clean
assert_exists "ign clean sibling preserved" "$WT_IGN_CLEAN_SIBLING"
assert_branch_exists "ign clean sibling branch preserved" "$IGN_REPO" feat/ign-clean-sibling

if [[ "$FAILURES" -gt 0 ]]; then
  echo "test-cleanup-worktrees: $FAILURES failure(s)." >&2
  exit 1
fi
echo "test-cleanup-worktrees: all passed."
