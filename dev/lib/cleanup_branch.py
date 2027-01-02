"""Safely delete a local git branch only at its expected commit and when unused."""
from __future__ import annotations

import os
import subprocess
from typing import Callable, Iterable, Optional, Protocol

RunCmd = Callable[[list[str]], subprocess.CompletedProcess[str]]

_IN_PROGRESS_HEAD_FILES = (
    ("rebase-merge/head-name", True),
    ("rebase-apply/head-name", True),
    ("BISECT_START", False),
)


class _WorktreeLike(Protocol):
    path: str
    branch: Optional[str]


def _check_branch_in_use(
    primary_root: str,
    branch: str,
    run_cmd: RunCmd,
    parse_worktrees: Callable[[str, str, Optional[str]], Iterable[_WorktreeLike]],
) -> Optional[str]:
    proc = run_cmd(["git", "-C", primary_root, "worktree", "list", "--porcelain", "-z"])
    if proc.returncode != 0:
        return f"branch-delete-failed: {proc.stderr.strip() or 'git worktree list failed'}"

    target_ref = f"refs/heads/{branch}"
    for wt in parse_worktrees(proc.stdout, primary_root, None):
        if wt.branch == branch:
            return f"branch-delete-failed: branch '{branch}' is used by worktree at '{wt.path}'"
        if not os.path.isdir(wt.path):
            continue
        for rel_path, expects_full_ref in _IN_PROGRESS_HEAD_FILES:
            gp = run_cmd(["git", "-C", wt.path, "rev-parse", "--git-path", rel_path])
            if gp.returncode != 0:
                return f"branch-delete-failed: {gp.stderr.strip() or 'git rev-parse --git-path failed'}"
            head_file = gp.stdout.strip()
            if not head_file:
                continue
            if not os.path.isabs(head_file):
                head_file = os.path.join(wt.path, head_file)
            if not os.path.isfile(head_file):
                continue
            try:
                with open(head_file, encoding="utf-8", errors="replace") as fh:
                    recorded = fh.read().strip()
            except OSError as exc:
                return f"branch-delete-failed: {exc}"
            expected = target_ref if expects_full_ref else branch
            if recorded == expected:
                return f"branch-delete-failed: branch '{branch}' is used by worktree at '{wt.path}'"
    return None


def _remove_branch_config(primary_root: str, branch: str, run_cmd: RunCmd) -> Optional[str]:
    proc = run_cmd(["git", "-C", primary_root, "config", "--local", "--list", "--name-only", "-z"])
    if proc.returncode != 0:
        return f"branch-config-delete-failed: {proc.stderr.strip() or 'git config list failed'}"

    target_section = f"branch.{branch}"
    has_section = any(
        "." in key and key.rsplit(".", 1)[0] == target_section
        for key in proc.stdout.split("\0")
        if key
    )
    if not has_section:
        return None

    rm = run_cmd(["git", "-C", primary_root, "config", "--local", "--remove-section", target_section])
    if rm.returncode != 0:
        return f"branch-config-delete-failed: {rm.stderr.strip() or 'git config remove-section failed'}"
    return None


def delete_branch_at_sha(
    primary_root: str,
    branch: str,
    expected_sha: Optional[str],
    run_cmd: RunCmd,
    parse_worktrees: Callable[[str, str, Optional[str]], Iterable[_WorktreeLike]],
) -> Optional[str]:
    """Delete refs/heads/<branch> at expected_sha if unused, then remove branch.<branch> config."""
    if not expected_sha:
        return "branch-delete-failed: missing expected commit SHA"
    in_use_err = _check_branch_in_use(primary_root, branch, run_cmd, parse_worktrees)
    if in_use_err is not None:
        return in_use_err
    proc = run_cmd(["git", "-C", primary_root, "update-ref", "-d", f"refs/heads/{branch}", expected_sha])
    if proc.returncode != 0:
        return f"branch-delete-failed: {proc.stderr.strip() or 'branch delete failed'}"
    return _remove_branch_config(primary_root, branch, run_cmd)
