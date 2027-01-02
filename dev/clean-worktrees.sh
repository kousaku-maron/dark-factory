#!/usr/bin/env bash
set -euo pipefail

# Safely removes git worktrees and local branches whose PRs are merged or
# closed. Runs in dry-run mode by default; pass --apply to perform removals.
#
#   ./dev/clean-worktrees.sh [--dry-run | --apply] [--repo <path>] [--remote <name>] [--gh-repo <owner/repo>] [--base <branch>]... [--limit <n>]

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
exec python3 "$SCRIPT_DIR/lib/clean_worktrees.py" "$@"
