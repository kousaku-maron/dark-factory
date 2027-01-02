#!/usr/bin/env python3
"""Safely clean up git worktrees and local branches for MERGED/CLOSED PRs."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, replace
from typing import Callable, Optional

IN_PROGRESS_MARKERS = (
    "MERGE_HEAD",
    "rebase-merge",
    "rebase-apply",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "BISECT_LOG",
    "sequencer",
    "autostash",
)

DEFAULT_PROTECTED_BRANCHES = frozenset(("main", "master"))


@dataclass(frozen=True)
class PrInfo:
    number: int
    state: str
    head_ref_name: str
    head_ref_oid: str
    url: str = ""


@dataclass(frozen=True)
class BranchRef:
    name: str
    sha: str
    remote_sha: Optional[str] = None
    upstream_ref: Optional[str] = None
    upstream_sha: Optional[str] = None


@dataclass(frozen=True)
class WorktreeInfo:
    path: str
    head_sha: Optional[str]
    branch: Optional[str]
    is_primary: bool
    is_current: bool
    locked_reason: Optional[str]
    prunable: bool
    exists: bool
    dirty_staged_or_unstaged: bool = False
    dirty_untracked: bool = False
    dirty_hidden: bool = False
    operation_in_progress: Optional[str] = None
    probe_error: Optional[str] = None


@dataclass(frozen=True)
class Decision:
    kind: str
    target: str
    branch: Optional[str]
    action: str
    reason: str
    pr: Optional[PrInfo] = None
    expected_sha: Optional[str] = None


def _norm_path(path: str) -> str:
    return os.path.normpath(path)


def parse_worktrees(
    porcelain_z: str,
    primary_path: str,
    current_path: Optional[str],
) -> list[WorktreeInfo]:
    """Parse `git worktree list --porcelain -z` output into WorktreeInfo items."""
    norm_primary = _norm_path(primary_path)
    norm_current = _norm_path(current_path) if current_path is not None else None

    entries: list[WorktreeInfo] = []
    current: dict[str, object] = {}

    def flush() -> None:
        if "path" not in current:
            return
        wt_path = str(current["path"])
        norm_wt = _norm_path(wt_path)
        entries.append(
            WorktreeInfo(
                path=wt_path,
                head_sha=current.get("head_sha") if isinstance(current.get("head_sha"), str) else None,
                branch=current.get("branch") if isinstance(current.get("branch"), str) else None,
                is_primary=(norm_wt == norm_primary),
                is_current=(norm_current is not None and norm_wt == norm_current),
                locked_reason=(
                    current["locked_reason"]
                    if isinstance(current.get("locked_reason"), str)
                    else None
                ),
                prunable=bool(current.get("prunable", False)),
                exists=True,
            )
        )
        current.clear()

    for token in porcelain_z.split("\0"):
        if token == "":
            flush()
            continue
        if token.startswith("worktree "):
            current["path"] = token[len("worktree ") :]
        elif token.startswith("HEAD "):
            current["head_sha"] = token[len("HEAD ") :]
        elif token.startswith("branch "):
            ref = token[len("branch ") :]
            prefix = "refs/heads/"
            current["branch"] = ref[len(prefix) :] if ref.startswith(prefix) else ref
        elif token == "detached":
            current["branch"] = None
        elif token == "locked":
            current["locked_reason"] = ""
        elif token.startswith("locked "):
            current["locked_reason"] = token[len("locked ") :]
        elif token == "prunable" or token.startswith("prunable "):
            current["prunable"] = True

    flush()
    return entries


def parse_status_z(output: str) -> tuple[bool, bool]:
    """Return (dirty_staged_or_unstaged, dirty_untracked) from porcelain -z status."""
    tokens = output.split("\0")
    dirty_staged_or_unstaged = False
    dirty_untracked = False
    idx = 0
    while idx < len(tokens):
        entry = tokens[idx]
        if entry == "":
            idx += 1
            continue
        if len(entry) < 3:
            dirty_staged_or_unstaged = True
            idx += 1
            continue
        xy = entry[:2]
        if xy == "??":
            dirty_untracked = True
            idx += 1
        elif "R" in xy or "C" in xy:
            dirty_staged_or_unstaged = True
            idx += 2
        else:
            dirty_staged_or_unstaged = True
            idx += 1
    return dirty_staged_or_unstaged, dirty_untracked


def parse_ls_files_v_z(output: str) -> bool:
    """Return True if any tracked file has skip-worktree or assume-unchanged flags."""
    for entry in output.split("\0"):
        if not entry:
            continue
        tag = entry[0]
        if tag == "S" or tag.islower():
            return True
    return False


def parse_prs(raw_json: str) -> dict[str, list[PrInfo]]:
    """Parse and validate `gh pr list --json ...` output; exclude fork PRs."""
    try:
        data = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid PR JSON: {exc}") from exc

    if not isinstance(data, list):
        raise ValueError("Invalid PR JSON: expected a list")

    prs_by_branch: dict[str, list[PrInfo]] = {}
    for index, item in enumerate(data):
        if not isinstance(item, dict):
            raise ValueError(f"Invalid PR JSON at index {index}: expected an object")
        number = item.get("number")
        if not isinstance(number, int) or isinstance(number, bool):
            raise ValueError(f"Invalid PR JSON at index {index}: 'number' must be an int")
        state = item.get("state")
        if not isinstance(state, str) or not state.strip():
            raise ValueError(f"Invalid PR JSON at index {index}: 'state' must be a non-empty string")
        head_ref_name = item.get("headRefName")
        if not isinstance(head_ref_name, str) or not head_ref_name:
            raise ValueError(
                f"Invalid PR JSON at index {index}: 'headRefName' must be a non-empty string"
            )
        head_ref_oid = item.get("headRefOid")
        if not isinstance(head_ref_oid, str) or not head_ref_oid:
            raise ValueError(
                f"Invalid PR JSON at index {index}: 'headRefOid' must be a non-empty string"
            )
        is_cross_repo = item.get("isCrossRepository")
        if not isinstance(is_cross_repo, bool):
            raise ValueError(
                f"Invalid PR JSON at index {index}: 'isCrossRepository' must be a bool"
            )
        url = item.get("url", "")
        if url is None:
            url = ""
        if not isinstance(url, str):
            raise ValueError(f"Invalid PR JSON at index {index}: 'url' must be a string")

        if is_cross_repo is not False:
            continue

        pr = PrInfo(
            number=number,
            state=state.upper(),
            head_ref_name=head_ref_name,
            head_ref_oid=head_ref_oid,
            url=url,
        )
        prs_by_branch.setdefault(head_ref_name, []).append(pr)

    return prs_by_branch


def match_pr(
    branch: str,
    head_sha: str,
    prs_by_branch: dict[str, list[PrInfo]],
) -> tuple[Optional[PrInfo], str]:
    """Match a local branch/SHA against same-repo PRs."""
    prs = prs_by_branch.get(branch)
    if not prs:
        return None, "no-pr"

    open_prs = [pr for pr in prs if pr.state == "OPEN"]
    if open_prs:
        return max(open_prs, key=lambda pr: pr.number), "open-pr"

    latest = max(prs, key=lambda pr: pr.number)
    if latest.state not in ("MERGED", "CLOSED"):
        return latest, f"pr-state-{latest.state.lower()}"

    if latest.head_ref_oid.lower() != head_sha.lower():
        return latest, "pr-head-mismatch"

    return latest, "merged-pr" if latest.state == "MERGED" else "closed-pr"


def check_branch_safety(
    branch: BranchRef,
    remote: str,
    protected_branches: set[str],
    prs_by_branch: dict[str, list[PrInfo]],
    is_ancestor: Callable[[str, str], bool],
) -> tuple[str, str, Optional[PrInfo]]:
    """Decide whether a local branch is safe to remove."""
    if branch.name in protected_branches:
        return "keep", "protected-branch", None

    if branch.remote_sha and branch.remote_sha.lower() != branch.sha.lower():
        reason = (
            "unpushed-commits"
            if is_ancestor(branch.remote_sha, branch.sha)
            else "diverged-from-remote"
        )
        return "keep", reason, None

    expected_remote_ref = f"refs/remotes/{remote}/{branch.name}"
    protected_remote_refs = {f"refs/remotes/{remote}/{name}" for name in protected_branches}
    if (
        branch.upstream_sha
        and branch.upstream_ref != expected_remote_ref
        and branch.upstream_ref not in protected_remote_refs
        and branch.upstream_sha.lower() != branch.sha.lower()
    ):
        reason = (
            "unpushed-commits"
            if is_ancestor(branch.upstream_sha, branch.sha)
            else "diverged-from-upstream"
        )
        return "keep", reason, None

    pr, reason = match_pr(branch.name, branch.sha, prs_by_branch)
    if reason in ("merged-pr", "closed-pr"):
        return "remove", reason, pr
    return "keep", reason, pr


def decide_worktree(
    wt: WorktreeInfo,
    branch_ref: Optional[BranchRef],
    remote: str,
    protected_branches: set[str],
    prs_by_branch: dict[str, list[PrInfo]],
    is_ancestor: Callable[[str, str], bool],
) -> Decision:
    """Fail-closed safety decision for a single git worktree."""
    if wt.is_primary:
        return Decision("worktree", wt.path, wt.branch, "keep", "primary-worktree")
    if wt.is_current:
        return Decision("worktree", wt.path, wt.branch, "keep", "current-worktree")
    if wt.locked_reason is not None:
        return Decision("worktree", wt.path, wt.branch, "keep", "locked-worktree")
    if wt.branch is None:
        return Decision("worktree", wt.path, None, "keep", "detached-head")
    if not wt.exists:
        return Decision("worktree", wt.path, wt.branch, "keep", "missing-worktree-dir")
    if wt.probe_error:
        return Decision("worktree", wt.path, wt.branch, "keep", "status-check-failed")
    if wt.operation_in_progress:
        return Decision(
            "worktree",
            wt.path,
            wt.branch,
            "keep",
            f"operation-in-progress:{wt.operation_in_progress}",
        )
    if wt.dirty_staged_or_unstaged:
        return Decision("worktree", wt.path, wt.branch, "keep", "uncommitted-changes")
    if wt.dirty_untracked:
        return Decision("worktree", wt.path, wt.branch, "keep", "untracked-files")
    if wt.dirty_hidden:
        return Decision("worktree", wt.path, wt.branch, "keep", "hidden-changes")
    if branch_ref is None:
        return Decision("worktree", wt.path, wt.branch, "keep", "missing-branch-ref")
    if wt.head_sha is None or wt.head_sha.lower() != branch_ref.sha.lower():
        return Decision("worktree", wt.path, wt.branch, "keep", "head-mismatch")

    action, reason, pr = check_branch_safety(
        branch_ref,
        remote,
        protected_branches,
        prs_by_branch,
        is_ancestor,
    )
    return Decision("worktree", wt.path, wt.branch, action, reason, pr, expected_sha=branch_ref.sha)


def plan_cleanup(
    worktrees: list[WorktreeInfo],
    branches: dict[str, BranchRef],
    remote: str,
    protected_branches: set[str],
    prs_by_branch: dict[str, list[PrInfo]],
    is_ancestor: Callable[[str, str], bool],
) -> list[Decision]:
    """Compute cleanup decisions for every worktree and standalone local branch."""
    effective_protected = set(DEFAULT_PROTECTED_BRANCHES) | set(protected_branches)
    for wt in worktrees:
        if (wt.is_primary or wt.is_current) and wt.branch is not None:
            effective_protected.add(wt.branch)

    decisions: list[Decision] = []
    checked_out: set[str] = set()
    for wt in worktrees:
        if wt.branch is not None:
            checked_out.add(wt.branch)
        branch_ref = branches.get(wt.branch) if wt.branch is not None else None
        decisions.append(
            decide_worktree(
                wt,
                branch_ref,
                remote,
                effective_protected,
                prs_by_branch,
                is_ancestor,
            )
        )

    for name in sorted(branches):
        if name in checked_out:
            continue
        branch_ref = branches[name]
        action, reason, pr = check_branch_safety(
            branch_ref,
            remote,
            effective_protected,
            prs_by_branch,
            is_ancestor,
        )
        decisions.append(Decision("branch", name, name, action, reason, pr, expected_sha=branch_ref.sha))

    return decisions


def parse_github_slug(remote_url: str) -> Optional[str]:
    """Extract owner/name from a GitHub HTTPS or SSH remote URL."""
    url = remote_url.strip()
    patterns = (
        r"^https?://github\.com/([^/]+/[^/]+?)(?:\.git)?/?$",
        r"^ssh://[^@/]+@github\.com(?::\d+)?/([^/]+/[^/]+?)(?:\.git)?/?$",
        r"^[^@/]+@github\.com:([^/]+/[^/]+?)(?:\.git)?/?$",
    )
    for pattern in patterns:
        match = re.match(pattern, url)
        if match:
            return match.group(1)
    return None


def _run_cmd(
    args: list[str],
    cwd: Optional[str] = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _resolve_toplevel(path: str) -> Optional[str]:
    try:
        proc = _run_cmd(["git", "-C", path, "rev-parse", "--show-toplevel"])
    except OSError:
        return None
    if proc.returncode != 0:
        return None
    top = proc.stdout.strip()
    return os.path.realpath(top) if top else None


def _probe_worktree(wt: WorktreeInfo) -> WorktreeInfo:
    if wt.is_primary or wt.is_current or wt.locked_reason is not None or wt.branch is None:
        return wt
    if not os.path.isdir(wt.path):
        return replace(wt, exists=False)

    try:
        status_proc = _run_cmd(
            [
                "git",
                "-C",
                wt.path,
                "status",
                "--porcelain=v1",
                "-z",
                "--untracked-files=all",
                "--ignore-submodules=none",
            ]
        )
        if status_proc.returncode != 0:
            return replace(wt, probe_error=status_proc.stderr.strip() or "git status failed")

        ls_proc = _run_cmd(["git", "-C", wt.path, "ls-files", "-v", "-z"])
        if ls_proc.returncode != 0:
            return replace(wt, probe_error=ls_proc.stderr.strip() or "git ls-files failed")

        git_dir_proc = _run_cmd(["git", "-C", wt.path, "rev-parse", "--git-dir"])
        if git_dir_proc.returncode != 0:
            return replace(wt, probe_error=git_dir_proc.stderr.strip() or "git rev-parse failed")
    except OSError as exc:
        return replace(wt, probe_error=str(exc))

    dirty_staged_or_unstaged, dirty_untracked = parse_status_z(status_proc.stdout)
    dirty_hidden = parse_ls_files_v_z(ls_proc.stdout)

    git_dir_raw = git_dir_proc.stdout.strip()
    git_dir = git_dir_raw if os.path.isabs(git_dir_raw) else os.path.join(wt.path, git_dir_raw)
    op_in_progress: Optional[str] = None
    for marker in IN_PROGRESS_MARKERS:
        if os.path.exists(os.path.join(git_dir, marker)):
            op_in_progress = marker
            break

    return replace(
        wt,
        exists=True,
        dirty_staged_or_unstaged=dirty_staged_or_unstaged,
        dirty_untracked=dirty_untracked,
        dirty_hidden=dirty_hidden,
        operation_in_progress=op_in_progress,
    )


def _load_worktrees(repo_root: str) -> tuple[str, list[WorktreeInfo]]:
    proc = _run_cmd(["git", "-C", repo_root, "worktree", "list", "--porcelain", "-z"])
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "git worktree list failed")

    raw_first = ""
    for token in proc.stdout.split("\0"):
        if token.startswith("worktree "):
            raw_first = token[len("worktree ") :]
            break
    if not raw_first:
        raise RuntimeError("No worktrees returned by git worktree list")

    primary_root = os.path.realpath(raw_first)
    current_root = _resolve_toplevel(str(Path.cwd()))

    parsed = parse_worktrees(proc.stdout, raw_first, None)
    normalized: list[WorktreeInfo] = []
    for wt in parsed:
        real_wt = os.path.realpath(wt.path)
        wt_norm = replace(
            wt,
            is_primary=(real_wt == primary_root),
            is_current=(current_root is not None and real_wt == current_root),
        )
        normalized.append(_probe_worktree(wt_norm))
    return primary_root, normalized


def _load_branches(primary_root: str, remote: str) -> dict[str, BranchRef]:
    refs_proc = _run_cmd(
        [
            "git",
            "-C",
            primary_root,
            "for-each-ref",
            "--format=%(refname)%00%(objectname)",
            "refs/heads",
            "refs/remotes",
        ]
    )
    if refs_proc.returncode != 0:
        raise RuntimeError(refs_proc.stderr.strip() or "git for-each-ref failed")

    all_refs: dict[str, str] = {}
    for line in refs_proc.stdout.splitlines():
        if not line:
            continue
        parts = line.split("\0")
        if len(parts) == 2 and parts[0]:
            all_refs[parts[0]] = parts[1]

    heads_proc = _run_cmd(
        [
            "git",
            "-C",
            primary_root,
            "for-each-ref",
            "--format=%(refname)%00%(objectname)%00%(upstream)",
            "refs/heads",
        ]
    )
    if heads_proc.returncode != 0:
        raise RuntimeError(heads_proc.stderr.strip() or "git for-each-ref refs/heads failed")

    branches: dict[str, BranchRef] = {}
    prefix = "refs/heads/"
    for line in heads_proc.stdout.splitlines():
        if not line:
            continue
        parts = line.split("\0")
        if len(parts) != 3:
            continue
        full_name, sha, upstream = parts
        if not full_name.startswith(prefix):
            continue
        name = full_name[len(prefix) :]
        remote_sha = all_refs.get(f"refs/remotes/{remote}/{name}")
        upstream_ref = upstream or None
        upstream_sha = all_refs.get(upstream_ref) if upstream_ref else None
        branches[name] = BranchRef(
            name=name,
            sha=sha,
            remote_sha=remote_sha,
            upstream_ref=upstream_ref,
            upstream_sha=upstream_sha,
        )
    return branches


def _detect_remote_head(primary_root: str, remote: str) -> Optional[str]:
    proc = _run_cmd(["git", "-C", primary_root, "symbolic-ref", "--quiet", f"refs/remotes/{remote}/HEAD"])
    if proc.returncode != 0:
        return None
    ref = proc.stdout.strip()
    prefix = f"refs/remotes/{remote}/"
    if ref.startswith(prefix):
        return ref[len(prefix) :]
    return None


def _fetch_prs(primary_root: str, remote: str) -> dict[str, list[PrInfo]]:
    cmd = [
        "gh",
        "pr",
        "list",
        "--state",
        "all",
        "--limit",
        "1000",
        "--json",
        "number,state,headRefName,headRefOid,isCrossRepository,url",
    ]
    if remote != "origin":
        url_proc = _run_cmd(["git", "-C", primary_root, "remote", "get-url", remote])
        if url_proc.returncode != 0:
            raise RuntimeError(url_proc.stderr.strip() or f"Failed to read remote URL for {remote}")
        slug = parse_github_slug(url_proc.stdout)
        if not slug:
            raise RuntimeError(f"Could not extract GitHub owner/name from remote '{remote}' URL")
        cmd.extend(["--repo", slug])

    try:
        proc = _run_cmd(cmd, cwd=primary_root)
    except OSError as exc:
        raise RuntimeError(f"Failed to run gh: {exc}") from exc
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"gh pr list exited {proc.returncode}")
    return parse_prs(proc.stdout)


def _check_worktree_head(wt_path: str, expected_sha: Optional[str]) -> Optional[str]:
    if not expected_sha:
        return "worktree-head-check-failed: missing expected commit SHA"
    proc = _run_cmd(["git", "-C", wt_path, "rev-parse", "--verify", "HEAD"])
    if proc.returncode != 0:
        return f"worktree-head-check-failed: {proc.stderr.strip() or 'git rev-parse HEAD failed'}"
    current_sha = proc.stdout.strip()
    if current_sha.lower() != expected_sha.lower():
        return f"worktree-head-changed: expected {expected_sha}, got {current_sha}"
    return None


def _delete_branch(primary_root: str, branch: str, expected_sha: Optional[str]) -> Optional[str]:
    if not expected_sha:
        return "branch-delete-failed: missing expected commit SHA"
    proc = _run_cmd(["git", "-C", primary_root, "update-ref", "-d", f"refs/heads/{branch}", expected_sha])
    if proc.returncode != 0:
        return f"branch-delete-failed: {proc.stderr.strip() or 'branch delete failed'}"
    return None


def _apply_decisions(primary_root: str, decisions: list[Decision]) -> list[Decision]:
    updated: list[Decision] = []
    for decision in decisions:
        if decision.action != "remove":
            updated.append(decision)
            continue

        if decision.kind == "worktree":
            head_err = _check_worktree_head(decision.target, decision.expected_sha)
            if head_err is not None:
                updated.append(replace(decision, action="error", reason=head_err))
                continue
            wt_proc = _run_cmd(["git", "-C", primary_root, "worktree", "remove", decision.target])
            if wt_proc.returncode != 0:
                err = wt_proc.stderr.strip() or "worktree remove failed"
                updated.append(replace(decision, action="error", reason=f"worktree-remove-failed: {err}"))
                continue
            if decision.branch is None:
                updated.append(replace(decision, action="removed"))
                continue
            br_err = _delete_branch(primary_root, decision.branch, decision.expected_sha)
            if br_err is not None:
                updated.append(replace(decision, action="error", reason=br_err))
                continue
            updated.append(replace(decision, action="removed"))
        else:
            br_err = _delete_branch(primary_root, decision.target, decision.expected_sha)
            if br_err is not None:
                updated.append(replace(decision, action="error", reason=br_err))
                continue
            updated.append(replace(decision, action="removed"))
    return updated


def _build_summary(decisions: list[Decision]) -> dict[str, int]:
    return {
        "worktrees_total": sum(1 for d in decisions if d.kind == "worktree"),
        "branches_total": sum(1 for d in decisions if d.kind == "branch"),
        "remove": sum(1 for d in decisions if d.action == "remove"),
        "removed": sum(1 for d in decisions if d.action == "removed"),
        "keep": sum(1 for d in decisions if d.action == "keep"),
        "error": sum(1 for d in decisions if d.action == "error"),
    }


def _print_report(
    mode: str,
    primary_root: str,
    remote: str,
    protected_branches: set[str],
    decisions: list[Decision],
    as_json: bool,
) -> None:
    summary = _build_summary(decisions)
    if as_json:
        payload = {
            "mode": mode,
            "repo": primary_root,
            "remote": remote,
            "protected_branches": sorted(protected_branches),
            "decisions": [
                {
                    "kind": d.kind,
                    "target": d.target,
                    "branch": d.branch,
                    "action": d.action,
                    "reason": d.reason,
                    "pr": asdict(d.pr) if d.pr is not None else None,
                }
                for d in decisions
            ],
            "summary": summary,
        }
        print(json.dumps(payload, indent=2))
        return

    print(f"mode: {mode}")
    for d in decisions:
        pr_text = f" #{d.pr.number}" if d.pr is not None else ""
        branch_text = f" [{d.branch}]" if d.kind == "worktree" and d.branch else ""
        print(f"{d.action:<7} {d.kind:<8} {d.target}{branch_text}{pr_text} ({d.reason})")
    print(
        "summary: "
        f"worktrees={summary['worktrees_total']} "
        f"branches={summary['branches_total']} "
        f"remove={summary['remove']} "
        f"removed={summary['removed']} "
        f"keep={summary['keep']} "
        f"error={summary['error']}"
    )


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Remove git worktrees and local branches whose PRs are MERGED or CLOSED."
    )
    parser.add_argument("--repo", default=".", help="Repository path (default: current directory)")
    parser.add_argument("--remote", default="origin", help="Git remote name (default: origin)")
    parser.add_argument("--base", action="append", default=[], help="Extra protected base branch")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Print planned removals without deleting")
    mode.add_argument("--apply", action="store_true", help="Delete eligible worktrees and branches")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    repo_root = _resolve_toplevel(args.repo)
    if repo_root is None:
        print(f"Error: not a git repository: {args.repo}", file=sys.stderr)
        return 1

    try:
        primary_root, worktrees = _load_worktrees(repo_root)
        branches = _load_branches(primary_root, args.remote)
        prs_by_branch = _fetch_prs(primary_root, args.remote)
    except (RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    protected = set(DEFAULT_PROTECTED_BRANCHES) | set(args.base)
    remote_head = _detect_remote_head(primary_root, args.remote)
    if remote_head:
        protected.add(remote_head)
    for wt in worktrees:
        if (wt.is_primary or wt.is_current) and wt.branch is not None:
            protected.add(wt.branch)

    def is_ancestor(ancestor: str, descendant: str) -> bool:
        proc = _run_cmd(
            ["git", "-C", primary_root, "merge-base", "--is-ancestor", ancestor, descendant]
        )
        return proc.returncode == 0

    decisions = plan_cleanup(
        worktrees,
        branches,
        args.remote,
        protected,
        prs_by_branch,
        is_ancestor,
    )
    mode = "apply" if args.apply else "dry-run"
    if args.apply:
        decisions = _apply_decisions(primary_root, decisions)

    _print_report(mode, primary_root, args.remote, protected, decisions, args.json)
    return 1 if any(d.action == "error" for d in decisions) else 0


if __name__ == "__main__":
    raise SystemExit(main())
