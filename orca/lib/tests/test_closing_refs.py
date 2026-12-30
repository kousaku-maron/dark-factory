import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from closing_refs import closing_refs, part_refs  # noqa: E402


class ClosingRefs(unittest.TestCase):
    def test_closing_keywords_in_a_body(self):
        body = "Closes #3, fixes other/repo#4 and resolves https://github.com/o/r/issues/5. Mentions #6."
        self.assertEqual(closing_refs("o/r", body), ["o/r#3", "other/repo#4", "o/r#5"])

    def test_no_body_closes_nothing(self):
        self.assertEqual((closing_refs("o/r", None), closing_refs("o/r", "Part of #3")), ([], []))

    def test_a_keyword_in_code_or_an_html_comment_does_not_count(self):
        for hidden in ("```\nCloses #3\n```", "~~~ text\r\nCloses #3\r\n~~~", "````\n```\nCloses #3\n````",
                       "say `Closes #3`", "say ``a ` Closes #3``", "<!-- Closes #3 -->", "<!--\nCloses #3\n-->",
                       "```\nCloses #3", "<!-- Closes #3"):
            with self.subTest(hidden):
                self.assertEqual(closing_refs("o/r", f"Closes #1\n\n{hidden}"), ["o/r#1"])

    def test_a_keyword_after_code_or_an_html_comment_counts(self):
        for before in ("```\ncode\n```\n", "a `b` c\n", "<!-- note -->\n", "```\r\ncode\r\n```\r\n",
                       "Press the ` key.\n\n"):
            with self.subTest(before):
                self.assertEqual(closing_refs("o/r", f"{before}Closes #1\n\nSee `x`."), ["o/r#1"])

    def test_code_between_a_keyword_and_a_number_keeps_them_apart(self):
        self.assertEqual(closing_refs("o/r", "Closes `the dialog` #3"), [])

    def test_a_number_that_no_issue_has_is_no_reference(self):
        self.assertEqual(closing_refs("o/r", f"Closes #{'1' * 5000}, closes https://github.com/o/r/issues/{'1' * 5000}, "
                                             "closes #3"), ["o/r#3"])


class PartRefs(unittest.TestCase):
    def test_the_issues_a_body_is_a_part_of(self):
        body = "Part of #3, part of: other/repo#4\nPART OF https://github.com/o/r/issues/5. Closes #6, mentions #7."
        self.assertEqual(part_refs("o/r", body), ["o/r#3", "other/repo#4", "o/r#5"])

    def test_other_words_and_no_body_name_nothing(self):
        for body in (None, "", "Closes #3", "A counterpart of #3", "Part of the work on #3", "Part #3", f"Part of #{'1' * 5000}"):
            with self.subTest(body):
                self.assertEqual(part_refs("o/r", body), [])

    def test_the_words_count_with_markup_and_wherever_they_are(self):
        for body in ("**Part of** #3", "**Part of:** #3", "Part of [#3](https://example.com)", "Part of issue #3",
                     "```x``` was renamed.\n\nPart of #3", "Handle &lt;!-- here.\n\nPart of #3",
                     r"Use \` here. Part of #3. And \` there.", "Part of\r\n#3", "```\nPart of #3\n```"):
            with self.subTest(body):
                self.assertEqual(part_refs("o/r", body), ["o/r#3"])


if __name__ == "__main__":
    unittest.main()
