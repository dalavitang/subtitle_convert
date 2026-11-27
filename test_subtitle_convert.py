import csv
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import subtitle_convert as subtitles


SCRIPT = Path(subtitles.__file__).resolve()


class ConversionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def put(self, name, text):
        (self.directory / name).write_text(text, encoding="utf-8-sig")

    def get(self, name):
        return (self.directory / name).read_text(encoding="utf-8-sig")

    def rows(self, name):
        with (self.directory / name).open(encoding="utf-8-sig", newline="") as f:
            return list(csv.reader(f, quotechar="\\"))

    def cli(self, *args, code=0, answers=""):
        result = subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.directory,
                                input=answers, capture_output=True, text=True)
        self.assertEqual(result.returncode, code, (args, result.stdout, result.stderr))
        return result

    def test_documented_markdown_round_trip(self):
        original = ("1\n00:00:01,123 --> 00:00:02,456\nYes | 是\nSecond line\n\n"
                    "2\n00:01:01,007 --> 00:01:02,999\nAgain\n\n")
        self.put("subs.srt", original)
        self.cli("subs.srt", "table.md", "-c")
        self.cli("table.md", "subs.srt", "-c")
        self.assertEqual(self.get("subs.srt"), original)

    def test_all_format_pairs(self):
        avid = ("@ This file written with the Avid Caption plugin, version 1\n\n<begin subtitles>\n"
                "00:00:01:00 00:00:02:05\nYes | 是\nHello, world\n\n<end subtitles>\n")
        pr = "00:00:01:00 - 00:00:02:05\nYes | 是\nHello, world\n\n"
        srt = "1\n00:00:01,000 --> 00:00:02,200\nYes | 是\nHello, world\n\n"
        md_row = "| 00:00:01:00 | 00:00:02:05 | Yes \\| 是 | Hello, world |\n"
        inputs = {"avid": ("avid.txt", avid), "pr": ("premiere.txt", pr), "srt": ("subs.srt", srt),
                  "csv": ("subs.csv", '00:00:01:00,00:00:02:05,Yes | 是,"Hello, world"\n'),
                  "md": ("subs.md", "# Subtitles\n\n" + md_row)}
        for fmt, (name, contents) in inputs.items():
            with self.subTest(input_format=fmt):
                self.put(name, contents)
                base = f"from_{fmt}"
                self.cli(name, "-if", fmt, "-o", base, "-r", "25", "-of", "avid", "-of", "pr",
                         "-of", "srt", "-of", "csv", "-of", "md")
                self.assertEqual(self.get(base + "_avid.txt"), avid)
                self.assertEqual(self.get(base + "_pr.txt"), pr)
                self.assertEqual(self.get(base + ".srt"), srt)
                self.assertEqual(self.get(base + ".md"), f"# {base}\n\n" + md_row)
                self.assertEqual(self.rows(base + ".csv"), [["00:00:01:00", "00:00:02:05", "Yes | 是", "Hello, world"]])

    def test_source_collisions_are_rejected_before_any_output(self):
        self.put("cut.txt", "<begin subtitles>\n00:00:00:00 00:00:01:00\nHello\n\n<end subtitles>\n")
        original = (self.directory / "cut.txt").read_bytes()
        self.cli("cut.txt", "-if", "avid", "-of", "md", "-of", "pr", code=2)
        self.assertFalse((self.directory / "cut.md").exists())
        for alias, link in [("hard.txt", os.link), ("soft.txt", os.symlink)]:
            link(self.directory / "cut.txt", self.directory / alias)
            self.cli("cut.txt", alias, "-if", "avid", "-of", "pr", code=2)
        self.assertEqual((self.directory / "cut.txt").read_bytes(), original)

    def test_output_collision_and_late_conversion_error_preserve_destinations(self):
        self.put("input.csv", "00:00:00:00,00:00:01:00,Text\n")
        self.put("out.srt", "previous output")
        os.link(self.directory / "out.srt", self.directory / "out.md")
        self.cli("input.csv", "-o", "out", "-of", "md", "-of", "srt", code=2)
        self.assertEqual(self.get("out.srt"), "previous output")
        self.put("bad.csv", "00:00:00:00,00:00:01:99,Text\n")
        self.put("other.md", "existing Markdown")
        self.cli("bad.csv", "-o", "other", "-of", "md", "-of", "srt", code=2)
        self.assertEqual(self.get("other.md"), "existing Markdown")
        self.assertFalse((self.directory / "other.srt").exists())

    def test_mixed_format_merge_keeps_gaps_tails_and_later_cues(self):
        self.put("long.srt", "1\n00:00:00,000 --> 00:00:05,000\nLong\n\n")
        self.put("short.csv", "00:00:00:00,00:00:01:00,First\n00:00:02:00,00:00:03:00,Middle\n"
                              "00:00:04:00,00:00:07:00,Overhang\n00:00:08:00,00:00:09:00,Later\n")
        expected = [(0, 1, "Long", "First"), (1, 2, "Long", ""), (2, 3, "Long", "Middle"),
                    (3, 4, "Long", ""), (4, 5, "Long", "Overhang"), (5, 7, "", "Overhang"),
                    (8, 9, "", "Later")]
        for first, second in [("long.srt", "short.csv"), ("short.csv", "long.srt")]:
            with self.subTest(first=first):
                self.cli("-i", first, "-i", second, "-o", "out.csv", "-r", "25")
                rows = [[f"00:00:{start:02d}:00", f"00:00:{end:02d}:00",
                         *(texts if first == "long.srt" else reversed(texts))]
                        for start, end, *texts in expected]
                self.assertEqual(self.rows("out.csv"), rows)

    def test_combine_uses_each_csv_dialect_and_keeps_language_columns(self):
        self.put("a.csv", '00:00:00:00,00:00:02:00,"Hello, ""A"""\n')
        self.put("b.csv", "\\00:00:00:00\\,\\00:00:01:00\\,\\Hello, B\\\n"
                          "\\00:00:03:00\\,\\00:00:04:00\\,\\Only B\\\n")
        self.cli("-i", "a.csv", "-i", "b.csv", "-o", "out", "-of", "csv", "-of", "srt", "-m", "2")
        self.assertEqual([row[2] for row in self.rows("out_L1.csv")], ['Hello, "A"', 'Hello, "A"', ""])
        self.assertEqual([row[2] for row in self.rows("out_L2.csv")], ["Hello, B", "", "Only B"])
        self.assertIn("00:00:03,000 --> 00:00:04,000\nOnly B\n", self.get("out_L2.srt"))
        self.assertNotIn("Only B", self.get("out_L1.srt"))
        self.cli("-i", "a.csv", "-i", "b.csv", "-o", "out.srt")
        self.assertIn("00:00:03,000 --> 00:00:04,000\nOnly B\n", self.get("out.srt"))

    def test_combine_distinct_txt_formats_and_tolerance_units(self):
        self.put("a.txt", "<begin subtitles>\n00:00:00:00 00:00:02:00\nA\n\n<end subtitles>\n")
        self.put("b.txt", "00:00:00:03 - 00:00:02:03\nB\n\n")
        for tolerance in ("3f", "120ms", "0.12s"):
            self.cli("-i", "a.txt", "-if", "avid", "-i", "b.txt", "-if", "pr", "-tl", tolerance, "-o", "out.csv")
            self.assertEqual(self.rows("out.csv"), [["00:00:00:00", "00:00:02:00", "A", "B"]])

    def test_split_tails_remain_in_order_with_overlaps_on_one_track(self):
        self.put("left.csv", "00:00:00:00,00:00:05:00,Long\n00:00:01:00,00:00:02:00,Aside\n")
        self.put("right.csv", "00:00:00:00,00:00:03:00,Translation\n")
        self.cli("-i", "left.csv", "-i", "right.csv", "-o", "out.csv")
        self.assertEqual(self.rows("out.csv"),
                         [["00:00:00:00", "00:00:03:00", "Long", "Translation"],
                          ["00:00:01:00", "00:00:02:00", "Aside", ""],
                          ["00:00:03:00", "00:00:05:00", "Long", ""]])

    def test_minimal_csv_quoting_with_a_multiline_caption(self):
        row = ["00:00:01:00", "00:00:02:00", 'First line\nSecond, "quoted" line']
        for quote in ('"', "\\"):
            with self.subTest(quote=quote):
                with (self.directory / "in.csv").open("w", encoding="utf-8", newline="") as f:
                    csv.writer(f, quotechar=quote).writerow(row)
                self.cli("in.csv", "out.csv")
                self.assertEqual(self.rows("out.csv"), [row])

    def test_fractional_framerate_uses_elapsed_frames(self):
        self.put("hour.srt", "1\n01:00:00,000 --> 01:00:01,000\nHour\n\n")
        self.cli("hour.srt", "out.srt", "-r", "23.976")
        self.assertIn("01:00:00,016 --> 01:00:01,017", self.get("out.srt"))
        for rate in ("29.97", "59.94"):
            with self.subTest(rate=rate):
                self.cli("hour.srt", "out.txt", "-of", "avid", "-r", rate, "-df")
                self.assertIn("01:00:00;00 01:00:01;00", self.get("out.txt"))
                self.cli("out.txt", "back.srt", "-if", "avid", "-r", rate, "-df")
                self.assertIn("01:00:00,000 --> 01:00:01,001\nHour", self.get("back.srt"))

    def test_csv_timestamps_are_normalized_before_alignment(self):
        self.put("raw.csv", '"00:00:01,800","00:00:02,000",Raw\n00:00:03:00,"00:00:04,040",Mixed\n')
        self.cli("raw.csv", "out.srt", "-t", "00:00:01:00")
        self.assertEqual(self.get("out_alignedTo_00-00-01-00_25FPS.srt"),
                         "1\n00:00:02,800 --> 00:00:03,000\nRaw\n\n"
                         "2\n00:00:04,000 --> 00:00:05,040\nMixed\n\n")

    def test_passthrough_and_drop_frame_output_in_one_run(self):
        self.put("subs.srt", "1\n01:00:00,007 --> 01:00:01,011\nHour\n\n")
        self.cli("subs.srt", "-c", "-r", "29.97", "-df", "-of", "csv", "-of", "pr", "-o", "out", answers="y\n")
        self.assertEqual(self.rows("out.csv"), [["01:00:00,007", "01:00:01,011", "Hour"]])
        self.assertEqual(self.get("out.txt"), "01:00:00;00 - 01:00:01;00\nHour\n\n")

    def test_negative_offsets_clamp_full_endpoints(self):
        self.put("cross.srt", "1\n00:00:00,900 --> 00:00:01,100\nCross\n\n")
        result = self.cli("cross.srt", "out.srt", "-c", "-s", "-1")
        self.assertIn("1 time value(s) clamped", result.stdout)
        self.assertIn("00:00:00,000 --> 00:00:00,100", self.get("out_offset-1s.srt"))
        self.put("early.csv", "00:00:00:12,00:00:01:05,Cross\n")
        self.cli("early.csv", "out.srt", "-f", "00:00:01:00")
        self.assertIn("00:00:00,000 --> 00:00:00,200", self.get("out_alignedTo_00-00-00-00_25FPS.srt"))

    def test_seconds_offsets_avoid_skipped_drop_frame_labels(self):
        self.put("minute.csv", "00:00:59;00,00:00:59;08,First\n00:09:59;00,00:09:59;08,Tenth\n")
        for rate, first_frame in [("29.97", "02"), ("59.94", "04")]:
            self.cli("minute.csv", "out.csv", "-r", rate, "-df", "-s", "1")
            self.assertEqual(self.rows("out_offset+1s.csv"),
                             [[f"00:01:00;{first_frame}", "00:01:00;08", "First"],
                              ["00:10:00;00", "00:10:00;08", "Tenth"]])

    def test_dialogue_does_not_change_the_detected_rate(self):
        for caption in ("Attendance", "Attendance 10,333"):
            self.put("subs.srt", f"1\n00:00:01,000 --> 00:00:02,040\n{caption}\n\n")
            result = self.cli("subs.srt", "out.csv")
            self.assertIn("Auto-detected framerate: 25fps", result.stdout)
            self.assertEqual(self.rows("out.csv"), [["00:00:01:00", "00:00:02:01", caption]])

    def test_invalid_invocations_return_errors_without_writing(self):
        self.put("input.srt", "1\n00:00:00,000 --> 00:00:01,000\nHello\n\n")
        for args in [(), ("input.srt",), ("input.srt", "out.unknown"), ("input.srt", "out.txt"),
                     ("input.srt", "out.srt", "-r", "0"), ("input.srt", "out.srt", "-m", "0"),
                     ("input.srt", "out.srt", "-c", "-t", "00:10:00:00")]:
            with self.subTest(args=args):
                self.assertIn("error:", self.cli(*args, code=2).stderr)
        self.assertEqual(list(self.directory.iterdir()), [self.directory / "input.srt"])


if __name__ == "__main__":
    unittest.main()
