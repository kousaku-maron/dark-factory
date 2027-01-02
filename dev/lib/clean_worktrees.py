#!/usr/bin/env python3
"""Safely clean up git worktrees and local branches for merged or closed PRs.

Default mode is dry-run: it prints every worktree and local branch that would
be removed or kept (with the reason) without modifying anything. Pass --apply
to perform the removals.

Safety rules (fail-closed):
- Never removes the main worktree, the current worktree (caller cwd or --repo
  toplevel), locked worktrees, prunable (missing) worktrees, detached HEAD
  worktrees, bare entries, or worktrees with an in-progress git operation.
- Never removes protected branches: main, master, the remote's default branch,
  any branch passed with --base, or any branch checked out in a kept worktree.
- Never removes a worktree with staged, unstaged, or untracked changes, or when
  git status fails. git worktree remove is run without --force.
- Never removes a branch without a same-repository MERGED or CLOSED PR, or when
  any same-repository PR for that branch is still OPEN.
- Never removes a branch whose local commit differs from (and is not an
  ancestor of) the latest merged/closed PR's headRefOid, or that has commits
  not contained in refs/remotes/<remote>/<branch> or a non-base tracking
  upstream.
- Never deletes anything if gh fails or returns invalid data.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import subprocess
import sys
from typing import Optional

DEFAULT_PR_LIMIT = 1000
PER_BRANCH_PR_LIMIT = 100
PR_FIELDS = "number,state,headRefName,headRefOid,isCrossRepository,mergedAt,closedAt"
IN_PROGRESS_FILES = (
    ("MERGE_HEAD", "merge"),
    ("REBASE_HEAD", "rebase"),
    ("rebase-merge", "rebase"),
    ("rebase-apply", "rebase"),
    ("CHERRY_PICK_HEAD", "cherry-pick"),
    ("REVERT_HEAD", "revert"),
    ("BISECT_LOG", "bisect"),
)
GITHUB_URL_PATTERNS = (
    re.compile(r"^https?://(?:[^@/]+@)?github\.com/([^/]+/[^/]+?)(?:\.git)?/?$"),
    re.compile(r"^git@github\.com:([^/]+/[^/]+?)(?:\.git)?/?$"),
    re.compile(r"^ssh://(?:[^@/]+@)?github\.com(?::\d+)?/([^/]+/[^/]+?)(?:\.git)?/?$"),
)


@dataclasses.dataclass(frozen=True)
class Worktree:
    path: str
    head: str
    branch: Optional[str]
    detached: bool
    bare: bool
    locked: bool
    prunable: bool
    is_main: bool


@dataclasses.dataclass(frozen=True)
class LocalBranch:
    name: str
    sha: str
    upstream: str


@dataclasses.dataclass(frozen=True)
class Decision:
    action: str  # "remove" or "keep"
    reason: str


class ToolError(Exception):
    """Fatal inspection failure that stops before modifying anything."""


def run_cmd(
    args: list[str],
    *,
    cwd: Optional[str] = None,
    check: bool = False,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        args,
        cwd=cwd,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if check and proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}"
        raise ToolError(f"{' '.join(args)} failed: {detail}")
    return proc


def parse_github_repo(remote_url: str) -> Optional[str]:
    url = remote_url.strip()
    for pattern in GITHUB_URL_PATTERNS:
        match = pattern.match(url)
        if match:
            return match.group(1)
    return None


def is_within(path: str, root: str) -> bool:
    real_path = os.path.realpath(path)
    real_root = os.path.realpath(root)
    return real_path == real_root or real_path.startswith(real_root + os.sep)


def parse_worktrees(porcelain_z: str) -> list[Worktree]:
    entries: list[Worktree] = []
    record: dict[str, str] = {}
    flags: set[str] = set()

    def flush() -> None:
        if "worktree" not in record:
            return
        branch_ref = record.get("branch", "")
        branch = (
            branch_ref[len("refs/heads/"):]
            if branch_ref.startswith("refs/heads/")
            else None
        )
        entries.append(
            Worktree(
                path=record["worktree"],
                head=record.get("HEAD", ""),
                branch=branch,
                detached="detached" in flags,
                bare="bare" in flags,
                locked="locked" in flags,
                prunable="prunable" in flags,
                is_main=(len(entries) == 0),
            )
        )
        record.clear()
        flags.clear()

    for token in porcelain_z.split("\0"):
        if token == "":
            flush()
            continue
        if " " in token:
            key, value = token.split(" ", 1)
            if key in ("locked", "prunable"):
                flags.add(key)
            else:
                record[key] = value
        else:
            flags.add(token)
    flush()
    return entries


def list_worktrees(repo: str) -> list[Worktree]:
    proc = run_cmd(
        ["git", "-C", repo, "worktree", "list", "--porcelain", "-z"],
        check=True,
    )
    worktrees = parse_worktrees(proc.stdout)
    if not worktrees:
        raise ToolError("git worktree list returned no worktrees")
    return worktrees


def list_local_branches(repo: str) -> list[LocalBranch]:
    proc = run_cmd(
        [
            "git",
            "-C",
            repo,
            "for-each-ref",
            "--format=%(refname:short)\t%(objectname)\t%(upstream)",
            "refs/heads",
        ],
        check=True,
    )
    branches: list[LocalBranch] = []
    for line in proc.stdout.splitlines():
        if not line:
            continue
        parts = line.split("\t")
        name = parts[0]
        sha = parts[1] if len(parts) > 1 else ""
        upstream = parts[2] if len(parts) > 2 else ""
        branches.append(LocalBranch(name=name, sha=sha, upstream=upstream))
    return branches


def resolve_ref(repo: str, ref: str) -> Optional[str]:
    proc = run_cmd(["git", "-C", repo, "rev-parse", "--verify", "--quiet", ref])
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def commit_exists(repo: str, sha: str) -> bool:
    if not sha:
        return False
    proc = run_cmd(["git", "-C", repo, "cat-file", "-e", f"{sha}^{{commit}}"])
    return proc.returncode == 0


def is_ancestor(repo: str, ancestor: str, descendant: str) -> bool:
    proc = run_cmd(["git", "-C", repo, "merge-base", "--is-ancestor", ancestor, descendant])
    return proc.returncode == 0


def detect_default_branch(repo: str, remote: str) -> Optional[str]:
    proc = run_cmd(
        [
            "git",
            "-C",
            repo,
            "symbolic-ref",
            "--quiet",
            "--short",
            f"refs/remotes/{remote}/HEAD",
        ]
    )
    if proc.returncode != 0:
        return None
    value = proc.stdout.strip()
    prefix = f"{remote}/"
    if value.startswith(prefix):
        return value[len(prefix):]
    return value or None


def detect_github_repo(repo: str, remote: str) -> Optional[str]:
    proc = run_cmd(["git", "-C", repo, "config", "--get", f"remote.{remote}.url"])
    if proc.returncode != 0:
        return None
    return parse_github_repo(proc.stdout)


def check_in_progress_op(worktree_path: str) -> Optional[str]:
    for marker, label in IN_PROGRESS_FILES:
        proc = run_cmd(["git", "-C", worktree_path, "rev-parse", "--git-path", marker])
        if proc.returncode != 0:
            return "unknown git state"
        rel = proc.stdout.strip()
        if not rel:
            continue
        full = rel if os.path.isabs(rel) else os.path.join(worktree_path, rel)
        if os.path.exists(full):
            return label
    return None


def check_dirty_reason(worktree_path: str) -> Optional[str]:
    proc = run_cmd(
        ["git", "-C", worktree_path, "status", "--porcelain=v1", "-z", "--untracked-files=all"]
    )
    if proc.returncode != 0:
        return "cannot inspect worktree status"
    if not proc.stdout:
        return None
    has_staged = False
    has_unstaged = False
    has_untracked = False
    tokens = proc.stdout.split("\0")
    index = 0
    while index < len(tokens):
        entry = tokens[index]
        index += 1
        if not entry:
            continue
        if len(entry) >= 2:
            x, y = entry[0], entry[1]
            if x == "?" and y == "?":
                has_untracked = True
            else:
                if x not in (" ", "?"):
                    has_staged = True
                if y not in (" ", "?"):
                    has_unstaged = True
                if x in ("R", "C"):
                    index += 1
    parts: list[str] = []
    if has_staged:
        parts.append("staged")
    if has_unstaged:
        parts.append("unstaged")
    if has_untracked:
        parts.append("untracked")
    if parts == ["untracked"]:
        return "untracked files"
    if parts:
        return f"uncommitted changes ({', '.join(parts)})"
    return "uncommitted changes"


def merge_prs(
    prs_by_branch: dict[str, list[dict[str, object]]],
    prs: list[dict[str, object]],
) -> None:
    seen_by_branch: dict[str, set[object]] = {
        branch: {pr.get("number") for pr in items}
        for branch, items in prs_by_branch.items()
    }
    for pr in prs:
        if pr.get("isCrossRepository"):
            continue
        head_ref = pr.get("headRefName")
        if not isinstance(head_ref, str) or not head_ref:
            continue
        number = pr.get("number")
        seen = seen_by_branch.setdefault(head_ref, set())
        if number is not None and number in seen:
            continue
        seen.add(number)
        prs_by_branch.setdefault(head_ref, []).append(pr)


def index_prs_by_branch(prs: list[dict[str, object]]) -> dict[str, list[dict[str, object]]]:
    by_branch: dict[str, list[dict[str, object]]] = {}
    merge_prs(by_branch, prs)
    return by_branch


def fetch_prs(
    repo: str,
    gh_repo: Optional[str],
    limit: int,
    *,
    state: str = "all",
    head: Optional[str] = None,
) -> list[dict[str, object]]:
    cmd = ["gh", "pr", "list"]
    if gh_repo:
        cmd.extend(["--repo", gh_repo])
    cmd.extend(["--state", state, "--limit", str(limit), "--json", PR_FIELDS])
    if head is not None:
        cmd.extend(["--head", head])
    proc = run_cmd(cmd, cwd=repo, check=True)
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ToolError(f"gh returned invalid JSON: {exc}") from exc
    if not isinstance(data, list):
        raise ToolError("gh pr list did not return a JSON array")
    return [item for item in data if isinstance(item, dict)]


def pr_sort_key(pr: dict[str, object]) -> tuple[str, int]:
    when = pr.get("mergedAt") or pr.get("closedAt") or ""
    number = pr.get("number")
    return (str(when), int(number) if isinstance(number, int) else 0)


def evaluate_branch(
    repo: str,
    branch: LocalBranch,
    remote: str,
    protected_branches: set[str],
    protected_upstreams: set[str],
    prs_by_branch: dict[str, list[dict[str, object]]],
    lookup_errors: dict[str, str],
) -> Decision:
    if branch.name in protected_branches:
        return Decision("keep", "protected branch")
    if branch.name in lookup_errors:
        return Decision("keep", f"PR lookup failed: {lookup_errors[branch.name]}")

    matching = prs_by_branch.get(branch.name, [])
    for pr in matching:
        if pr.get("state") == "OPEN":
            return Decision("keep", f"open PR #{pr.get('number')}")

    finished = [pr for pr in matching if pr.get("state") in ("MERGED", "CLOSED")]
    if not finished:
        return Decision("keep", "no PR found")

    finished.sort(key=pr_sort_key, reverse=True)
    pr = finished[0]
    state = str(pr.get("state", "")).lower()
    number = pr.get("number")
    label = f"{state} PR #{number}"
    pr_head = str(pr.get("headRefOid") or "").strip()

    if not pr_head:
        return Decision("keep", f"{label} missing head SHA")

    ancestor_note = ""
    if branch.sha != pr_head:
        if not commit_exists(repo, pr_head):
            return Decision(
                "keep",
                f"local commit differs from {label} head (not in local repo)",
            )
        if not is_ancestor(repo, branch.sha, pr_head):
            return Decision(
                "keep",
                f"unpushed or diverged commits vs {label} head",
            )
        ancestor_note = " (ancestor of head)"

    remote_branch_ref = f"refs/remotes/{remote}/{branch.name}"
    remote_sha = resolve_ref(repo, remote_branch_ref)
    if remote_sha and branch.sha != remote_sha and not is_ancestor(repo, branch.sha, remote_sha):
        return Decision("keep", f"unpushed commits relative to {remote}/{branch.name}")

    if (
        branch.upstream
        and branch.upstream != remote_branch_ref
        and branch.upstream not in protected_upstreams
    ):
        upstream_sha = resolve_ref(repo, branch.upstream)
        if upstream_sha and branch.sha != upstream_sha and not is_ancestor(repo, branch.sha, upstream_sha):
            short = branch.upstream[len("refs/remotes/"):] if branch.upstream.startswith("refs/remotes/") else branch.upstream
            return Decision("keep", f"unpushed commits relative to {short}")

    return Decision("remove", f"{label}{ancestor_note}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="clean-worktrees.sh",
        description="Safely remove git worktrees and local branches for merged or closed PRs.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be removed or kept without changing anything (default).",
    )
    mode.add_argument(
        "--apply",
        action="store_true",
        help="Remove eligible worktrees and local branches.",
    )
    parser.add_argument(
        "--repo",
        default=".",
        help="Path inside the target git repository (default: current directory).",
    )
    parser.add_argument(
        "--remote",
        default="origin",
        help="Git remote name to compare against (default: origin).",
    )
    parser.add_argument(
        "--gh-repo",
        default=None,
        help="GitHub repository in OWNER/REPO form (default: parsed from remote URL).",
    )
    parser.add_argument(
        "--base",
        action="append",
        default=[],
        help="Additional protected base branch name (repeatable).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_PR_LIMIT,
        help=f"Initial gh pr list limit before per-branch fallback (default: {DEFAULT_PR_LIMIT}).",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.limit < 1:
        parser.error("--limit must be a positive integer")

    apply_mode = bool(args.apply)
    caller_cwd = os.path.realpath(os.getcwd())
    target_path = os.path.realpath(args.repo)

    try:
        repo_toplevel_proc = run_cmd(
            ["git", "-C", target_path, "rev-parse", "--show-toplevel"],
            check=True,
        )
        repo_toplevel = os.path.realpath(repo_toplevel_proc.stdout.strip())
        worktrees = list_worktrees(repo_toplevel)
        main_worktree = worktrees[0]
        main_repo = os.path.realpath(main_worktree.path)
        branches = list_local_branches(main_repo)

        default_branch = detect_default_branch(main_repo, args.remote)
        protected_branches = {"main", "master"}
        if default_branch:
            protected_branches.add(default_branch)
        for name in args.base:
            protected_branches.add(name)

        current_worktrees: set[str] = set()
        for wt in worktrees:
            wt_real = os.path.realpath(wt.path)
            if wt.is_main and wt.branch:
                protected_branches.add(wt.branch)
            if is_within(caller_cwd, wt_real) or is_within(repo_toplevel, wt_real):
                current_worktrees.add(wt_real)
                if wt.branch:
                    protected_branches.add(wt.branch)

        protected_upstreams = {
            f"refs/remotes/{args.remote}/{name}" for name in protected_branches
        }

        gh_repo = args.gh_repo or detect_github_repo(main_repo, args.remote)
        all_prs = fetch_prs(main_repo, gh_repo, args.limit)
        prs_by_branch = index_prs_by_branch(all_prs)
        lookup_errors: dict[str, str] = {}

        if len(all_prs) >= args.limit:
            open_limit = max(args.limit, DEFAULT_PR_LIMIT)
            open_prs = fetch_prs(main_repo, gh_repo, open_limit, state="open")
            merge_prs(prs_by_branch, open_prs)
            for branch in branches:
                if branch.name in protected_branches:
                    continue
                if branch.name in prs_by_branch and len(open_prs) < open_limit:
                    continue
                try:
                    extra = fetch_prs(
                        main_repo,
                        gh_repo,
                        PER_BRANCH_PR_LIMIT,
                        head=branch.name,
                    )
                except ToolError as exc:
                    lookup_errors[branch.name] = str(exc)
                    continue
                merge_prs(prs_by_branch, extra)
    except ToolError as exc:
        print(f"clean-worktrees: {exc}", file=sys.stderr)
        return 1

    branch_decisions: dict[str, Decision] = {
        b.name: evaluate_branch(
            main_repo,
            b,
            args.remote,
            protected_branches,
            protected_upstreams,
            prs_by_branch,
            lookup_errors,
        )
        for b in branches
    }
    branch_by_name = {b.name: b for b in branches}

    worktree_decisions: list[tuple[Worktree, Decision]] = []
    kept_branches_by_wt: dict[str, str] = {}
    for wt in worktrees:
        wt_real = os.path.realpath(wt.path)
        if wt.is_main:
            decision = Decision("keep", "main worktree")
        elif wt.bare:
            decision = Decision("keep", "bare repository")
        elif wt_real in current_worktrees:
            decision = Decision("keep", "current worktree")
        elif wt.locked:
            decision = Decision("keep", "locked worktree")
        elif wt.prunable or not os.path.isdir(wt.path):
            decision = Decision("keep", "worktree path missing (prunable)")
        elif wt.detached or wt.branch is None:
            decision = Decision("keep", "detached HEAD")
        else:
            op = check_in_progress_op(wt.path)
            if op:
                decision = Decision("keep", f"git operation in progress ({op})")
            else:
                dirty = check_dirty_reason(wt.path)
                if dirty:
                    decision = Decision("keep", dirty)
                else:
                    decision = branch_decisions.get(
                        wt.branch,
                        Decision("keep", "branch not found"),
                    )
        worktree_decisions.append((wt, decision))
        if decision.action != "remove" and wt.branch:
            kept_branches_by_wt.setdefault(wt.branch, decision.reason)

    mode_label = "apply" if apply_mode else "dry-run (pass --apply to remove)"
    print(f"Mode: {mode_label}")
    print(f"Repo: {main_repo}")
    print()

    wt_removed = 0
    wt_would_remove = 0
    wt_kept = 0
    wt_failed = 0
    failed_wt_branches: set[str] = set()

    for wt, decision in worktree_decisions:
        tag = f"branch {wt.branch}" if wt.branch else ("bare" if wt.bare else "detached")
        if decision.action != "remove":
            print(f"KEEP worktree {wt.path} [{tag}] — {decision.reason}")
            wt_kept += 1
            continue
        if not apply_mode:
            print(f"WOULD REMOVE worktree {wt.path} [{tag}] — {decision.reason}")
            wt_would_remove += 1
            continue
        proc = run_cmd(["git", "-C", main_repo, "worktree", "remove", os.path.realpath(wt.path)])
        if proc.returncode != 0:
            detail = proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}"
            print(f"FAILED worktree {wt.path} [{tag}] — git worktree remove failed: {detail}")
            wt_failed += 1
            if wt.branch:
                failed_wt_branches.add(wt.branch)
        else:
            print(f"REMOVED worktree {wt.path} [{tag}] — {decision.reason}")
            wt_removed += 1

    br_removed = 0
    br_would_remove = 0
    br_kept = 0
    br_failed = 0

    for branch in branches:
        if branch.name in failed_wt_branches:
            print(f"KEEP branch {branch.name} — worktree removal failed")
            br_kept += 1
            continue
        if branch.name in kept_branches_by_wt:
            wt_reason = kept_branches_by_wt[branch.name]
            branch_reason = branch_decisions[branch.name].reason
            if wt_reason == branch_reason:
                print(f"KEEP branch {branch.name} — {branch_reason}")
            else:
                print(f"KEEP branch {branch.name} — worktree kept: {wt_reason}")
            br_kept += 1
            continue
        decision = branch_decisions[branch.name]
        if decision.action != "remove":
            print(f"KEEP branch {branch.name} — {decision.reason}")
            br_kept += 1
            continue
        if not apply_mode:
            print(f"WOULD REMOVE branch {branch.name} — {decision.reason}")
            br_would_remove += 1
            continue
        current_sha = resolve_ref(main_repo, f"refs/heads/{branch.name}")
        expected_sha = branch_by_name[branch.name].sha
        if current_sha != expected_sha:
            print(f"KEEP branch {branch.name} — ref moved during run")
            br_kept += 1
            continue
        proc = run_cmd(["git", "-C", main_repo, "branch", "-D", "--", branch.name])
        if proc.returncode != 0:
            detail = proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}"
            print(f"FAILED branch {branch.name} — git branch -D failed: {detail}")
            br_failed += 1
        else:
            print(f"REMOVED branch {branch.name} — {decision.reason}")
            br_removed += 1

    print()
    if apply_mode:
        print(
            f"Summary: worktrees removed={wt_removed} kept={wt_kept} failed={wt_failed}"
            f" | branches removed={br_removed} kept={br_kept} failed={br_failed}"
        )
    else:
        print(
            f"Summary: worktrees would_remove={wt_would_remove} kept={wt_kept}"
            f" | branches would_remove={br_would_remove} kept={br_kept}"
        )

    if wt_failed > 0 or br_failed > 0 or lookup_errors:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
