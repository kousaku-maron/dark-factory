"""precheck.py for a ledger whose issues were taken from GitHub: it reads no ticket, and which issues are still ones to
work on (`active`) stays as the test wrote it. Everything after that is the real precheck."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import notion_source  # noqa: E402
import precheck  # noqa: E402

notion_source.check_connection = lambda home, cfg: "Edited"
notion_source.take_in = lambda *args: ({}, [], [])

if __name__ == "__main__":
    sys.exit(precheck.main(sys.argv[1:]))
