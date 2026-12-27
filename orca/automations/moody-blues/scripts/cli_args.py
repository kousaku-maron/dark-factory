"""The options the scripts of moody-blues share. Python standard library only."""
from __future__ import annotations

import os
import sys


def home_arg(argv):
    """Splits --home DIR out of argv; returns (home, rest)."""
    home, rest, it = os.getcwd(), [], iter(argv)
    for a in it:
        if a == "--home":
            home = next(it, None)
            if not home:
                raise SystemExit(usage_exit("--home needs a directory"))
        else:
            rest.append(a)
    return os.path.abspath(home), rest


def agent_arg(argv):
    """Splits --agent ID out of argv; returns (agent, rest)."""
    agent, rest, it = None, [], iter(argv)
    for a in it:
        if a == "--agent":
            val = next(it, None)
            if val is None:
                raise SystemExit(usage_exit("--agent needs an ID"))
            agent = val
        else:
            rest.append(a)
    return agent, rest


def skills_home_arg(argv):
    """Splits --skills-home DIR out of argv; returns (skills_home, rest)."""
    skills_home, rest, it = None, [], iter(argv)
    for a in it:
        if a == "--skills-home":
            val = next(it, None)
            if not val:
                raise SystemExit(usage_exit("--skills-home needs a directory"))
            skills_home = val
        else:
            rest.append(a)
    return skills_home, rest


def dry_run_arg(argv):
    """Splits --dry-run out of argv; returns (dry_run, rest)."""
    dry_run, rest = False, []
    for a in argv:
        if a == "--dry-run":
            dry_run = True
        else:
            rest.append(a)
    return dry_run, rest


def usage_exit(message):
    print(message, file=sys.stderr)
    return 2
