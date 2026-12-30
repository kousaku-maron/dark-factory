import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from issue_marks import is_marked, mark  # noqa: E402


class IssueMarks(unittest.TestCase):
    def test_a_mark_is_a_hidden_line_with_the_automation_the_kind_and_the_subject(self):
        self.assertEqual(mark("some-bot", "suggestions", "example-org/example-app#3"),
                         "<!-- some-bot suggestions:example-org/example-app#3 -->")

    def test_a_body_that_starts_with_a_mark_of_any_automation_is_marked(self):
        for automation in ("some-bot", "other2"):
            for rest in ("", "\nText.", "\r\nText.", " Text."):
                with self.subTest(automation=automation, rest=rest):
                    self.assertTrue(is_marked(mark(automation, "suggestions", "example-org/example-app#3") + rest))

    def test_any_other_body_is_not_marked(self):
        line = mark("some-bot", "suggestions", "example-org/example-app#3")
        for body in (None, "", "Text.", f"Text.\n{line}", f"> {line}", "<!-- Describe the bug -->\nText.",
                     "<!-- please describe: what happened -->", "<!-- some-bot suggestions:open\nend -->"):
            with self.subTest(body):
                self.assertFalse(is_marked(body))


if __name__ == "__main__":
    unittest.main()
