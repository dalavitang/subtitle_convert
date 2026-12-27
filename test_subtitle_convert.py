import csv
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import subtitle_convert as subtitles


SCRIPT = Path(subtitles.__file__).resolve()


class DropFrameTimingTests(unittest.TestCase):
    def test_reference_labels_frame_indices_and_elapsed_timestamps(self):
        # The 59.94 text format numbers individual frames 00..59.
        examples = [
            ("00:00:59;29", 29.97, 1799, "00:01:00,026"),
            ("00:01:00;02", 29.97, 1800, "00:01:00,060"),
            ("00:00:59;59", 59.94, 3599, "00:01:00,043"),
            ("00:01:00;04", 59.94, 3600, "00:01:00,060"),
            ("00:10:00;00", 29.97, 17982, "00:09:59,999"),
            ("00:10:00;00", 59.94, 35964, "00:09:59,999"),
            ("01:00:00;00", 29.97, 107892, "00:59:59,996"),
            ("01:00:00;00", 59.94, 215784, "00:59:59,996"),
            ("01:00:00:00", 29.97, 108000, "01:00:03,600"),
            ("01:00:00:00", 59.94, 216000, "01:00:03,600"),
            ("24:00:00;00", 29.97, 2589408, "23:59:59,913"),
            ("24:00:00;00", 59.94, 5178816, "23:59:59,913"),
        ]
        for label, rate, frame, stamp in examples:
            with self.subTest(label=label, rate=rate):
                self.assertEqual(subtitles.timecode_to_frames(label, rate), frame)
                self.assertEqual(subtitles.frames_to_timecode(frame, rate, ";" in label), label)
                self.assertEqual(subtitles.timecode_to_timestamp(label, rate), stamp)
                self.assertEqual(subtitles.timestamp_to_frames(stamp, rate), frame)

    def test_real_clock_positions_and_tolerance_use_the_physical_rate(self):
        for rate, minute, twelve_hours, six_hour_frames in [
            ("30000/1001", "00:00:59;28", "12:00:00;01", 647353),
            ("60000/1001", "00:00:59;56", "12:00:00;03", 1294705),
        ]:
            with self.subTest(rate=rate):
                self.assertEqual(subtitles.timestamp_to_timecode("00:01:00,000", rate, True), minute)
                self.assertEqual(subtitles.timestamp_to_timecode("12:00:00,000", rate, True), twelve_hours)
                self.assertEqual(subtitles.tolerance_to_frames("21600s", rate), six_hour_frames)
                self.assertEqual(subtitles.tolerance_to_frames("21600000ms", rate), six_hour_frames)

    def test_one_frame_offsets_across_minute_hour_and_day(self):
        for rate, last, first in [(29.97, "29", "02"), (59.94, "59", "04")]:
            for before, after in [(f"00:00:59;{last}", f"00:01:00;{first}"),
                                  (f"00:09:59;{last}", "00:10:00;00"),
                                  (f"00:59:59;{last}", "01:00:00;00"),
                                  (f"23:59:59;{last}", "24:00:00;00")]:
                with self.subTest(rate=rate, before=before):
                    self.assertEqual(subtitles.align_timecode(before, 1, rate), after)
                    self.assertEqual(subtitles.align_timecode(after, -1, rate), before)

    def test_clock_shift_only_needs_a_rate_when_the_gap_size_matters(self):
        self.assertEqual(subtitles.add_seconds_to_time("00:00:59;08", 1), ("00:01:00;08", False))
        with self.assertRaisesRegex(ValueError, "29.97"):
            subtitles.add_seconds_to_time("00:00:59;00", 1)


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

    def test_premiere_round_trip_with_wide_timecodes(self):
        rows = [["00:00:00:99", "00:00:00:100", "Before"],
                ["00:00:00:100", "00:00:01:00", "Frame 100"],
                ["99:59:59:00", "100:00:00:00", "Across 100 hours"],
                ["100:00:00:00", "100:00:01:00", "Hour 100"]]
        self.put("subs.csv", "".join(",".join(row) + "\n" for row in rows))
        self.cli("subs.csv", "edit.txt", "-of", "pr", "-r", "120")
        self.cli("edit.txt", "back.csv", "-if", "pr", "-r", "120")
        self.assertEqual(self.rows("back.csv"), rows)

    def test_premiere_timing_must_fill_the_line(self):
        caption = "100:00:00:00 - 101:00:00:00 - Scene notes"
        blocks = subtitles.read_pr(["00.00.00;00 - 00.00.01;00  \r\n", caption + "\n"])
        self.assertEqual(blocks, [subtitles.CaptionBlock("00.00.00;00", "00.00.01;00", [caption])])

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
                self.assertIn("00:59:59,996 --> 01:00:00,997\nHour", self.get("back.srt"))

    def test_inferred_drop_frame_and_forced_colon_input(self):
        self.put("df.csv", "01:00:00;00,01:00:01;00,Hour\n")
        self.put("legacy.csv", "01:00:00:00,01:00:01:00,Hour\n")
        for rate in ("29.97", "30000/1001", "59.94", "60000/1001"):
            with self.subTest(rate=rate):
                result = self.cli("df.csv", "out.srt", "-r", rate)
                self.assertNotIn("Use drop-frame", result.stdout)
                self.assertIn("00:59:59,996 --> 01:00:00,997", self.get("out.srt"))
                self.cli("legacy.csv", "-o", "forced", "-of", "csv", "-of", "srt", "-r", rate, "-df")
                self.assertEqual(self.rows("forced.csv"), [["01:00:00;00", "01:00:01;00", "Hour"]])
                self.assertEqual(self.get("forced.srt"), self.get("out.srt"))

    def test_alignment_and_seconds_offset_across_a_dropped_minute(self):
        self.put("clip.csv", "00:00:59;02,00:00:59;08,Cue\n")
        self.cli("clip.csv", "clock.csv", "-r", "29.97", "-s", "1")
        self.assertEqual(self.rows("clock_offset+1s.csv"), [["00:01:00;02", "00:01:00;08", "Cue"]])
        self.cli("clip.csv", "aligned.csv", "-r", "30000/1001", "-t", "00:00:01;00")
        self.assertEqual(self.rows("aligned_alignedTo_00-00-01-00_29.97FPS.csv"),
                         [["00:01:00;04", "00:01:00;10", "Cue"]])
        self.cli("clip.csv", "edge.srt", "-r", "29.97", "-f", "00:00:59;29", "-t", "00:01:00;02")
        self.assertIn("00:00:59,159 --> 00:00:59,359", self.get("edge_alignedTo_00-01-00-02_29.97FPS.srt"))

    def test_combined_offsets_clamp_only_the_final_position(self):
        for rate in ("29.97", "59.94"):
            with self.subTest(rate=rate):
                self.put("start.csv", "00:00:00;07,00:00:01;08,Cue\n")
                result = self.cli("start.csv", "out.csv", "-r", rate, "-f", "00:00:01;00", "-s", "1")
                self.assertEqual(self.rows(f"out_alignedTo_00-00-00-00_{rate}FPS_offset+1s.csv"),
                                 [["00:00:00;07", "00:00:01;08", "Cue"]])
                self.assertNotIn("clamped", result.stdout)

    def test_merge_different_label_conventions_at_the_same_frame(self):
        self.put("df.csv", "01:00:00;00,01:00:01;00,Drop\n")
        self.put("ndf.csv", "00:59:56:12,00:59:57:12,Non-drop\n")
        self.put("wall.srt", "1\n00:59:59,996 --> 01:00:00,997\nTimestamp\n\n")
        for other, text in [("ndf.csv", "Non-drop"), ("wall.srt", "Timestamp")]:
            self.cli("-i", other, "-i", "df.csv", "-r", "29.97", "-o", "out.csv")
            self.assertEqual(self.rows("out.csv"), [["01:00:00;00", "01:00:01;00", text, "Drop"]])

    def test_alignment_anchors_can_use_different_numbering(self):
        for source, target, stamp in [("01:00:00:00", "01:00:00;00", "00:59:59,996"),
                                      ("01:00:00;00", "01:00:00:00", "01:00:03,600")]:
            with self.subTest(source=source):
                self.put("clip.csv", f"{source},{source[:-2]}12,Cue\n")
                self.cli("clip.csv", "out.srt", "-r", "29.97", "-f", source, "-t", target)
                self.assertIn(f"\n{stamp} -->", self.get("out_alignedTo_01-00-00-00_29.97FPS.srt"))

    def test_rebasing_uses_the_frame_difference_before_millisecond_truncation(self):
        for rate, fields, stamps in [("29.97", ("02", "03"), ("066", "100")),
                                     ("59.94", ("01", "02"), ("016", "033"))]:
            with self.subTest(rate=rate):
                self.put("reel.csv", f"01:00:00;{fields[0]},01:00:00;{fields[1]},First cue\n")
                self.cli("reel.csv", "relative.srt", "-r", rate, "-f", "01:00:00;00")
                self.assertIn(f"00:00:00,{stamps[0]} --> 00:00:00,{stamps[1]}",
                              self.get(f"relative_alignedTo_00-00-00-00_{rate}FPS.srt"))

    def test_reject_skipped_labels_and_unsupported_rates_before_writing(self):
        self.put("out.srt", "existing output")
        for rate, skipped in [("29.97", "00:01:00;01"), ("59.94", "00:01:00;03")]:
            self.put("in.csv", f"{skipped},00:01:01;00,Invalid\n")
            result = self.cli("in.csv", "out.srt", "-r", rate, code=2)
            self.assertIn("skipped", result.stderr)
            self.assertEqual(self.get("out.srt"), "existing output")
        self.put("in.csv", "01:00:00;00,01:00:01;00,Cue\n")
        self.cli("in.csv", "copy.md")  # A direct copy of marked labels needs no playback rate.
        self.assertIn("01:00:00;00", self.get("copy.md"))
        for options in [(), ("-r", "30"), ("-r", "23.976", "-df"), ("-r", "29.971", "-df")]:
            self.assertIn("drop-frame", self.cli("in.csv", "out.srt", *options, code=2).stderr)
        invalid_anchor = self.cli("in.csv", "out.srt", "-r", "29.97", "-f", "00:01:00;00",
                                  "-t", "00:01:00;00", code=2)
        self.assertIn("skipped", invalid_anchor.stderr)
        self.assertEqual(self.get("out.srt"), "existing output")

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
