"""Who can read a GitHub repository, asked before anything of a report goes there.

    read_visibility(["example-org/example-app"])  -> {"example-org/example-app": "PRIVATE"}

Python standard library only.
"""
from __future__ import annotations

import json
import subprocess
import sys


def read_visibility(repos, *, gh_bin="gh", timeout=10):
    """{OWNER/REPO: "PUBLIC", "PRIVATE", or "INTERNAL"}, from one call to GitHub. A repository GitHub does not tell about is
    not in it, with a warning on stderr. Never raises."""
    aliases = {f"r{i}": repo for i, repo in enumerate(dict.fromkeys(repos))}
    if not aliases:
        return {}
    data, why = _ask(aliases, gh_bin, timeout)
    found = {repo: node["visibility"] for alias, repo in aliases.items()
             if isinstance(node := data.get(alias), dict) and isinstance(node.get("visibility"), str)}
    unknown = [repo for repo in aliases.values() if repo not in found]
    if unknown:
        print(f"warning: GitHub does not say whether {', '.join(unknown)} is private: {why}", file=sys.stderr)
    return found


def is_private(visibility):
    """Whether only people with access can read the repository. A word GitHub adds later is not known to mean that."""
    return visibility in ("PRIVATE", "INTERNAL")


def _ask(aliases, gh_bin, timeout):
    """(the data of the answer, what gh said besides). gh exits 1 when one repository is not found, and still prints the
    others."""
    fields = ""
    for alias, repo in aliases.items():
        owner, _, name = repo.partition("/")
        fields += f"\n  {alias}: repository(owner: {json.dumps(owner)}, name: {json.dumps(name)}) {{ visibility }}"
    try:
        proc = subprocess.run([gh_bin, "api", "graphql", "-f", f"query=query {{{fields}\n}}"], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {}, f"gh did not answer in {timeout:.3g}s"
    except (OSError, ValueError) as e:
        return {}, f"cannot run gh: {e}"
    said = proc.stderr.strip().splitlines()
    why = said[-1] if said else f"gh exited {proc.returncode}"
    try:
        data = json.loads(proc.stdout)["data"]
    except (ValueError, TypeError, KeyError):
        return {}, why
    return data if isinstance(data, dict) else {}, why
