"""The options and the output that the scripts of crazy-diamond share. Python standard library only."""
from __future__ import annotations

import json
import os
import re
import sys

import crazy_diamond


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


def usage_exit(message):
    print(message, file=sys.stderr)
    return 2


def emit(data):
    print(json.dumps(data, ensure_ascii=False))
    return 0


def parse_flag_values(args, allowed_flags, usage):
    """Parses --flag value pairs strictly without unknown or duplicate flags."""
    values = {}
    i = 0
    while i < len(args):
        flag = args[i]
        if flag not in allowed_flags:
            raise ValueError(f"unknown or unexpected argument: {flag}\n{usage}")
        if flag in values:
            raise ValueError(f"duplicate flag: {flag}\n{usage}")
        if i + 1 >= len(args):
            raise ValueError(f"{flag} needs a value\n{usage}")
        values[flag] = args[i + 1]
        i += 2
    return values


def parse_required_flags(args, required, optional, usage):
    opts = parse_flag_values(args, (*required, *optional), usage)
    missing = [flag for flag in required if flag not in opts]
    if missing:
        raise ValueError(f"missing required flag(s): {', '.join(missing)}\n{usage}")
    return opts


def parse_repo_flag(raw):
    if not re.fullmatch(crazy_diamond.REPO_RE, raw):
        raise ValueError(f"--repo must be OWNER/REPO, got {raw!r}")
    return raw


def parse_sha_flag(opts, flag):
    sha = opts[flag].strip()
    if re.fullmatch(r"[0-9a-fA-F]{0,39}", sha):
        raise ValueError(f"{flag} needs all 40 digits of the commit; nothing was changed. "
                         "`gh api repos/<OWNER/REPO>/commits/<short sha> --jq .sha` prints them")
    return sha


def parse_number_flag(opts, flag):
    if not re.fullmatch(r"[0-9]+", opts[flag]) or int(opts[flag]) < 1:
        raise ValueError(f"{flag} must be a positive integer, got {opts[flag]!r}")
    return int(opts[flag])
