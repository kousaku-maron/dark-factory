#!/usr/bin/env bash
set -euo pipefail

# Tests dev/clean-worktrees.sh (and dev/lib/clean_worktrees.py) in an isolated
# mktemp -d sandbox with a fake gh executable on PATH and scratch git repos.
#
#   ./dev/test-clean-worktrees.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/lib/system-bash.sh"
ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)"
TOOL="$ROOT/dev/clean-worktrees.sh"

SANDBOX="$(mktemp -d)"
trap 'rm -rf "$SANDBOX"' EXIT
export HOME="$SANDBOX/home"
mkdir -p "$HOME" "$SANDBOX/bin"
export GIT_CONFIG_NOSYSTEM=1
export GIT_CONFIG_GLOBAL=/dev/null
export GIT_AUTHOR_NAME=test
export GIT_AUTHOR_EMAIL=test@example.com
export GIT_COMMITTER_NAME=test
export GIT_COMMITTER_EMAIL=test@example.com

FAILURES=0

ok() {
  echo "ok   - $1"
}

fail() {
  echo "FAIL - $1"
  FAILURES=$((FAILURES + 1))
}

assert_eq() {
  local label="$1" want="$2" got="$3"
  if [[ "$want" == "$got" ]]; then
    ok "$label"
  else
    fail "$label (want: $want, got: $got)"
  fi
}

assert_contains() {
  local label="$1" haystack="$2" needle="$3"
  if grep -Fq -- "$needle" <<<"$haystack"; then
    ok "$label"
  else
    fail "$label (missing: $needle)"
  fi
}

assert_exists() {
  local label="$1" path="$2"
  if [[ -e "$path" ]]; then
    ok "$label"
  else
    fail "$label (missing path: $path)"
  fi
}

assert_missing() {
  local label="$1" path="$2"
  if [[ ! -e "$path" ]]; then
    ok "$label"
  else
    fail "$label (expected removed: $path)"
  fi
}

assert_branch_exists() {
  local label="$1" repo="$2" branch="$3"
  if git -C "$repo" show-ref --verify --quiet "refs/heads/$branch"; then
    ok "$label"
  else
    fail "$label (missing branch: $branch)"
  fi
}

assert_branch_missing() {
  local label="$1" repo="$2" branch="$3"
  if ! git -C "$repo" show-ref --verify --quiet "refs/heads/$branch"; then
    ok "$label"
  else
    fail "$label (expected branch removed: $branch)"
  fi
}

# Fake gh reading PR JSON from $FAKE_GH_PRS. Supports --state, --head, --limit,
# --repo (logged to $FAKE_GH_LOG when set), and FAKE_GH_MODE=fail|badjson.
cat >"$SANDBOX/bin/gh" <<'EOF'
#!/usr/bin/env python3
import json
import os
import sys

if os.environ.get("FAKE_GH_LOG"):
    with open(os.environ["FAKE_GH_LOG"], "a", encoding="utf-8") as fh:
        fh.write(" ".join(sys.argv[1:]) + "\n")

mode = os.environ.get("FAKE_GH_MODE", "ok")
if mode == "fail":
    sys.stderr.write("simulated gh failure\n")
    sys.exit(1)
if mode == "badjson":
    sys.stdout.write("{not json\n")
    sys.exit(0)

args = sys.argv[1:]
if len(args) < 2 or args[0] != "pr" or args[1] != "list":
    sys.stderr.write(f"unexpected gh args: {args}\n")
    sys.exit(2)

state = "open"
head = None
limit = 30
i = 2
while i < len(args):
    tok = args[i]
    if tok == "--state" and i + 1 < len(args):
        state = args[i + 1]
        i += 2
    elif tok == "--head" and i + 1 < len(args):
        head = args[i + 1]
        i += 2
    elif tok == "--limit" and i + 1 < len(args):
        limit = int(args[i + 1])
        i += 2
    elif tok in ("--repo", "--json") and i + 1 < len(args):
        i += 2
    else:
        i += 1

with open(os.environ["FAKE_GH_PRS"], "r", encoding="utf-8") as fh:
    prs = json.load(fh)

out = []
for pr in prs:
    if state != "all" and pr.get("state", "").lower() != state.lower():
        continue
    if head is not None and pr.get("headRefName") != head:
        continue
    out.append(pr)

# Match gh behavior: newest first, capped by --limit.
out.sort(key=lambda p: p.get("number", 0), reverse=True)
print(json.dumps(out[:limit]))
EOF
chmod +x "$SANDBOX/bin/gh"
export PATH="$SANDBOX/bin:$PATH"

make_commit() {
  local dir="$1" file="$2" content="$3" msg="$4"
  printf '%s\n' "$content" >"$dir/$file"
  git -C "$dir" add "$file"
  git -C "$dir" commit -q -m "$msg"
  git -C "$dir" rev-parse HEAD
}

init_repo() {
  local name="$1"
  local origin="$SANDBOX/$name-origin.git"
  local repo="$SANDBOX/$name"
  git init -q --bare -b main "$origin"
  git init -q -b main "$repo"
  git -C "$repo" remote add origin "$origin"
  make_commit "$repo" "README.md" "init" "initial commit" >/dev/null
  git -C "$repo" push -q -u origin main
  git -C "$repo" remote set-head origin main
  echo "$repo"
}

write_prs() {
  local path="$1"
  cat >"$path"
}

# ---------------------------------------------------------------------------
# Scenario 1: full matrix of removable and protected cases (dry-run + apply)
# ---------------------------------------------------------------------------
REPO="$(init_repo matrix)"
WT="$SANDBOX/wts"
mkdir -p "$WT"

# Removable: regular merged PR, remote branch deleted.
git -C "$REPO" worktree add -q -b feat/merged-regular "$WT/merged-regular" main
SHA_MERGED_REG="$(make_commit "$WT/merged-regular" "a.txt" "a" "add a")"
git -C "$REPO" merge -q --no-ff feat/merged-regular -m "merge feat/merged-regular"

# Removable: squash-merged PR, remote branch deleted (not git-merged into main).
git -C "$REPO" worktree add -q -b feat/merged-squash "$WT/merged-squash" main
SHA_MERGED_SQUASH="$(make_commit "$WT/merged-squash" "b.txt" "b" "add b")"

# Removable: closed PR, remote branch still exists at same SHA.
git -C "$REPO" worktree add -q -b feat/closed "$WT/closed" main
SHA_CLOSED="$(make_commit "$WT/closed" "c.txt" "c" "add c")"
git -C "$WT/closed" push -q -u origin feat/closed

# Removable: branch with no worktree.
git -C "$REPO" checkout -q -b feat/no-wt main
SHA_NO_WT="$(make_commit "$REPO" "d.txt" "d" "add d")"
git -C "$REPO" checkout -q main

# Removable: local branch is strict ancestor of PR headRefOid.
git -C "$REPO" worktree add -q -b feat/ancestor "$WT/ancestor" main
SHA_ANC_OLD="$(make_commit "$WT/ancestor" "e1.txt" "e1" "add e1")"
SHA_ANC_HEAD="$(make_commit "$WT/ancestor" "e2.txt" "e2" "add e2")"
git -C "$WT/ancestor" reset -q --hard "$SHA_ANC_OLD"

# Removable: branch tracking origin/main (autoSetupMerge) whose PR is merged.
git -C "$REPO" worktree add -q -b feat/tracks-main "$WT/tracks-main" origin/main
SHA_TRACKS_MAIN="$(make_commit "$WT/tracks-main" "tm.txt" "tm" "add tm")"
git -C "$WT/tracks-main" branch --set-upstream-to=origin/main feat/tracks-main >/dev/null
git -C "$REPO" checkout -q main
make_commit "$REPO" "main-move.txt" "m" "advance main" >/dev/null
git -C "$REPO" push -q origin main

# Removable: worktree folder name differs from branch name, and path has spaces.
git -C "$REPO" worktree add -q -b feat/spaced-name "$WT/folder with spaces" main
SHA_SPACED="$(make_commit "$WT/folder with spaces" "s.txt" "s" "add s")"

# Protected: current worktree (we will invoke tool from here).
git -C "$REPO" worktree add -q -b feat/current "$WT/current" main
SHA_CURRENT="$(make_commit "$WT/current" "cur.txt" "cur" "add cur")"

# Protected: --base release branch.
git -C "$REPO" checkout -q -b release main
SHA_RELEASE="$(make_commit "$REPO" "rel.txt" "rel" "add rel")"
git -C "$REPO" checkout -q main

# Keep: staged change.
git -C "$REPO" worktree add -q -b feat/staged "$WT/staged" main
SHA_STAGED="$(make_commit "$WT/staged" "st.txt" "st" "add st")"
echo "staged" >"$WT/staged/staged.txt"
git -C "$WT/staged" add staged.txt

# Keep: unstaged change.
git -C "$REPO" worktree add -q -b feat/unstaged "$WT/unstaged" main
SHA_UNSTAGED="$(make_commit "$WT/unstaged" "un.txt" "un" "add un")"
echo "modified" >>"$WT/unstaged/un.txt"

# Keep: untracked file.
git -C "$REPO" worktree add -q -b feat/untracked "$WT/untracked" main
SHA_UNTRACKED="$(make_commit "$WT/untracked" "ut.txt" "ut" "add ut")"
echo "new" >"$WT/untracked/temp.txt"

# Keep: unpushed commit on top of merged PR head.
git -C "$REPO" worktree add -q -b feat/unpushed-after-merge "$WT/unpushed" main
SHA_UNPUSHED_BASE="$(make_commit "$WT/unpushed" "up1.txt" "up1" "add up1")"
git -C "$WT/unpushed" push -q -u origin feat/unpushed-after-merge
make_commit "$WT/unpushed" "up2.txt" "up2" "add up2 local only" >/dev/null

# Keep: local commit differs from PR head that is not in local object DB.
git -C "$REPO" worktree add -q -b feat/missing-pr-head "$WT/missing-head" main
make_commit "$WT/missing-head" "mh.txt" "mh" "add mh" >/dev/null

# Keep: local commit not contained in origin/<branch> even if PR head matches local.
git -C "$REPO" worktree add -q -b feat/remote-diverged "$WT/remote-diverged" main
make_commit "$WT/remote-diverged" "dv1.txt" "dv1" "remote base" >/dev/null
git -C "$WT/remote-diverged" push -q -u origin feat/remote-diverged
SHA_DIV_LOCAL="$(make_commit "$WT/remote-diverged" "dv2.txt" "dv2" "local ahead")"

# Keep: open PR.
git -C "$REPO" worktree add -q -b feat/open "$WT/open" main
SHA_OPEN="$(make_commit "$WT/open" "op.txt" "op" "add op")"

# Keep: closed PR + newer open PR on same branch.
git -C "$REPO" worktree add -q -b feat/reopened "$WT/reopened" main
SHA_REOPENED="$(make_commit "$WT/reopened" "ro.txt" "ro" "add ro")"

# Keep: no PR found.
git -C "$REPO" worktree add -q -b feat/no-pr "$WT/no-pr" main
make_commit "$WT/no-pr" "np.txt" "np" "add np" >/dev/null

# Keep: only a cross-repository (fork) PR has the same branch name.
git -C "$REPO" worktree add -q -b feat/fork-same-name "$WT/fork-same-name" main
SHA_FORK="$(make_commit "$WT/fork-same-name" "fk.txt" "fk" "add fk")"

# Keep: detached HEAD worktree.
git -C "$REPO" worktree add -q --detach "$WT/detached" main

# Keep: locked worktree (merged PR).
git -C "$REPO" worktree add -q -b feat/locked "$WT/locked" main
SHA_LOCKED="$(make_commit "$WT/locked" "lk.txt" "lk" "add lk")"
git -C "$REPO" worktree lock --reason "busy" "$WT/locked"

# Keep: in-progress git operation (clean MERGE_HEAD marker).
git -C "$REPO" worktree add -q -b feat/in-progress "$WT/in-progress" main
SHA_IN_PROGRESS="$(make_commit "$WT/in-progress" "ip.txt" "ip" "add ip")"
IP_GIT_DIR="$(git -C "$WT/in-progress" rev-parse --git-path MERGE_HEAD)"
case "$IP_GIT_DIR" in
  /*) echo "$SHA_IN_PROGRESS" >"$IP_GIT_DIR" ;;
  *) echo "$SHA_IN_PROGRESS" >"$WT/in-progress/$IP_GIT_DIR" ;;
esac

# Keep: prunable (missing directory) worktree.
git -C "$REPO" worktree add -q -b feat/prunable "$WT/prunable" main
SHA_PRUNABLE="$(make_commit "$WT/prunable" "pr.txt" "pr" "add pr")"
rm -rf "$WT/prunable"

MAIN_SHA="$(git -C "$REPO" rev-parse main)"
export FAKE_GH_PRS="$SANDBOX/prs.json"
write_prs "$FAKE_GH_PRS" <<EOF
[
  {"number": 1, "state": "MERGED", "headRefName": "main", "headRefOid": "$MAIN_SHA", "isCrossRepository": false, "mergedAt": "2026-01-01T00:00:00Z", "closedAt": "2026-01-01T00:00:00Z"},
  {"number": 2, "state": "MERGED", "headRefName": "release", "headRefOid": "$SHA_RELEASE", "isCrossRepository": false, "mergedAt": "2026-01-01T00:00:00Z", "closedAt": "2026-01-01T00:00:00Z"},
  {"number": 3, "state": "MERGED", "headRefName": "feat/current", "headRefOid": "$SHA_CURRENT", "isCrossRepository": false, "mergedAt": "2026-01-01T00:00:00Z", "closedAt": "2026-01-01T00:00:00Z"},
  {"number": 10, "state": "MERGED", "headRefName": "feat/merged-regular", "headRefOid": "$SHA_MERGED_REG", "isCrossRepository": false, "mergedAt": "2026-01-02T00:00:00Z", "closedAt": "2026-01-02T00:00:00Z"},
  {"number": 11, "state": "MERGED", "headRefName": "feat/merged-squash", "headRefOid": "$SHA_MERGED_SQUASH", "isCrossRepository": false, "mergedAt": "2026-01-02T00:00:00Z", "closedAt": "2026-01-02T00:00:00Z"},
  {"number": 12, "state": "CLOSED", "headRefName": "feat/closed", "headRefOid": "$SHA_CLOSED", "isCrossRepository": false, "mergedAt": null, "closedAt": "2026-01-02T00:00:00Z"},
  {"number": 13, "state": "MERGED", "headRefName": "feat/no-wt", "headRefOid": "$SHA_NO_WT", "isCrossRepository": false, "mergedAt": "2026-01-02T00:00:00Z", "closedAt": "2026-01-02T00:00:00Z"},
  {"number": 14, "state": "MERGED", "headRefName": "feat/ancestor", "headRefOid": "$SHA_ANC_HEAD", "isCrossRepository": false, "mergedAt": "2026-01-02T00:00:00Z", "closedAt": "2026-01-02T00:00:00Z"},
  {"number": 15, "state": "MERGED", "headRefName": "feat/tracks-main", "headRefOid": "$SHA_TRACKS_MAIN", "isCrossRepository": false, "mergedAt": "2026-01-02T00:00:00Z", "closedAt": "2026-01-02T00:00:00Z"},
  {"number": 16, "state": "MERGED", "headRefName": "feat/spaced-name", "headRefOid": "$SHA_SPACED", "isCrossRepository": false, "mergedAt": "2026-01-02T00:00:00Z", "closedAt": "2026-01-02T00:00:00Z"},
  {"number": 20, "state": "MERGED", "headRefName": "feat/staged", "headRefOid": "$SHA_STAGED", "isCrossRepository": false, "mergedAt": "2026-01-02T00:00:00Z", "closedAt": "2026-01-02T00:00:00Z"},
  {"number": 21, "state": "MERGED", "headRefName": "feat/unstaged", "headRefOid": "$SHA_UNSTAGED", "isCrossRepository": false, "mergedAt": "2026-01-02T00:00:00Z", "closedAt": "2026-01-02T00:00:00Z"},
  {"number": 22, "state": "MERGED", "headRefName": "feat/untracked", "headRefOid": "$SHA_UNTRACKED", "isCrossRepository": false, "mergedAt": "2026-01-02T00:00:00Z", "closedAt": "2026-01-02T00:00:00Z"},
  {"number": 23, "state": "MERGED", "headRefName": "feat/unpushed-after-merge", "headRefOid": "$SHA_UNPUSHED_BASE", "isCrossRepository": false, "mergedAt": "2026-01-02T00:00:00Z", "closedAt": "2026-01-02T00:00:00Z"},
  {"number": 24, "state": "MERGED", "headRefName": "feat/missing-pr-head", "headRefOid": "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef", "isCrossRepository": false, "mergedAt": "2026-01-02T00:00:00Z", "closedAt": "2026-01-02T00:00:00Z"},
  {"number": 25, "state": "MERGED", "headRefName": "feat/remote-diverged", "headRefOid": "$SHA_DIV_LOCAL", "isCrossRepository": false, "mergedAt": "2026-01-02T00:00:00Z", "closedAt": "2026-01-02T00:00:00Z"},
  {"number": 26, "state": "OPEN", "headRefName": "feat/open", "headRefOid": "$SHA_OPEN", "isCrossRepository": false, "mergedAt": null, "closedAt": null},
  {"number": 27, "state": "CLOSED", "headRefName": "feat/reopened", "headRefOid": "$SHA_REOPENED", "isCrossRepository": false, "mergedAt": null, "closedAt": "2026-01-02T00:00:00Z"},
  {"number": 28, "state": "OPEN", "headRefName": "feat/reopened", "headRefOid": "$SHA_REOPENED", "isCrossRepository": false, "mergedAt": null, "closedAt": null},
  {"number": 29, "state": "MERGED", "headRefName": "feat/fork-same-name", "headRefOid": "$SHA_FORK", "isCrossRepository": true, "mergedAt": "2026-01-02T00:00:00Z", "closedAt": "2026-01-02T00:00:00Z"},
  {"number": 30, "state": "MERGED", "headRefName": "feat/locked", "headRefOid": "$SHA_LOCKED", "isCrossRepository": false, "mergedAt": "2026-01-02T00:00:00Z", "closedAt": "2026-01-02T00:00:00Z"},
  {"number": 31, "state": "MERGED", "headRefName": "feat/in-progress", "headRefOid": "$SHA_IN_PROGRESS", "isCrossRepository": false, "mergedAt": "2026-01-02T00:00:00Z", "closedAt": "2026-01-02T00:00:00Z"},
  {"number": 32, "state": "MERGED", "headRefName": "feat/prunable", "headRefOid": "$SHA_PRUNABLE", "isCrossRepository": false, "mergedAt": "2026-01-02T00:00:00Z", "closedAt": "2026-01-02T00:00:00Z"}
]
EOF

# Sanity: dry-run by default when invoked from inside linked current worktree.
DRY_OUT="$(cd "$WT/current" && "$TOOL" --base release)"
assert_contains "dry-run header" "$DRY_OUT" "Mode: dry-run (pass --apply to remove)"
assert_contains "dry-run merged regular" "$DRY_OUT" "WOULD REMOVE worktree $WT/merged-regular [branch feat/merged-regular]"
assert_contains "dry-run merged squash" "$DRY_OUT" "WOULD REMOVE branch feat/merged-squash — merged PR #11"
assert_contains "dry-run closed" "$DRY_OUT" "WOULD REMOVE branch feat/closed — closed PR #12"
assert_contains "dry-run ancestor" "$DRY_OUT" "ancestor of head"
assert_contains "dry-run keep main" "$DRY_OUT" "KEEP worktree $REPO [branch main] — main worktree"
assert_contains "dry-run keep current" "$DRY_OUT" "KEEP worktree $WT/current [branch feat/current] — current worktree"
assert_contains "dry-run keep staged" "$DRY_OUT" "KEEP worktree $WT/staged [branch feat/staged] — uncommitted changes (staged)"
assert_contains "dry-run keep unstaged" "$DRY_OUT" "KEEP worktree $WT/unstaged [branch feat/unstaged] — uncommitted changes (unstaged)"
assert_contains "dry-run keep untracked" "$DRY_OUT" "KEEP worktree $WT/untracked [branch feat/untracked] — untracked files"
assert_contains "dry-run keep unpushed" "$DRY_OUT" "KEEP branch feat/unpushed-after-merge — unpushed or diverged commits"
assert_contains "dry-run keep missing head" "$DRY_OUT" "KEEP branch feat/missing-pr-head — local commit differs from merged PR #24 head (not in local repo)"
assert_contains "dry-run keep remote diverged" "$DRY_OUT" "KEEP branch feat/remote-diverged — unpushed commits relative to origin/feat/remote-diverged"
assert_contains "dry-run keep open" "$DRY_OUT" "KEEP branch feat/open — open PR #26"
assert_contains "dry-run keep reopened" "$DRY_OUT" "KEEP branch feat/reopened — open PR #28"
assert_contains "dry-run keep no pr" "$DRY_OUT" "KEEP branch feat/no-pr — no PR found"
assert_contains "dry-run keep fork" "$DRY_OUT" "KEEP branch feat/fork-same-name — no PR found"
assert_contains "dry-run keep detached" "$DRY_OUT" "KEEP worktree $WT/detached [detached] — detached HEAD"
assert_contains "dry-run keep locked" "$DRY_OUT" "KEEP worktree $WT/locked [branch feat/locked] — locked worktree"
assert_contains "dry-run keep in-progress" "$DRY_OUT" "KEEP worktree $WT/in-progress [branch feat/in-progress] — git operation in progress (merge)"
assert_contains "dry-run keep prunable" "$DRY_OUT" "KEEP worktree $WT/prunable [branch feat/prunable] — worktree path missing (prunable)"
assert_contains "dry-run keep release" "$DRY_OUT" "KEEP branch release — protected branch"
assert_contains "dry-run summary" "$DRY_OUT" "Summary: worktrees would_remove=6 kept=16 | branches would_remove=7 kept=16"

# Dry-run must leave everything untouched.
assert_exists "dry-run kept merged-regular wt" "$WT/merged-regular"
assert_branch_exists "dry-run kept feat/no-wt" "$REPO" "feat/no-wt"

# Apply from inside $WT/current.
APPLY_OUT="$(cd "$WT/current" && "$TOOL" --apply --base release)"
assert_contains "apply summary" "$APPLY_OUT" "Summary: worktrees removed=6 kept=16 failed=0 | branches removed=7 kept=16 failed=0"

# Eligible worktrees and branches removed.
assert_missing "removed merged-regular wt" "$WT/merged-regular"
assert_branch_missing "removed feat/merged-regular" "$REPO" "feat/merged-regular"
assert_missing "removed merged-squash wt" "$WT/merged-squash"
assert_branch_missing "removed feat/merged-squash" "$REPO" "feat/merged-squash"
assert_missing "removed closed wt" "$WT/closed"
assert_branch_missing "removed feat/closed" "$REPO" "feat/closed"
assert_branch_missing "removed feat/no-wt" "$REPO" "feat/no-wt"
assert_missing "removed ancestor wt" "$WT/ancestor"
assert_branch_missing "removed feat/ancestor" "$REPO" "feat/ancestor"
assert_missing "removed tracks-main wt" "$WT/tracks-main"
assert_branch_missing "removed feat/tracks-main" "$REPO" "feat/tracks-main"
assert_missing "removed spaced wt" "$WT/folder with spaces"
assert_branch_missing "removed feat/spaced-name" "$REPO" "feat/spaced-name"

# Protected / unsafe worktrees and branches kept.
assert_exists "kept main wt" "$REPO"
assert_branch_exists "kept main branch" "$REPO" "main"
assert_exists "kept current wt" "$WT/current"
assert_branch_exists "kept feat/current" "$REPO" "feat/current"
assert_branch_exists "kept release" "$REPO" "release"
assert_exists "kept staged wt" "$WT/staged"
assert_branch_exists "kept feat/staged" "$REPO" "feat/staged"
assert_exists "kept unstaged wt" "$WT/unstaged"
assert_branch_exists "kept feat/unstaged" "$REPO" "feat/unstaged"
assert_exists "kept untracked wt" "$WT/untracked"
assert_branch_exists "kept feat/untracked" "$REPO" "feat/untracked"
assert_exists "kept unpushed wt" "$WT/unpushed"
assert_branch_exists "kept feat/unpushed-after-merge" "$REPO" "feat/unpushed-after-merge"
assert_exists "kept missing-head wt" "$WT/missing-head"
assert_branch_exists "kept feat/missing-pr-head" "$REPO" "feat/missing-pr-head"
assert_exists "kept remote-diverged wt" "$WT/remote-diverged"
assert_branch_exists "kept feat/remote-diverged" "$REPO" "feat/remote-diverged"
assert_exists "kept open wt" "$WT/open"
assert_branch_exists "kept feat/open" "$REPO" "feat/open"
assert_exists "kept reopened wt" "$WT/reopened"
assert_branch_exists "kept feat/reopened" "$REPO" "feat/reopened"
assert_exists "kept no-pr wt" "$WT/no-pr"
assert_branch_exists "kept feat/no-pr" "$REPO" "feat/no-pr"
assert_exists "kept fork-same-name wt" "$WT/fork-same-name"
assert_branch_exists "kept feat/fork-same-name" "$REPO" "feat/fork-same-name"
assert_exists "kept detached wt" "$WT/detached"
assert_exists "kept locked wt" "$WT/locked"
assert_branch_exists "kept feat/locked" "$REPO" "feat/locked"
assert_exists "kept in-progress wt" "$WT/in-progress"
assert_branch_exists "kept feat/in-progress" "$REPO" "feat/in-progress"
assert_branch_exists "kept feat/prunable" "$REPO" "feat/prunable"
if git -C "$REPO" worktree list --porcelain | grep -Fq "worktree $WT/prunable"; then
  ok "kept prunable registration"
else
  fail "kept prunable registration"
fi

# Re-running apply with nothing eligible exits 0 with 0 removals.
RERUN_OUT="$(cd "$WT/current" && "$TOOL" --apply --base release)"
assert_contains "rerun zero removals" "$RERUN_OUT" "Summary: worktrees removed=0 kept=16 failed=0 | branches removed=0 kept=16 failed=0"

# ---------------------------------------------------------------------------
# Scenario 2: --limit fallback catches old OPEN PR and finds old MERGED PR
# ---------------------------------------------------------------------------
REPO2="$(init_repo limitrepo)"
git -C "$REPO2" checkout -q -b feat/old-merged main
SHA_OLD_MERGED="$(make_commit "$REPO2" "om.txt" "om" "old merged")"
git -C "$REPO2" checkout -q -b feat/old-open main
SHA_OLD_OPEN="$(make_commit "$REPO2" "oo.txt" "oo" "old open")"
git -C "$REPO2" checkout -q main

export FAKE_GH_PRS="$SANDBOX/prs2.json"
write_prs "$FAKE_GH_PRS" <<EOF
[
  {"number": 1, "state": "OPEN", "headRefName": "feat/old-open", "headRefOid": "$SHA_OLD_OPEN", "isCrossRepository": false, "mergedAt": null, "closedAt": null},
  {"number": 2, "state": "MERGED", "headRefName": "feat/old-merged", "headRefOid": "$SHA_OLD_MERGED", "isCrossRepository": false, "mergedAt": "2026-01-01T00:00:00Z", "closedAt": "2026-01-01T00:00:00Z"},
  {"number": 50, "state": "CLOSED", "headRefName": "feat/old-open", "headRefOid": "$SHA_OLD_OPEN", "isCrossRepository": false, "mergedAt": null, "closedAt": "2026-01-02T00:00:00Z"},
  {"number": 51, "state": "CLOSED", "headRefName": "other", "headRefOid": "0000000000000000000000000000000000000000", "isCrossRepository": false, "mergedAt": null, "closedAt": "2026-01-03T00:00:00Z"}
]
EOF

LIMIT_OUT="$("$TOOL" --repo "$REPO2" --limit 2 --apply)"
assert_contains "limit fallback kept old open" "$LIMIT_OUT" "KEEP branch feat/old-open — open PR #1"
assert_contains "limit fallback removed old merged" "$LIMIT_OUT" "REMOVED branch feat/old-merged — merged PR #2"
assert_branch_exists "limit fallback feat/old-open exists" "$REPO2" "feat/old-open"
assert_branch_missing "limit fallback feat/old-merged removed" "$REPO2" "feat/old-merged"

# ---------------------------------------------------------------------------
# Scenario 3: gh failure, invalid JSON, bad flags, and GitHub URL parsing
# ---------------------------------------------------------------------------
REPO3="$(init_repo errrepo)"
git -C "$REPO3" checkout -q -b feat/safe main
SHA_SAFE="$(make_commit "$REPO3" "s.txt" "s" "safe")"
git -C "$REPO3" checkout -q main
git -C "$REPO3" remote set-url origin "https://github.com/acme/app.git"

export FAKE_GH_PRS="$SANDBOX/prs3.json"
write_prs "$FAKE_GH_PRS" <<EOF
[
  {"number": 1, "state": "MERGED", "headRefName": "feat/safe", "headRefOid": "$SHA_SAFE", "isCrossRepository": false, "mergedAt": "2026-01-01T00:00:00Z", "closedAt": "2026-01-01T00:00:00Z"}
]
EOF

export FAKE_GH_MODE=fail
if "$TOOL" --repo "$REPO3" --apply >/dev/null 2>&1; then
  fail "gh failure exited 0"
else
  ok "gh failure exited non-zero"
fi
assert_branch_exists "gh failure kept branch" "$REPO3" "feat/safe"

export FAKE_GH_MODE=badjson
if "$TOOL" --repo "$REPO3" --apply >/dev/null 2>&1; then
  fail "bad JSON exited 0"
else
  ok "bad JSON exited non-zero"
fi
assert_branch_exists "bad JSON kept branch" "$REPO3" "feat/safe"

export FAKE_GH_MODE=ok
export FAKE_GH_LOG="$SANDBOX/gh.log"
: >"$FAKE_GH_LOG"
"$TOOL" --repo "$REPO3" --dry-run >/dev/null
assert_contains "parsed https github repo" "$(cat "$FAKE_GH_LOG")" "--repo acme/app"

git -C "$REPO3" remote set-url origin "git@github.com:me/alpha.git"
: >"$FAKE_GH_LOG"
"$TOOL" --repo "$REPO3" --dry-run >/dev/null
assert_contains "parsed ssh github repo" "$(cat "$FAKE_GH_LOG")" "--repo me/alpha"

set +e
"$TOOL" --repo "$REPO3" --dry-run --apply >/dev/null 2>&1
RC=$?
set -e
assert_eq "conflicting flags exit 2" "2" "$RC"

if [[ "$FAILURES" -gt 0 ]]; then
  echo "test-clean-worktrees: $FAILURES failure(s)." >&2
  exit 1
fi
echo "test-clean-worktrees: all passed."
