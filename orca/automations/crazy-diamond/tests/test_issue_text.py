"""What the text of an issue about a suggestion may hold (scripts/issue_text.py), and what is done to it."""
import sys
import unittest

import test_crazy_diamond as base

sys.path.insert(0, base.SCRIPTS)
import issue_text  # noqa: E402
import record_fields  # noqa: E402

NOTION = "https://www.notion.so/0123456789abcdef0123456789abcdef"
# Written in parts, because dev/check-repo.sh looks for the same in this repository.
HOME, USERS, HUB = "/" + "home/", "/" + "Users/", "https://github" + ".com"
DIGITS = "a1B2" * 12


def compose(**sections):
    return issue_text.compose({"title": "題", "problem": "困る。", "done": "困らない。", **sections}, "issue")


class Forbidden(unittest.TestCase):
    def assert_found(self, text, *shown, report_url=None):
        [problem] = issue_text.forbidden(f"一行目\n{text}", report_url)
        self.assertTrue(problem.startswith("line 2: "), problem)
        for part in shown:
            self.assertIn(part, problem)
        return problem

    def assert_fine(self, *texts, report_url=None):
        for text in texts:
            with self.subTest(text):
                self.assertEqual(issue_text.forbidden(text, report_url), [])

    def test_the_folder_of_a_person(self):
        for path in (f"{HOME}bob/app/a.py", f"`{USERS}Bob.K/app`", f"は{HOME}bob", f"/mnt/c{USERS}bob/x", f"/c{USERS}bob",
                     "C:\\" + "Users\\bob\\x", "c:/" + "users/bob", "~/.claude/projects/" + "-home" + "-bob-work-app",
                     "-Users" + "-bob-work"):
            with self.subTest(path):
                self.assert_found(path, "the folder of a person", "bob" if "ob" in path and "Bob" not in path else "Bob.K")
        self.assert_fine("src/home/page.tsx", f"{HOME}<name>/app", f"{HOME}$USER", f"{USERS}{{user}}/x", "~/app",
                         f"src{USERS}list.tsx", "--no-home-page-x", "app-home-page-", "/ho" + "mes/bob")

    def test_a_token_is_named_by_its_first_characters_only(self):
        for token in ("ghp" + "_" + DIGITS[:36], "github" + "_pat_" + DIGITS[:30], "s" + "k-ant-" + DIGITS[:30],
                      "xoxb" + "-1234567890-abc", "AKI" + "A" + "ABCDEFGH12345678", "AIz" + "a" + DIGITS[:35], "glpat" + "-" + DIGITS[:20],
                      "npm" + "_" + DIGITS[:36], "ntn" + "_" + DIGITS[:40], "sk" + "_live_" + DIGITS[:24], "rk" + "_live_" + DIGITS[:24],
                      "eyJ" + "hbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0." + DIGITS[:30], "-----BEGIN " + "RSA PRIVATE KEY-----"):
            with self.subTest(token):
                problem = self.assert_found(f"`{token}` で動く", f"{token[:4]}...")
                self.assertNotIn(token[:12], problem)
        for text in (f"Authorization: Bearer {DIGITS[:24]}", f"NOTION_TOKEN={DIGITS[:20]}", f'"client_secret": "{DIGITS[:20]}"',
                     f"password = '{DIGITS[:16]}'", f"API_KEY: {DIGITS[:16]}", f"apiKey={DIGITS[:16]}"):
            with self.subTest(text):
                self.assertNotIn(DIGITS[:5], self.assert_found(text, f"{DIGITS[:4]}..."))
        self.assert_fine("token=$GITHUB_TOKEN_NUMBER_1", "password: <your-password-1234567>", "secret={{ secrets.KEY_NUMBER_1 }}",
                         "token = randomBytes(32).toString()", "password: 短い", "token=abc123", "Bearer <token>",
                         "secret: withoutanydigitsinit", "`MAX_TOKENS` は 4096", "a1b2c3d4e5f6a7b8c9d0a1b2c3d4e5f6a7b8c9d0")

    def test_a_url_of_another_place(self):
        for text, shown in (("https://example.com/a?b=c", "https://example.com;"),
                            ("[x](http://localhost:3000/a)", "http://localhost:3000;"),
                            (f"{HUB}@evil.example/x", "https://evil.example"),
                            (f"{HUB}.evil.example/x", ".evil.example"),
                            ("postgres://bob:pass@db.example/x", "postgres://db.example;"),
                            ("www.example.com/a", "www.example.com"),
                            ("[x](//evil.example/a)", "//evil.example"), ("[x]: //evil.example/a", "//evil.example"),
                            ("[x](https&#58;//evil.example)", "https://evil.example"),
                            ("[x](https:\\/\\/evil.example)", "https://evil.example"),
                            (f"{HUB}/o/r と https://example.com", "https://example.com"),
                            (NOTION, "https://www.notion.so")):
            with self.subTest(text):
                self.assertNotIn("pass", self.assert_found(text, "URL", shown))
        self.assert_found(f"{NOTION}/other", "https://www.notion.so", report_url=NOTION)
        self.assert_fine(f"{HUB}/o/r/pull/1", f"[#1]({HUB}/o/r/pull/1)", f"`{HUB}/o/r`、", "// a comment", "a//b", "[x](/docs/a.md)")
        self.assert_fine(f"[レポート]({NOTION})", report_url=NOTION)

    def test_each_place_is_told(self):
        found = issue_text.forbidden(f"{HOME}bob と www.example.com\n\n{HOME}ann と {HOME}eve")
        self.assertEqual([p.split(":")[0] for p in found], ["line 1", "line 1", "line 3", "line 3"])


class Compose(unittest.TestCase):
    def refused(self, *messages, **sections):
        with self.assertRaises(record_fields.TriageError) as caught:
            compose(**sections)
        for message in messages:
            self.assertIn(message, str(caught.exception))

    def test_the_sections_come_in_one_order(self):
        made = compose(out_of_scope="f", check="e", fix="d", done="c", place="b", problem=" a\0 ")
        self.assertEqual(made, {"title": "題", "body": "## 問題\n\na\n\n## 場所\n\nb\n\n## 直った状態\n\nc\n\n## 直し方の案\n\nd\n\n"
                                                      "## 確かめ方\n\ne\n\n## 範囲の外\n\nf"})

    def test_html_and_mentions_work_only_in_code(self):
        text = "<b>@bob</b> `<b>@bob` ``a ` @bob``\n\n```html\n<b>@bob\n```\n\n~~~~\n~~~\n@bob\n~~~~\n@bob \\`@bob`"
        self.assertIn("<_b>@_bob<_/b> `<b>@bob` ``a ` @bob``\n\n```html\n<b>@bob\n```\n\n~~~~\n~~~\n@bob\n~~~~\n@_bob \\`@_bob`",
                      compose(problem=text)["body"].replace("\u200b", "_"))

    def test_a_text_that_breaks_the_sections_is_refused(self):
        for text, line in (("# a", 1), ("a\n## b", 2), ("a\n##", 2), ("a\n===", 2), ("a\n---", 2), ("```\n# a\n```\n# b", 4)):
            with self.subTest(text):
                self.refused(f"issue.fix: line {line}: a heading of level 1 or 2", fix=text)
        self.refused("issue.fix: line 2: the block of code that begins here does not end", fix="a\n```\nb")
        compose(fix="### a\n\n#1 と #a\n\n---\n\n```\n# a\nb\n---\n```\n- b")

    def test_the_lengths(self):
        self.refused("issue: the body has 2020 characters, and the limit is 2000; aim for 1000", problem="あ" * 2000, done="い")
        compose(problem="あ" * 1980, done="い")
        self.refused("issue.title: at most 110 characters, got 111", title="あ" * 111)
        self.refused("issue.title: must be one line", title="a\nb")
        self.refused("issue.fix: must be a non-empty string", "issue.check: line 1: the folder of a person", fix=None,
                     check=f"cd {HOME}bob")
        self.refused("issue.title: line 1: a URL", title="www.example.com が開かない")


if __name__ == "__main__":
    unittest.main()
