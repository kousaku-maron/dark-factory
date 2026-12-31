#!/usr/bin/env python3
"""Checks the config by hand. It never finds work: only dark-factory starts that, through jobs.py.

    precheck.py [--home DIR]   (default: the current directory)

Exit codes: 1 the config is right; 2 usage; 10 it is not.
"""
import sys

import sticky_fingers


def main(argv):
    home, rest = sticky_fingers.home_arg(argv)
    if rest:
        print(__doc__.split("\n\n", 1)[1], file=sys.stderr)
        return 2
    try:
        cfg = sticky_fingers.load_config(home)
    except sticky_fingers.ConfigError as e:
        print(f"stopped (10 config): {e}", file=sys.stderr)
        return 10
    print(f"nothing to do: the config is right ({', '.join(cfg.repositories)}), and dark-factory starts the work")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
