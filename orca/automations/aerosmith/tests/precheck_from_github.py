"""precheck.py that takes in no issue, and leaves which ones are still to be worked on (`active`) as the test wrote it.
Everything after that is the real precheck. test_issue_source.py runs the whole one."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import issue_source  # noqa: E402
import precheck  # noqa: E402

issue_source.take_in = lambda *args: []

if __name__ == "__main__":
    sys.exit(precheck.main(sys.argv[1:]))
