import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from issue_marks import mark  # noqa: E402


class IssueMarks(unittest.TestCase):
    def test_a_mark_is_a_hidden_line_with_the_automation_the_kind_and_the_subject(self):
        self.assertEqual(mark("some-bot", "suggestions", "example-org/example-app#3"),
                         "<!-- some-bot suggestions:example-org/example-app#3 -->")


if __name__ == "__main__":
    unittest.main()
