"""The command line that station_jobs.py gives a station, with and without what it gave up on."""
import contextlib
import io
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import station_jobs  # noqa: E402

GONE = station_jobs.Stuck("example-bot.stuck/example-org/example-app/issue-5",
                          {"repository": "example-org/example-app", "issue": 5}, "stopped//", "a reason")


def run(*args, scanned=(1, []), retry=None):
    """(exit code, stdout, stderr)"""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = station_jobs.main(list(args), "the usage", lambda argv: ("home", argv), lambda home, look: scanned, None, retry)
    return code, out.getvalue(), err.getvalue()


class CommandLine(unittest.TestCase):
    def test_a_station_that_gives_nothing_up_prints_no_stuck_and_has_no_retry(self):
        self.assertEqual(run("scan"), (0, '{"max_workers": 1, "jobs": []}\n', ""))
        self.assertEqual(run("retry", GONE.id), (2, "", "the usage\n"))

    def test_stuck_is_printed_also_when_it_is_empty(self):
        self.assertEqual(json.loads(run("scan", scanned=(1, [], [GONE]))[1])["stuck"], [
            {"id": GONE.id, "subject": GONE.subject, "version": "stopped//", "reason": "a reason"}])
        self.assertEqual(json.loads(run("scan", scanned=(1, [], []))[1])["stuck"], [])

    def test_retry_gets_the_id_and_a_refusal_exits_3(self):
        asked = []
        self.assertEqual(run("retry", GONE.id, retry=lambda *args: asked.append(args)), (0, "", ""))
        self.assertEqual(asked, [("home", GONE.id)])

        def refuse(home, wanted):
            raise station_jobs.Refused("it is gone")

        code, out, err = run("retry", GONE.id, retry=refuse)
        self.assertEqual((code, out), (3, ""))
        self.assertIn("it is gone", err)


if __name__ == "__main__":
    unittest.main()
