"""Runs a Python script so that its exit code tells a crash from an exit 1 of its own. For crash-notice.sh.

    run_script.py <trace file> <script> [<argument>...]

It ends as the script does, with two changes. Where the script itself ends with 1, it exits with ENDED_WITH_1. An exception
that nobody caught goes to the trace file too, with its type on the first line. Any other end, such as a 1 or a 2 of Python
itself, is a crash, also one of this file. It imports nothing of orca/lib. Python standard library only.
"""
import sys

sys.path.pop(0)  # orca/lib, which python3 puts there: the script gets its own folder instead

import os  # noqa: E402
import runpy  # noqa: E402
import traceback  # noqa: E402

ENDED_WITH_1 = 100


def main(trace, script, *args):
    sys.argv = [script, *args]
    sys.path.insert(0, os.path.dirname(os.path.abspath(script)))
    try:
        runpy.run_path(script, run_name="__main__")
    except SystemExit as e:
        if e.code is None or isinstance(e.code, int):
            sys.exit(ENDED_WITH_1 if e.code == 1 else e.code)
        print(e.code, file=sys.stderr)
        sys.exit(ENDED_WITH_1)
    except Exception as e:
        os.makedirs(os.path.dirname(trace), exist_ok=True)
        with open(trace, "w", encoding="utf-8", errors="backslashreplace") as f:
            f.write(f"{type(e).__name__}\n")
            traceback.print_exc(file=f)
        raise


if __name__ == "__main__":
    main(*sys.argv[1:])
