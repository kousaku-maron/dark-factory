"""Worktree safety helpers for ignored entries and nested registered worktrees."""
from __future__ import annotations

import os


def parse_status_z(output: str) -> tuple[bool, bool, bool]:
    """Return (dirty_staged_or_unstaged, dirty_untracked, dirty_ignored) from porcelain -z status."""
    tokens = output.split("\0")
    dirty_staged_or_unstaged = False
    dirty_untracked = False
    dirty_ignored = False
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
        elif xy == "!!":
            dirty_ignored = True
            idx += 1
        elif "R" in xy or "C" in xy:
            dirty_staged_or_unstaged = True
            idx += 2
        else:
            dirty_staged_or_unstaged = True
            idx += 1
    return dirty_staged_or_unstaged, dirty_untracked, dirty_ignored


def is_nested_under(parent_real: str, child_real: str) -> bool:
    """Return True when child_real is strictly inside parent_real."""
    if child_real == parent_real:
        return False
    try:
        return os.path.commonpath([parent_real, child_real]) == parent_real
    except ValueError:
        return False


def find_nested_worktree_indices(real_paths: list[str]) -> set[int]:
    """Return indices of worktrees that contain another registered worktree."""
    nested: set[int] = set()
    for i, parent in enumerate(real_paths):
        for j, child in enumerate(real_paths):
            if i != j and is_nested_under(parent, child):
                nested.add(i)
                break
    return nested
