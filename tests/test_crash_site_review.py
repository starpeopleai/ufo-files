import tempfile
import unittest
from pathlib import Path

from scripts.build_catalog import clean_space
from scripts.crash_site_review import find_mentions, locate_passages, write_review


class CrashSiteReviewTests(unittest.TestCase):
    def test_location_in_followup_and_later_uncertainty(self):
        segments = ["A UFO crashed in 1936.", "Do we know anything else?", "Where was the crash?",
                    "In a Schwarzwald forest.", "And that's the Black Forest?", "Yes.",
                    *(["Another detail."] * 10), "Are you sure of a crash in the Black Forest?",
                    "I feel no conviction."]
        records = find_mentions(segments)
        answer = next(r for r in records if r["segment"] == 2)
        self.assertEqual(answer["places"], ["Schwarzwald", "Black Forest"])
        self.assertEqual(answer["precision"], "Regional wording")
        self.assertIn("no conviction", records[-1]["passage"])

    def test_unlisted_location_and_unrelated_crash(self):
        self.assertEqual(find_mentions(["The stock market crashed in London."]), [])
        self.assertEqual(find_mentions(["A UFO was reported."] + ["Other subject."]*10 +
                                       ["A bus crashed near Durham."]), [])
        record, = find_mentions(["A flying saucer allegedly crashed near Arroyo Verde."])
        self.assertEqual(record["places"], ["Arroyo Verde"])
        self.assertIn("allegedly", record["passage"])
        named, = find_mentions(["Witnesses discuss the Arroyo Verde UFO crash."])
        self.assertEqual(named["places"], ["Arroyo Verde"])

    def test_review_links_use_actual_transcript_lines_and_escape_excerpts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root/"case.tsv"
            path.write_text("start\tend\ttext\ninvalid\n1\t2\t[]\n4423000\t4424000\tA UFO crashed near Baden. <script>\n")
            records = find_mentions(["A UFO crashed near Baden. <script>"])
            locate_passages(records, path, None, clean_space)
            record, = records
            self.assertEqual((record["line"], record["locator"]), (4, "1:13:43"))
            record.update(source="Series", title="Episode", path="Series/a #.tsv")
            rows = [record.copy() for _ in range(101)]
            write_review(root, rows, "org/corpus", "abc")
            self.assertTrue((root/"page-2.html").exists())
            html = (root/"index.html").read_text()
            self.assertIn("Series/a%20%23.tsv#L4", html)
            self.assertIn("&lt;script&gt;", html)
            self.assertNotIn("<script>", html)
            write_review(root, [], None, None)
            self.assertFalse((root/"page-2.html").exists())
            self.assertIn("0 passages", (root/"index.html").read_text())
