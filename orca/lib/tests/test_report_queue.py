"""Tests for orca/lib/report_queue.py."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import report_queue as queue  # noqa: E402

REPO = "example-org/example-app"
SHA1, SHA2, PAGE = "a" * 40, "b" * 40, "c" * 32
KEY1, KEY2 = queue.key_of(REPO, 7, SHA1), queue.key_of(REPO, 7, SHA2)


def added(*keys, reports=None):
    reports = reports or {}
    for key in keys:
        reports = queue.add(reports, key)
    return reports


class ReportQueueTest(unittest.TestCase):
    def test_a_key_names_the_commit_in_lowercase(self):
        key = queue.key_of("example-org/a.b-c_d", 12, "ABCDEF0")
        self.assertEqual(key, "example-org/a.b-c_d#12@abcdef0")
        self.assertEqual(queue.split_key(key), ("example-org/a.b-c_d", 12, "abcdef0"))

    def test_a_sent_report_is_due_no_more_and_has_a_link(self):
        reports = added(KEY1)
        self.assertEqual((queue.waiting(reports), queue.link_of(reports, KEY1)), ([KEY1], None))
        reports = queue.sent(reports, KEY1, reports[KEY1]["due"], PAGE, "digest", "2026-12-28T10:00:00+00:00")
        self.assertEqual(reports, {KEY1: {"due": None, "page": PAGE, "digest": "digest", "error": None, "unlinked": True,
                                          "tried_at": "2026-12-28T10:00:00+00:00"}})
        self.assertEqual((queue.waiting(reports), queue.link_of(reports, KEY1)), ([], f"https://app.notion.com/p/{PAGE}"))
        self.assertIsNone(queue.link_of(reports, KEY2))

    def test_what_became_due_while_the_page_was_on_its_way_stays_due(self):
        before = added(KEY1)
        due = before[KEY1]["due"]
        reports = queue.add(before, KEY1)
        self.assertNotEqual(reports[KEY1]["due"], due)
        sent = queue.sent(reports, KEY1, due, PAGE, "digest", "2026-12-28T10:00:00+00:00")
        self.assertEqual((sent[KEY1]["due"], sent[KEY1]["page"]), (reports[KEY1]["due"], PAGE))
        self.assertEqual(queue.dropped(reports, KEY1, due), reports)
        self.assertEqual(queue.dropped(reports, KEY1, reports[KEY1]["due"]), {})

    def test_a_failed_report_stays_due_and_its_page_is_written_again_whatever_its_text(self):
        reports = added(KEY1)
        reports = queue.add(queue.sent(reports, KEY1, reports[KEY1]["due"], PAGE, "digest", "2026-12-28T10:00:00+00:00"), KEY1)
        self.assertEqual((reports[KEY1]["page"], reports[KEY1]["digest"]), (PAGE, "digest"))
        failed = queue.failed(reports, KEY1, "boom", "2026-12-28T10:01:00+00:00")
        self.assertEqual(failed[KEY1], {"due": reports[KEY1]["due"], "page": PAGE, "digest": None, "error": "boom", "unlinked": True,
                                        "tried_at": "2026-12-28T10:01:00+00:00"})

    def test_never_tried_comes_first_then_the_longest_ago(self):
        a, b, c, d = (queue.key_of(REPO, n, SHA1) for n in range(1, 5))
        reports = added(a, b, c, d)
        reports = queue.failed(reports, a, "e", "2026-12-28T10:02:00+00:00")
        reports = queue.failed(reports, b, "e", "2026-12-28T10:01:00+00:00")
        self.assertEqual(queue.waiting(reports), [c, d, b, a])

    def test_a_write_without_a_known_end_is_ready_again_after_ten_minutes_and_one_that_was_done_at_once(self):
        a, b, c, d = (queue.key_of(REPO, n, SHA1) for n in range(1, 5))
        tried = "2026-12-28T10:00:00+00:00"
        reports = added(a, b, c, d)
        for key, at in ((b, "2026-12-28T09:00:00+00:00"), (d, tried)):
            reports = queue.add(queue.sent(reports, key, reports[key]["due"], PAGE, "digest", at), key)
        for ended in (lambda r, key: queue.tried(r, key, tried), lambda r, key: queue.failed(r, key, "boom", tried)):
            after = ended(ended(reports, a), b)  # b has a page, a has none
            self.assertEqual(queue.waiting(after), [c, a, b, d])
            for now, ready in ((tried, [c, d]), ("2026-12-28T10:09:59+00:00", [c, d]),
                               ("2026-12-28T10:10:00+00:00", [c, a, b, d]),
                               ("2026-12-28T09:00:00+00:00", [c, a, b, d])):  # the clock was wrong before
                with self.subTest(now=now):
                    self.assertEqual(queue.ready(after, now), ready)
                    self.assertEqual({key: queue.waits_until(after, key, now) for key in (a, b, c, d)}, {
                        **dict.fromkeys((a, b), None if a in ready else "2026-12-28T10:10:00+00:00"), c: None, d: None})

    def test_a_page_is_new_for_ten_minutes_after_it_was_written(self):
        reports = added(KEY1, KEY2)
        reports = queue.sent(reports, KEY1, reports[KEY1]["due"], PAGE, "digest", "2026-12-28T10:00:00+00:00")
        for now, page in (("2026-12-28T10:09:59+00:00", PAGE), ("2026-12-28T10:10:00+00:00", None)):
            self.assertEqual((queue.new_page(reports, KEY1, now), queue.new_page(reports, KEY2, now)), (page, None))

    def test_a_page_is_unlinked_until_linked_is_told_of_it_and_another_page_is_so_again(self):
        def sent(reports, page):
            return queue.sent(reports, KEY1, None, page, "digest", "2026-12-28T10:00:00+00:00")

        reports = added(KEY1, KEY2)
        self.assertEqual(queue.unlinked(reports), {})
        reports = sent(reports, PAGE)
        self.assertEqual(queue.unlinked(reports), {KEY1: PAGE})
        self.assertEqual(queue.unlinked(sent(queue.add(reports, KEY1), PAGE)), {KEY1: PAGE})  # a new text on it
        linked = queue.linked(reports, {KEY1: PAGE, "gone#1@abc": PAGE})
        self.assertEqual((queue.unlinked(linked), linked.keys()), ({}, reports.keys()))
        self.assertEqual(queue.unlinked(sent(queue.add(linked, KEY1), PAGE)), {})
        other = sent(reports, "d" * 32)
        self.assertEqual(queue.unlinked(queue.linked(other, {KEY1: PAGE})), {KEY1: "d" * 32})  # made while a run linked

    def test_the_keys_of_a_pr_are_of_that_number_and_repository_only(self):
        reports = added(KEY1, queue.key_of(REPO, 70, SHA1), KEY2, queue.key_of("example-org/example-lib", 7, SHA1))
        self.assertEqual(queue.of_pr(reports, REPO, 7), [KEY1, KEY2])
        self.assertEqual(queue.of_pr(reports, REPO, 8), [])

    def test_nothing_changes_the_dict_it_is_given_or_brings_back_a_report_that_is_gone(self):
        reports = added(KEY1)
        before, due = json.dumps(reports), reports[KEY1]["due"]
        for change in (lambda r, key: queue.add(r, key), lambda r, key: queue.sent(r, key, due, PAGE, "d", "t"),
                       lambda r, key: queue.failed(r, key, "e", "t"), lambda r, key: queue.tried(r, key, "t"), lambda r, key: queue.dropped(r, key, due),
                       lambda r, key: queue.linked(r, {key: None})):
            change(reports, KEY1)
            self.assertEqual(json.dumps(reports), before)
        self.assertEqual(queue.sent({}, KEY1, due, PAGE, "d", "t"), {})
        self.assertEqual(queue.failed({}, KEY1, "e", "t"), {})
        self.assertEqual(queue.dropped({}, KEY1, due), {})


if __name__ == "__main__":
    unittest.main()
