# Subtitle Convert

Subtitle timecode conversion and alignment tool. Converts between Avid Subcap, CSV, PR, SRT, and Markdown subtitle formats.

Key features:

- **Five subtitle formats** — Read and write Avid Subcap (`.txt`), CSV (`.csv`), Adobe Premiere Pro native subtitles (`.txt`), SRT (`.srt`), and Markdown tables (`.md`).
- **Timecode alignment** — Shift all timecodes by a frame offset. Specify origin and target timecodes; the script computes the difference and realigns every caption.
- **Seconds offset** — Shift caption times by a whole number of seconds (`-s`). Endpoints that cross the start of the timeline are clamped to zero.
- **Combine/merge mode** — Feed two subtitle files at once, aligned. Overlapping blocks are merged by tolerance, and the result is written as one unified file.
- **Multi-language splitting** — If your subtitle file contains multiple language columns, split them into independent files (`_L1`, `_L2`, etc.).
- **Auto framerate detection** — For SRT input, the script scans millisecond values and matches the best common framerate (24, 25, 30, 48, 50, 60 fps). Override with `-r` if needed.
- **Drop-frame support** — Timecode in `HH:MM:SS;FF` format for 29.97 and 59.94 fps workflows.
- **Configurable CSV quoting** — Detect double-quote or backslash quoting on each input, or choose the read and write quote characters explicitly.
- **Multiple output formats** — Specify `-of` more than once to produce several output files from a single input.
- **Timestamp passthrough** — Use `-c` to preserve raw SRT timestamps through CSV/MD roundtrips without converting to frame-based timecode.

## Usage

```
python subtitle_convert.py [<input_file> [<output_file>]] [OPTIONS]
```

### Arguments

Positional arguments (`input_file`, `output_file`) are optional when the equivalent flags are used.

| Flag | Description |
|------|-------------|
| `-i`, `--input` | Input file. Repeatable — specify twice for combine mode. |
| `-o`, `--output` | Output file path. Required for combine mode. |

### Options

| Flag | Default | Description |
|------|---------|-------------|
| `-if`, `--inputformat` | *(auto)* | Input format. Required for `.txt` files (disambiguate Avid Subcap vs PR). Optional for `.csv`, `.srt`, `.md` — auto-detected from extension. Choices: `avid`, `csv`, `pr`, `srt`, `md`. |
| `-of`, `--outputformat` | *(auto)* | Output format. Required for `.txt` output or when `-o` has no extension. Optional otherwise — auto-detected from `-o` extension. Repeatable to produce multiple outputs. Choices: `avid`, `csv`, `pr`, `srt`, `md`. |
| `-m`, `--splitmulti N` | *(off)* | Split into N single-language files. Language columns beyond N are joined into the last file. |
| `-r`, `--framerate F` | auto / 25 | Playback rate as a decimal or ratio, such as `29.97` or `30000/1001`. |
| `-f`, `--fromtimecode TC` | `00:00:00:00` | Origin timecode for alignment, written as `HH:MM:SS:FF` or `HH:MM:SS;FF`. |
| `-t`, `--totimecode TC` | `00:00:00:00` | Target timecode for alignment. When different from `-f`, the offset is applied to all captions. |
| `-df`, `--dropframe` | *(auto)* | Force drop-frame numbering, including for colon-written source labels. Semicolon-marked cues or alignment anchors select a drop-frame timeline automatically. |
| `-tl`, `--tolerance N` | `0` | Merge tolerance for combine mode. Accepts frames (`5` / `5f`), milliseconds (`200ms`), or seconds (`0.5s`). |
| `-s`, `--offsetseconds N` | `0` | Shift by N whole seconds. Endpoints before zero are clamped with a warning. A shift onto a skipped drop-frame label uses the first valid frame of that minute. |
| `-c`, `--copytimestamp` | *(off)* | Skip timestamp ↔ timecode conversion when reading/writing SRT. Preserves raw `HH:MM:SS,mmm` strings in CSV/MD roundtrips. Incompatible with alignment. |
| `-D`, `--decoder ENC` | `utf-8-sig` | Input file encoding. |
| `-qr`, `--quoteread CHAR` | auto | CSV quote character for reading. Use bare `-qr` to prompt interactively. |
| `-qw`, `--quotewrite CHAR` | backslash | CSV quote character for writing. Use bare `-qw` to prompt interactively. |

### Option details

**`-if` / `--inputformat`**

For `.csv`, `.srt`, and `.md` files the format is determined entirely by the file extension. `-if` has no effect — passing `-if srt` with a `.csv` file will still treat it as CSV.

For `.txt` files `-if` is **required**. In combine mode, one `-if` applies to both text files. To combine an Avid file followed by a Premiere file, use `-if avid -if pr`. Other inputs are identified by their own extensions.

**`-of` / `--outputformat`**

If `-o` specifies a known extension (`.csv`, `.srt`, `.md`), the output format is auto-detected and `-of` is optional. For `.txt` output or output files with no extension, `-of` is required. Specify `-of` multiple times to write the same data in several formats from one run.

**`-r` / `--framerate`**

For SRT input the detector estimates a common integer rate from the timestamps. Set `-r` explicitly for an NTSC timeline. The aliases `29.97` and `59.94` use the exact playback rates `30000/1001` and `60000/1001` for both drop-frame and non-drop-frame numbering. Other decimal rates are taken literally. You can also give a ratio such as `24000/1001`. The default for other input formats is 25 fps.

**`-f` / `--fromtimecode` and `-t` / `--totimecode`**

Each alignment anchor identifies a frame at the chosen playback rate. By default `:` before the frame field means non-drop-frame and `;` means drop-frame. Forcing DF also treats colon-written anchors as DF. The script subtracts the two frame indices and adds that same signed frame count to every endpoint. At 29.97 fps, `-f '00:00:59;29' -t '00:01:00;02'` moves each cue forward exactly one frame. Quote semicolon timecodes in the shell. Subtitle hours continue through 24, so `24:00:00;00` can represent the following midnight.

**`-df` / `--dropframe`**

A semicolon before the frame field identifies a drop-frame source. Supply the playback rate for frame arithmetic or SRT conversion. A direct transfer of already marked labels between text formats can copy them as written. In mixed inputs the converter reads each source's numbering and expresses the result on the selected timeline. Use `-df` when a source writes drop-frame labels with colons. With an NTSC rate and no drop-frame markers, the interactive prompt offers the same override and defaults to non-drop-frame.

At 29.97 fps the first two labels of each minute are skipped, except at multiples of ten minutes. The 59.94 text format counts individual frames through 59 and skips the first four labels on those same minutes. SRT timestamps measure elapsed milliseconds from frame zero. [SMPTE ST 12-1, §5.2](https://pub.smpte.org/latest/st12-1/st0012-1-2014.pdf) · [FFmpeg timecode numbering](https://ffmpeg.org/doxygen/trunk/timecode_8c_source.html)

| Timecode at 30000/1001 fps | Frame index | SRT timestamp |
|---|---:|---|
| `00:00:59;29` | 1,799 | `00:01:00,026` |
| `00:01:00;02` | 1,800 | `00:01:00,060` |
| `00:10:00;00` | 17,982 | `00:09:59,999` |
| `01:00:00;00` | 107,892 | `00:59:59,996` |
| `01:00:00:00` (non-drop-frame) | 108,000 | `01:00:03,600` |

To make SRT times relative to a reel that starts at `01:00:00;00`, use `-r 30000/1001 -f '01:00:00;00'`. A cue at `01:00:00;02` then starts at `00:00:00,066`. The converter subtracts the reel origin in frames and truncates to milliseconds only when writing SRT.

**`-m` / `--splitmulti`**

Splits multi-language data into N separate output files (`_L1`, `_L2`, …, `_LN`). If the data has more language columns than N, the excess columns are joined into the last file. If fewer, empty lines are padded. Use with `-of` to control the output format of the split files.

**`-tl` / `--tolerance`**

In combine mode (two input files), this is the tolerance by which overlapping blocks may differ before they are considered separate entries. Larger values merge more aggressively. Accepts:

| Form | Meaning |
|------|---------|
| `5` or `5f` | 5 frames (default unit, backward compatible) |
| `200ms` | 200 milliseconds, converted to frames using the resolved framerate |
| `0.5s` | 0.5 seconds, converted to frames using the resolved framerate |

The conversion happens after the framerate is determined, so auto-detected SRT framerates are respected. Values are rounded to the nearest frame; for drop-frame rates the framerate itself (e.g. 29.97) is used, matching real elapsed frames. `-tl` is ignored outside combine mode.

When overlapping cues start within tolerance, the earlier start is used. Ends within tolerance use the earlier end. When one cue continues past the other, its remaining text is kept through gaps and later overlaps. Each input keeps its language columns in combined and split files.

**`-s` / `--offsetseconds`**

The shift adjusts the `HH:MM:SS` part and preserves the fraction wherever it is valid. An endpoint shifted before zero becomes `00:00:00,000` or frame zero. If the destination timecode skips the original frame number, the endpoint lands on the first valid frame of that minute (`;02` at 29.97 fps or `;04` at 59.94 fps).

For example, `-s 1` moves the 29.97 fps timecode `00:00:59;02` to `00:01:00;02`. A 30-frame alignment from that same starting point lands on `00:01:00;04`. On a raw SRT timestamp, `-c -s 1` adds exactly 1,000 milliseconds. When both offsets are given, the converter applies frame alignment first, shifts the displayed seconds, and clamps the final result at zero.

**`-c` / `--copytimestamp`**

Skips the `HH:MM:SS,mmm` (SRT timestamp) ↔ `HH:MM:SS:FF` (timecode) conversion normally performed when reading or writing SRT files. With `-c`, timestamp strings pass through as-is. Useful for round-tripping subtitles through CSV or Markdown without losing the original SRT millisecond values.

Format-specific behavior:

- **SRT input/output with `-c`** — A single-file timestamp round trip preserves the original milliseconds. Combine mode uses the framerate to compare cue positions and apply merge tolerance.
- **Without `-c`**: SRT timestamps travel through frame-based timecode, so milliseconds that do not sit exactly on a frame boundary are rounded to the nearest frame (e.g. `,990` at 25 fps becomes `,000` of the next second). Use `-c` when millisecond-exact output is required.
- **CSV/MD input with `-c`**: if the file contains timestamps, they are preserved as-is. If it contains timecodes, no conversion happens.
- **Avid/PR with `-c`**: the user is prompted — `-c` has no effect on these formats since they always use timecode. Timestamps destined for avid/pr output are converted to timecode, while SRT/CSV/MD outputs produced in the same run keep the raw timestamps.
- **Drop-frame timelines** — SRT input selects the nearest physical frame, with exact half-frame ties rounded to even. SRT output truncates its elapsed frame-start time to whole milliseconds. A valid frame at 29.97 or 59.94 fps round-trips to the same frame through SRT. Use `-c` to retain an original SRT timestamp that falls between frames.
- **Incompatibilities**: `-c` cannot be used with timecode alignment (`-f`/`-t`), in both single-file and combine mode.

**`-qr` / `--quoteread` and `-qw` / `--quotewrite`**

CSV input detects quoting from quoted fields, including caption text after unquoted timecodes. Each input in combine mode is detected independently. CSV output uses backslash quoting by default. Bare `-qr` and `-qw` prompt for an override.

**`-D` / `--decoder`**

File encoding for both input and output. Defaults to `utf-8-sig` (UTF-8 with BOM handling).

### Output file naming

The output file name is constructed from the base name and an extension per output format.

**Base name:**

| Condition | Base name |
|-----------|-----------|
| `-o` specified | Stem of `-o` (extension stripped) |
| No `-o` | Stem of the input file |

If timecode alignment is active (`-f` and `-t` differ), a suffix is appended:

```
{base}_alignedTo_HH-MM-SS-FF_{fps}FPS
```

When the base name already contains `_alignedTo_` from a previous alignment, the old suffix is replaced rather than stacked.

If a seconds offset is active (`-s`), an offset suffix is appended as well:

```
{base}_offset+30s
{base}_offset-10s
```

The offset suffix is appended even when `-o` is specified, matching alignment behavior. When `-o` is omitted, an existing `_offset±Ns` suffix on the input name is replaced rather than stacked. When both alignment and a seconds offset are active, the suffixes are combined as `{base}_alignedTo_HH-MM-SS-FF_{fps}FPS_offset±Ns`.

**Extension per format:**

| Format | Extension |
|--------|-----------|
| `avid` | `.txt` |
| `csv` | `.csv` |
| `pr` | `.txt` |
| `srt` | `.srt` |
| `md` | `.md` |

**Resulting filenames:**

| Mode | Pattern |
|------|---------|
| Single `-of` (or auto-detected) | `{base}{ext}` |
| Multiple `-of` | `{base}{ext1}`, `{base}{ext2}`, … |
| Split mode (`-m N`) | `{base}_L1{ext}`, `{base}_L2{ext}`, …, `{base}_LN{ext}` |
| Split + multiple `-of` | `{base}_L1{ext1}`, `{base}_L1{ext2}`, …, `{base}_LN{ext1}`, `{base}_LN{ext2}` |

Requesting both `-of avid` and `-of pr` produces `{base}_avid.txt` and `{base}_pr.txt`. In split mode the language suffix follows the format, as in `{base}_avid_L1.txt`. If a destination refers to an input file, the command exits with an error before writing. Use `-o` to choose a different base name.

**When `-o` has an extension that conflicts with `-of`:** the extension from `-of` wins. The base name is always derived from `-o` (stem only), and each output format appends its own extension. For example, `-o out.csv -of srt -of md` produces `out.srt` and `out.md` — the `.csv` in `-o` is discarded.

### Timecode format

All non-SRT formats use `HH:MM:SS:FF` (non-drop-frame) or `HH:MM:SS;FF` (drop-frame). SRT uses `HH:MM:SS,mmm` timestamps, which are converted to frame-based timecode internally based on the framerate.

### Examples

The simplest invocation — input and output formats are auto-detected from file extensions:
```
python subtitle_convert.py subtitle_01.srt subtitle_01.csv
```

Convert SRT to Avid Subcap format:
```
python subtitle_convert.py subs.srt -of avid -o output.txt
```

Shift timecodes by 1 hour, output to SRT (writes `aligned_alignedTo_01-00-00-00_25FPS.srt`):
```
python subtitle_convert.py input.srt -f 00:00:00:00 -t 01:00:00:00 -o aligned.srt
```

Shift all captions 30 seconds later without touching milliseconds (writes `subs_offset+30s.srt`):
```
python subtitle_convert.py subs.srt -of srt -c -s 30
```

Shift all captions 10 seconds earlier, preserving raw SRT milliseconds exactly (writes `subs_offset-10s.srt`):
```
python subtitle_convert.py subs.srt -of srt -c -s -10
```

Apply frame alignment and a whole-second offset in one pass
(writes `input_alignedTo_01-00-00-00_25FPS_offset+30s.srt`):
```
python subtitle_convert.py input.srt -of srt -f 00:00:00:00 -t 01:00:00:00 -s 30
```

Combine two SRT files, merge overlapping blocks with 5-frame tolerance:
```
python subtitle_convert.py -i dialog.srt -i titles.srt -o combined.srt -tl 5
```

Same combine, but with a 200 ms tolerance instead of frames:
```
python subtitle_convert.py -i dialog.srt -i titles.srt -o combined.srt -tl 200ms
```

Split a multi-language CSV into 3 separate SRT files:
```
python subtitle_convert.py multilang.csv -m 3 -of srt -o output.srt
```

Convert Markdown table to CSV:
```
python subtitle_convert.py table.md -of csv -o output.csv
```

Convert a `.txt` file in PR format to SRT at 24 fps:
```
python subtitle_convert.py input.txt -if pr -r 24 -o output.srt
```

Produce Avid and Markdown output from one input:
```
python subtitle_convert.py subs.srt -of avid -of md -o output
```

Override CSV quote character for reading and writing:
```
python subtitle_convert.py subs.csv -qr -qw -o output.srt
```

Preserve SRT timestamps when converting to CSV:
```
python subtitle_convert.py subs.srt output.csv -c
```

Roundtrip through Markdown without losing millisecond precision:
```
python subtitle_convert.py subs.srt table.md -c
python subtitle_convert.py table.md subs.srt -c
```

### Format notes

- **Markdown (`.md`)** — Roundtrip subtitles through LLMs for translation, proofreading, or quality checks. The pipe-delimited table format is easy for language models to parse and generate.
- **CSV (`.csv`)** — Export subtitles into a table format for review, editing, or sharing with non-technical collaborators who can open the file in a spreadsheet application.
- **SRT (`.srt`)** — The most widely supported subtitle format. Use as an interchange when moving subtitles between different tools or platforms.
- **Avid Subcap (`.txt`)** — Native caption format for Avid Media Composer. Requires `-if avid`.
- **PR (`.txt`)** — Native subtitle format for Adobe Premiere Pro. Requires `-if pr`.

## Requirements

- Python 3.7 or later

---

**Note:** Portions of this codebase were generated by an LLM (large language model). While the script implements the described functionality, it should be reviewed carefully before use in production subtitle workflows. Always verify the output against your source material.

## License

This program is free software: you can redistribute it and/or modify it under the terms of the GNU Affero General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version.

See [LICENSE](LICENSE.txt) for the full license text.
