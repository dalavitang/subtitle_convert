import argparse
import csv
import io
import os
import re
from collections import deque
from contextlib import ExitStack
from dataclasses import dataclass, replace
from fractions import Fraction
from functools import lru_cache
from itertools import chain
from tempfile import TemporaryDirectory

CSV_QUOTE_IN = '\\'
CSV_QUOTE_OUT = '\\'
EXTENSIONS = {"avid": ".txt", "csv": ".csv", "pr": ".txt", "srt": ".srt", "md": ".md"}
TIMESTAMP = r"\d{2,}:[0-5]\d:[0-5]\d,\d{3}"
TIMECODE = r"\d{2,}:\d{2}:\d{2}[:;]\d{2,}"
SRT_TIMING = re.compile(rf"({TIMESTAMP})\s+-->\s+({TIMESTAMP})(?:\s+.*)?")
# Premiere text exports can also use periods or semicolons between components.
FRAME_FIELDS = re.compile(r"(\d{2,})[:;.](\d{2})[:;.](\d{2})[:;.](\d{2,})")
DROP_COUNTS = {Fraction(30000, 1001): 2, Fraction(60000, 1001): 4}
NTSC_ALIASES = {Fraction("29.97"): Fraction(30000, 1001), Fraction("59.94"): Fraction(60000, 1001)}
# Also accept the decimal representation of an already evaluated NTSC ratio.
NTSC_ALIASES.update((Fraction(str(float(rate))), rate) for rate in DROP_COUNTS)


@lru_cache(maxsize=32, typed=True)
def frame_rate(value):
    """Resolve CLI rate names and ratios to the physical frames per second."""
    try:
        rate = value if isinstance(value, Fraction) else Fraction(str(value))
    except (ValueError, ZeroDivisionError):
        raise ValueError(f"invalid framerate '{value}'") from None
    if round(rate) < 1:
        raise ValueError("framerate must round to at least one frame per second")
    return NTSC_ALIASES.get(rate, rate)


def rate_name(rate):
    if rate in DROP_COUNTS:
        return f"{float(rate):.2f}"
    try:
        return str(float(rate)) if isinstance(rate, Fraction) else str(rate)
    except OverflowError:
        raise ValueError("framerate is too large") from None


def drop_count(rate):
    if rate is not None:
        count = DROP_COUNTS.get(frame_rate(rate))
        if count is not None:
            return count
    raise ValueError("drop-frame arithmetic requires -r 29.97 or -r 59.94 (30000/1001 or 60000/1001)")


def has_drop_marker(value):
    return re.search(r";\d+$", value.rstrip()) is not None


@dataclass
class CaptionBlock:
    timecode_in: str
    timecode_out: str
    lines: list
    frame_in: int = 0
    frame_out: int = 0


def timecode_to_frames(tc_string, framerate, drop_frame=False):
    match = FRAME_FIELDS.fullmatch(tc_string.strip())
    if not match:
        raise ValueError(f"invalid timecode '{tc_string}'")
    hours, minutes, seconds, frames = map(int, match.groups())
    nominal = round(frame_rate(framerate))
    dropped = drop_count(framerate) if drop_frame or has_drop_marker(tc_string) else 0
    if minutes >= 60 or seconds >= 60 or frames >= nominal:
        raise ValueError(f"timecode '{tc_string}' is out of range at {rate_name(framerate)} fps")
    total_minutes = hours * 60 + minutes
    count = (total_minutes * 60 + seconds) * nominal + frames
    if dropped:
        if minutes % 10 and seconds == 0 and frames < dropped:
            raise ValueError(f"'{tc_string}' is a skipped drop-frame timecode")
        count -= dropped * (total_minutes - total_minutes // 10)
    return count


def _label_fields(frame_number, framerate, drop_frame):
    """Return signed whole timecode seconds and the displayed frame field."""
    nominal = round(frame_rate(framerate))
    if drop_frame:
        dropped = drop_count(framerate)
        short_minute = nominal * 60 - dropped
        ten_minutes = nominal * 600 - 9 * dropped
        tens, remainder = divmod(frame_number, ten_minutes)
        frame_number += dropped * (9 * tens + max(0, remainder - dropped) // short_minute)
    return divmod(frame_number, nominal)


def _clock_string(seconds, separator, fraction):
    hours, remaining = divmod(seconds, 3600)
    minutes, seconds = divmod(remaining, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}{separator}{fraction}"


def frames_to_timecode(frame_number, framerate, drop_frame=False):
    if frame_number < 0:
        raise ValueError("a subtitle timecode cannot be negative")
    seconds, frames = _label_fields(frame_number, framerate, drop_frame)
    separator = ";" if drop_frame else ":"
    return _clock_string(seconds, separator, f"{frames:02d}")


def timecode_to_timestamp(tc_string, framerate, drop_frame=False):
    frames = timecode_to_frames(tc_string, framerate, drop_frame)
    rate = frame_rate(framerate)
    total_ms = frames * 1000 * rate.denominator // rate.numerator
    seconds, ms = divmod(total_ms, 1000)
    return _clock_string(seconds, ",", f"{ms:03d}")


def timestamp_to_frames(timestamp, framerate):
    clock, ms = timestamp.split(",")
    hours, minutes, seconds = map(int, clock.split(":"))
    total_ms = ((hours * 60 + minutes) * 60 + seconds) * 1000 + int(ms)
    return round(total_ms * frame_rate(framerate) / 1000)


def timestamp_to_timecode(timestamp, framerate, drop_frame=False):
    return frames_to_timecode(timestamp_to_frames(timestamp, framerate), framerate, drop_frame)


def is_timestamp(s):
    return re.fullmatch(TIMESTAMP, s) is not None


def _shift_clock(seconds, separator, fraction, offset_seconds, framerate):
    shifted = seconds + offset_seconds
    if shifted < 0:
        return _clock_string(0, separator, "0" * len(fraction)), True
    if separator == ";" and shifted % 60 == 0 and shifted // 60 % 10 and int(fraction) < 4:
        fraction = f"{max(drop_count(framerate), int(fraction)):02d}"
    return _clock_string(shifted, separator, fraction), False


def _align_and_shift(value, offset_frames, offset_seconds, framerate, drop_frame):
    drop_frame = drop_frame or has_drop_marker(value)
    frame = _str_to_frames(value, framerate, drop_frame) + offset_frames
    seconds, field = _label_fields(frame, framerate, drop_frame)
    # An intermediate negative frame can return to the timeline after the clock shift.
    return _shift_clock(seconds, ";" if drop_frame else ":", f"{field:02d}", offset_seconds, framerate)


def align_timecode(source_tc, frames_diff, framerate, drop_frame=False):
    return _align_and_shift(source_tc, frames_diff, 0, framerate, drop_frame)[0]


def add_seconds_to_time(value, offset_seconds, framerate=None, drop_frame=False):
    if is_timestamp(value):
        clock, fraction = value.split(",")
        hours, minutes, seconds = map(int, clock.split(":"))
        separator = ","
    else:
        match = FRAME_FIELDS.fullmatch(value)
        if not match:
            raise ValueError(f"invalid timecode '{value}'")
        hours, minutes, seconds = map(int, match.groups()[:3])
        fraction = match[4]
        separator = ";" if drop_frame else value[match.start(4) - 1]
        if separator == ";" and framerate is not None:
            timecode_to_frames(value, framerate, True)
    return _shift_clock((hours * 60 + minutes) * 60 + seconds, separator, fraction, offset_seconds, framerate)


def offset_blocks(blocks, offset_seconds, framerate=None, drop_frame=False, *, offset_frames=0):
    def shift(value):
        if offset_frames:
            return _align_and_shift(value, offset_frames, offset_seconds, framerate, drop_frame)
        return add_seconds_to_time(value, offset_seconds, framerate, drop_frame)

    clamped_count = 0
    for b in blocks:
        b.timecode_in, clamped_in = shift(b.timecode_in)
        b.timecode_out, clamped_out = shift(b.timecode_out)
        clamped_count += clamped_in + clamped_out
    return clamped_count


def aligned_suffix(target_tc, framerate):
    label = re.sub(r"[:;.]", "-", target_tc.strip())
    return f"_alignedTo_{label}_{rate_name(framerate)}FPS"


def offset_suffix(offset_seconds):
    return f"_offset{offset_seconds:+d}s"


def _md_escape_field(text):
    return text.replace("|", "\\|").replace("\n", "<br>")


def _md_table_row(fields):
    return "| " + " | ".join(_md_escape_field(str(f)) for f in fields) + " |\n"


def _csv_write_row(fields, quotechar):
    buf = io.StringIO()
    csv.writer(
        buf, quotechar=quotechar, quoting=csv.QUOTE_ALL, lineterminator="\n"
    ).writerow(fields)
    return buf.getvalue()


def align_blocks(blocks, offset_frames, framerate, drop_frame):
    for b in blocks:
        b.timecode_in = align_timecode(b.timecode_in, offset_frames, framerate, drop_frame)
        b.timecode_out = align_timecode(b.timecode_out, offset_frames, framerate, drop_frame)
    return blocks


def split_blocks(blocks, language_index, target_count):
    result = []
    for b in blocks:
        if language_index < target_count - 1:
            line = b.lines[language_index] if language_index < len(b.lines) else ""
            result.append(CaptionBlock(b.timecode_in, b.timecode_out, [line]))
        else:
            overflow = b.lines[language_index:] if language_index < len(b.lines) else [""]
            result.append(CaptionBlock(b.timecode_in, b.timecode_out, overflow))
    return result


def pad_blocks(blocks, target_count):
    for b in blocks:
        while len(b.lines) < target_count:
            b.lines.append("")
    return blocks


def _str_to_frames(s, framerate, drop_frame):
    if is_timestamp(s):
        return timestamp_to_frames(s, framerate)
    return timecode_to_frames(s, framerate, drop_frame)


def _timecode_blocks(blocks, framerate, drop_frame=False, *, force_input_drop=None):
    if force_input_drop is None:
        force_input_drop = drop_frame

    def as_timecode(value):
        if is_timestamp(value):
            return timestamp_to_timecode(value, framerate, drop_frame)
        if not drop_frame:
            return value
        if has_drop_marker(value) and frame_rate(framerate) not in DROP_COUNTS:
            # Copying an existing DF label between text formats needs no playback rate.
            return value
        frames = timecode_to_frames(value, framerate, force_input_drop)
        return frames_to_timecode(frames, framerate, True)

    return [replace(b, timecode_in=as_timecode(b.timecode_in), timecode_out=as_timecode(b.timecode_out))
            for b in blocks]


def set_frame_numbers(blocks, framerate, drop_frame):
    for b in blocks:
        b.frame_in = _str_to_frames(b.timecode_in, framerate, drop_frame)
        b.frame_out = _str_to_frames(b.timecode_out, framerate, drop_frame)
        if b.frame_out < b.frame_in:
            raise ValueError(f"cue ends before it starts: {b.timecode_in} to {b.timecode_out}")


def merge_blocks(blocks1, blocks2, framerate, drop_frame, tolerance=0):
    tracks = [deque(sorted(blocks, key=lambda b: b.frame_in)) for blocks in (blocks1, blocks2)]
    widths = [max((len(b.lines) for b in track), default=0) or 1 for track in tracks]
    result = []
    overlap_messages = []

    def padded_lines(block, track):
        lines = block.lines if block else []
        return lines + [""] * (widths[track] - len(lines))

    def append_single(block, track):
        lines = (padded_lines(block, 0) + padded_lines(None, 1) if track == 0
                 else padded_lines(None, 0) + padded_lines(block, 1))
        result.append(replace(block, lines=lines))

    # A remaining piece of a matched cue can cover further cues on the other track.
    remainder = None
    while tracks[0] and tracks[1]:
        pair = (tracks[0][0], tracks[1][0])
        first = min(range(2), key=lambda n: (pair[n].frame_in, pair[n].timecode_in))
        early, late = pair[first], pair[1 - first]
        end = min(pair, key=lambda b: (b.frame_out, b.timecode_out))
        starts_match = late.frame_in - early.frame_in <= tolerance
        overlap = late.frame_in < end.frame_out
        same_interval = (early.timecode_in, early.timecode_out) == (late.timecode_in, late.timecode_out)
        continuing = early is remainder or late is remainder

        if not same_interval and (not overlap or not (starts_match or continuing)):
            if overlap:
                overlap_messages.append(f"Overlap: {early.timecode_in}-{early.timecode_out} and "
                                        f"{late.timecode_in}-{late.timecode_out}")
            append_single(tracks[first].popleft(), first)
            continue

        start = early
        if not starts_match:
            # Preserve the gap before the next actual overlap.
            append_single(replace(early, frame_out=late.frame_in, timecode_out=late.timecode_in), first)
            start = late

        lines = padded_lines(pair[0], 0) + padded_lines(pair[1], 1)
        result.append(CaptionBlock(start.timecode_in, end.timecode_out, lines, start.frame_in, end.frame_out))
        remainder = None
        for track, block in enumerate(pair):
            tracks[track].popleft()
            if block.frame_out - end.frame_out > tolerance:
                remainder = replace(block, frame_in=end.frame_out, timecode_in=end.timecode_out)
                tracks[track].appendleft(remainder)

    for track, pending in enumerate(tracks):
        for block in pending:
            append_single(block, track)
    # Within one track a later cue can begin before a previous cue's split tail.
    result.sort(key=lambda b: (b.frame_in, b.timecode_in))
    return result, overlap_messages


def read_amc(lines):
    blocks = []
    i = 0
    tc_pattern = re.compile(rf"^{TIMECODE}\s+{TIMECODE}$")
    while i < len(lines):
        stripped = lines[i].strip()
        if stripped == "<begin subtitles>":
            i += 1
            continue
        if stripped == "<end subtitles>":
            break
        if tc_pattern.match(stripped):
            tc_in, tc_out = stripped.split()
            i += 1
            cap_lines = []
            while i < len(lines):
                cap = lines[i].strip()
                if not cap or cap == "<end subtitles>" or tc_pattern.match(cap):
                    break
                cap_lines.append(cap)
                i += 1
            blocks.append(CaptionBlock(tc_in, tc_out, cap_lines))
        else:
            i += 1
    return blocks


def detect_csv_quote(lines):
    # A caption can be the first quoted field, and its closing quote can be on another line.
    quoted_field = re.search(r'(?:^|,)(?:"|(\\)(?:[^\\]|\\\\)*\\(?=,|\r?$))',
                             "".join(lines), re.MULTILINE)
    return "\\" if quoted_field and quoted_field[1] else '"'


def read_csv(lines, quotechar):
    blocks = []
    reader = csv.reader(lines, quotechar=quotechar)
    for row in reader:
        if not row or len(row) < 2:
            continue
        blocks.append(CaptionBlock(row[0].strip(), row[1].strip(), row[2:]))
    return blocks


def read_pr(lines):
    blocks = []
    tc_pattern = re.compile(r"^\d\d.\d\d.\d\d.\d\d - \d\d.\d\d.\d\d.\d\d")
    line_count = len(lines)
    tc_indices = [i for i in range(line_count) if tc_pattern.match(lines[i])]
    for idx, i in enumerate(tc_indices):
        tc_in, tc_out = lines[i].strip().split(" - ")
        end = tc_indices[idx + 1] if idx + 1 < len(tc_indices) else line_count
        cap_lines = []
        for j in range(i + 1, end):
            cap = lines[j].strip()
            if not cap:
                break
            cap_lines.append(cap)
        blocks.append(CaptionBlock(tc_in, tc_out, cap_lines))
    return blocks


def read_srt(lines, framerate, copy_timestamp=False, drop_frame=False):
    blocks = []
    indices = []
    for i, line in enumerate(lines):
        match = SRT_TIMING.fullmatch(line.strip())
        if match:
            indices.append((i, match.groups()))
    for idx, (i, (ts_in, ts_out)) in enumerate(indices):
        end = indices[idx + 1][0] if idx + 1 < len(indices) else len(lines)
        cap_lines = []
        for line in lines[i + 1:end]:
            if not line.strip():
                break
            cap_lines.append(line.strip())
        blocks.append(CaptionBlock(ts_in, ts_out, cap_lines))
    return blocks if copy_timestamp else _timecode_blocks(blocks, framerate, drop_frame)


def write_amc(blocks):
    out = []
    out.append("@ This file written with the Avid Caption plugin, version 1\n")
    out.append("\n")
    out.append("<begin subtitles>\n")
    for b in blocks:
        out.append(f"{b.timecode_in} {b.timecode_out}\n")
        out.extend(f"{line}\n" for line in b.lines if line)
        out.append("\n")
    out.append("<end subtitles>\n")
    return out


def write_csv(blocks, quotechar):
    out = []
    for b in blocks:
        out.append(_csv_write_row([b.timecode_in, b.timecode_out] + b.lines, quotechar))
    return out


def write_pr(blocks):
    out = []
    for b in blocks:
        out.append(f"{b.timecode_in} - {b.timecode_out}\n")
        out.extend(f"{line}\n" for line in b.lines if line)
        out.append("\n")
    return out


def write_srt(blocks, framerate, copy_timestamp=False, drop_frame=False):
    out = []
    for i, b in enumerate(blocks):
        if copy_timestamp:
            ts_in = b.timecode_in
            ts_out = b.timecode_out
        else:
            ts_in = timecode_to_timestamp(b.timecode_in, framerate, drop_frame)
            ts_out = timecode_to_timestamp(b.timecode_out, framerate, drop_frame)
        out.append(f"{i + 1}\n")
        out.append(f"{ts_in} --> {ts_out}\n")
        out.extend(f"{line}\n" for line in b.lines if line)
        out.append("\n")
    return out


def write_md(blocks):
    out = []
    for b in blocks:
        out.append(_md_table_row([b.timecode_in, b.timecode_out] + b.lines))
    return out


def read_md(lines):
    blocks = []
    tc_re = re.compile(rf"(?:{FRAME_FIELDS.pattern}|{TIMESTAMP})")
    sep_re = re.compile(r"^\|[\s\-:]+\|")
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not stripped.startswith("|"):
            continue
        if sep_re.match(stripped):
            continue
        cells = re.split(r"(?<!\\)\|", stripped)
        cells = [c.strip() for c in cells[1:-1]]
        if len(cells) < 2:
            continue
        if not tc_re.fullmatch(cells[0]):
            continue
        if not tc_re.fullmatch(cells[1]):
            raise ValueError(f"invalid Markdown cue end '{cells[1]}'")
        cells = [c.replace("\\|", "|").replace("<br>", "\n") for c in cells]
        blocks.append(CaptionBlock(cells[0], cells[1], cells[2:]))
    return blocks


def detect_framerate(input_lines):
    candidates = [24, 25, 30, 48, 50, 60]
    ms_set = set()
    for line in input_lines:
        match = SRT_TIMING.fullmatch(line.strip())
        if match:
            ms_set.update(int(stamp[-3:]) for stamp in match.groups())
            if len(ms_set) >= 8:
                break
    ms_values = list(ms_set)
    if len(ms_values) <= 1:
        return 25, False
    best, best_score = 25, float("inf")
    for fr in candidates:
        dur = 1000 / fr
        wrapped = [min(v % dur, dur - v % dur) for v in ms_values]
        penalty = sum(w * w for w in wrapped) / len(wrapped)
        if penalty < best_score:
            best, best_score = fr, penalty
    if best_score > 4.0:
        return 25, False
    return best, True


TOLERANCE_PATTERN = re.compile(r"^(\d+(?:\.\d+)?)(ms|s|f)?$", re.IGNORECASE)


def tolerance_to_frames(value, framerate):
    match = TOLERANCE_PATTERN.match(str(value).strip())
    if match is None:
        raise ValueError(
            f"invalid tolerance '{value}' "
            "(use frames: 5 / 5f, milliseconds: 200ms, or seconds: 0.5s)"
        )
    amount = Fraction(match.group(1))
    unit = (match.group(2) or "f").lower()
    if unit == "ms":
        return round(amount * frame_rate(framerate) / 1000)
    if unit == "s":
        return round(amount * frame_rate(framerate))
    return round(amount)


def format_from_path(path, option, txt_format=None):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".txt" and txt_format:
        return txt_format
    if ext in (".srt", ".csv", ".md"):
        return ext[1:]
    if ext in (".txt", ""):
        raise ValueError(f"specify {option} to select the format for '{path}'")
    raise ValueError(f"unsupported file extension '{ext}' for '{path}'")


def read_blocks(fmt, lines, framerate, drop_frame, copy_timestamp, quotechar):
    if fmt == "srt":
        return read_srt(lines, framerate, copy_timestamp, drop_frame)
    if fmt == "csv":
        blocks = read_csv(lines, quotechar or detect_csv_quote(lines))
    elif fmt == "md":
        blocks = read_md(lines)
    elif fmt == "avid":
        blocks = read_amc(lines)
    else:
        blocks = read_pr(lines)
    return blocks if copy_timestamp else _timecode_blocks(blocks, framerate, drop_frame)


def file_identity(path):
    try:
        stat = os.stat(path)
    except FileNotFoundError:
        return os.path.normcase(os.path.realpath(path))
    return stat.st_dev, stat.st_ino


def output_paths(inputs, output, formats, split, origin, target, framerate, seconds):
    directory, stem = os.path.split(os.path.splitext(output or inputs[0])[0])
    if seconds and not output:
        stem = re.sub(r"_offset[+-]\d+s$", "", stem)
    if origin != target:
        if not output:
            stem = re.sub(r"_alignedTo_\d+-\d+-\d+-\d+_[\d.]+FPS(?:_offset[+-]\d+s)?$", "", stem)
        stem += aligned_suffix(target, framerate)
    if seconds:
        stem += offset_suffix(seconds)

    inputs_by_id = {file_identity(path): path for path in inputs}
    destinations = {}
    jobs = []
    both_txt = "avid" in formats and "pr" in formats
    for fmt in formats:
        base = stem + ("_" + fmt if both_txt and fmt in ("avid", "pr") else "")
        for lang in range(split) if split >= 2 else [None]:
            suffix = f"_L{lang + 1}" if lang is not None else ""
            path = os.path.join(directory, base + suffix + EXTENSIONS[fmt])
            dest = os.path.realpath(path)
            identity = file_identity(dest)
            if identity in inputs_by_id:
                raise ValueError(f"output '{path}' would overwrite input '{inputs_by_id[identity]}'. "
                                 "Choose a different output name with -o")
            if identity in destinations:
                raise ValueError(f"outputs '{path}' and '{destinations[identity]}' refer to the same file")
            if os.path.exists(dest):
                if not os.path.isfile(dest):
                    raise ValueError(f"output '{path}' must be a regular file")
                if not os.access(dest, os.W_OK):
                    raise PermissionError(f"output '{path}' is read-only")
            destinations[identity] = path
            jobs.append((fmt, lang, path, dest))
    return jobs


def write_outputs(jobs, blocks, split, framerate, drop_frame, copy_timestamp, quotechar, encoding,
                  *, force_input_drop=None):
    timecodes = blocks
    if copy_timestamp and any(fmt in ("avid", "pr") for fmt, *_ in jobs):
        timecodes = _timecode_blocks(blocks, framerate, drop_frame, force_input_drop=force_input_drop)

    # Stage every requested conversion before replacing any existing output.
    with ExitStack() as stack:
        staging_dirs = {}
        staged = []
        for fmt, lang, path, dest in jobs:
            captions = timecodes if fmt in ("avid", "pr") else blocks
            if lang is not None:
                captions = split_blocks(captions, lang, split)
            if fmt == "avid":
                lines = write_amc(captions)
            elif fmt == "pr":
                lines = write_pr(captions)
            elif fmt == "csv":
                lines = write_csv(captions, quotechar)
            elif fmt == "srt":
                lines = write_srt(captions, framerate, copy_timestamp, drop_frame)
            else:
                lines = [f"# {os.path.splitext(path)[0]}\n\n"] + write_md(captions)

            directory = os.path.dirname(dest)
            if directory not in staging_dirs:
                staging_dirs[directory] = stack.enter_context(TemporaryDirectory(dir=directory))
            temp = os.path.join(staging_dirs[directory], str(len(staged)))
            with open(temp, "w", encoding=encoding, newline="" if fmt == "csv" else None) as f:
                f.writelines(lines)
            if os.path.exists(dest):
                os.chmod(temp, os.stat(dest).st_mode)
            staged.append((temp, dest))
            print(f"\nWriting to {path}\n\n----------------Start of File----------------")
            print("".join(lines), end="")
            print("----------------End of File----------------")

        for temp, dest in staged:
            os.replace(temp, dest)


def quote_option(value, operation):
    if value == "PROMPT":
        default = CSV_QUOTE_IN if operation == "read" else CSV_QUOTE_OUT
        try:
            value = input(f"Enter {operation} quote character [{default}]: ").strip() or default
        except EOFError:
            raise ValueError(f"specify a CSV {operation} quote character") from None
    if value is not None and (len(value) != 1 or value in "\r\n"):
        raise ValueError(f"the CSV {operation} quote character must be a single non-newline character")
    return value


def confirm(prompt, *, default_on_eof=False):
    while True:
        try:
            answer = input(prompt).strip().lower()
        except EOFError:
            if default_on_eof:
                return False
            raise ValueError("answer y or n to confirm the conversion") from None
        if answer in ("", "n", "y"):
            return answer == "y"


def convert(args):
    if args.input_files:
        inputs = args.input_files
        if args.output_file or (args.input_file and args.output_file_flag):
            raise ValueError("use -i for each input and specify the output only once")
        output = args.output_file_flag or args.input_file
    else:
        inputs = [args.input_file] if args.input_file else []
        if args.output_file and args.output_file_flag:
            raise ValueError("specify the output only once")
        output = args.output_file_flag or args.output_file

    if not 1 <= len(inputs) <= 2:
        raise ValueError("specify one input, or two inputs with -i for combine mode")
    if len(inputs) == 2 and not output:
        raise ValueError("an output name is required for combine mode")
    if not output and not args.outputformat:
        raise ValueError("specify an output name or -of")
    if args.splitmulti is not None and args.splitmulti < 1:
        raise ValueError("--splitmulti must be positive")
    if args.copytimestamp and args.fromtimecode != args.totimecode:
        raise ValueError("--copytimestamp is incompatible with timecode alignment")

    formats = list(dict.fromkeys(args.outputformat)) if args.outputformat else [format_from_path(output, "-of")]
    txt_types = args.inputformat or []
    txt_count = sum(os.path.splitext(path)[1].lower() == ".txt" for path in inputs)
    if len(txt_types) > 1 and len(txt_types) != txt_count:
        raise ValueError("supply one -if per .txt input, or one -if for all .txt inputs")
    overrides = iter(txt_types)
    sources = []
    for path in inputs:
        override = None
        if txt_types and os.path.splitext(path)[1].lower() == ".txt":
            override = txt_types[0] if len(txt_types) == 1 else next(overrides)
        fmt = format_from_path(path, "-if", override)
        with open(path, encoding=args.decoder) as f:
            sources.append((fmt, f.readlines()))

    quote_in = quote_option(args.quoteread, "read")
    quote_out = quote_option(args.quotewrite, "write") or CSV_QUOTE_OUT
    framerate = frame_rate(args.framerate) if args.framerate is not None else 25
    messages = []
    srt_sources = [lines for fmt, lines in sources if fmt == "srt"]
    if srt_sources and (not args.copytimestamp or len(inputs) == 2):
        detected, ok = detect_framerate(chain.from_iterable(srt_sources))
        if args.framerate is None:
            framerate = detected
            messages.append(f"Auto-detected framerate: {detected}fps" if ok else
                            f"Could not detect framerate, defaulting to {detected}fps")
        elif ok and detected != framerate:
            messages.append(f"Warning: auto-detected {detected}fps, used {rate_name(framerate)}fps")
    passthrough = (args.copytimestamp and len(inputs) == 1
                   and not {"avid", "pr"}.intersection(formats)
                   and (bool(srt_sources) or not args.offsetseconds))
    if passthrough and args.framerate is not None:
        messages.append("Warning: --framerate is ignored for timestamp passthrough")
    elif not passthrough and not messages:
        messages.append(f"Used framerate: {rate_name(framerate)}fps")

    # Inspect cue endpoints before choosing a numbering mode for generated labels.
    tracks = [read_blocks(fmt, lines, framerate, drop_frame=False, copy_timestamp=True, quotechar=quote_in)
              for fmt, lines in sources]
    marked = any(has_drop_marker(value) for track in tracks for b in track
                 for value in (b.timecode_in, b.timecode_out))
    marked = marked or has_drop_marker(args.fromtimecode) or has_drop_marker(args.totimecode)
    force_input_drop = args.dropframe
    supports_drop = frame_rate(framerate) in DROP_COUNTS
    if supports_drop and not (marked or force_input_drop or args.copytimestamp):
        force_input_drop = confirm("Use drop-frame timecode (y/n, default n)? ", default_on_eof=True)
    output_drop = force_input_drop or marked
    if output_drop and not supports_drop and not passthrough and (force_input_drop or args.framerate is not None):
        raise ValueError("drop-frame timecode requires -r 29.97 or -r 59.94 (30000/1001 or 60000/1001)")

    offset_frames = 0
    if not args.copytimestamp:
        # Each anchor identifies a physical frame in its source notation.
        offset_frames = (timecode_to_frames(args.totimecode, framerate, force_input_drop)
                         - timecode_to_frames(args.fromtimecode, framerate, force_input_drop))
    split = args.splitmulti or 1
    jobs = output_paths(inputs, output, formats, split, args.fromtimecode, args.totimecode,
                        framerate, args.offsetseconds)
    if not args.copytimestamp:
        tracks = [_timecode_blocks(track, framerate, output_drop, force_input_drop=force_input_drop)
                  for track in tracks]
    if len(tracks) == 2:
        tolerance = tolerance_to_frames(args.tolerance, framerate)
        for track in tracks:
            set_frame_numbers(track, framerate, force_input_drop)
        blocks, overlaps = merge_blocks(*tracks, framerate, output_drop, tolerance)
        messages.extend(overlaps)
    else:
        blocks = tracks[0]

    if args.copytimestamp and "srt" in formats:
        if any(not is_timestamp(value) for b in blocks for value in (b.timecode_in, b.timecode_out)):
            raise ValueError("SRT output with --copytimestamp requires timestamp fields (HH:MM:SS,mmm)")
    if args.copytimestamp and (any(fmt in ("avid", "pr") for fmt, _ in sources)
                               or any(fmt in ("avid", "pr") for fmt in formats)):
        if not confirm("--copytimestamp has no effect on Avid/PR formats. Continue (y/n, default n)? "):
            return

    if offset_frames or args.offsetseconds:
        # An integer SRT estimate or the default 25 cannot determine the width of a DF gap.
        offset_rate = None if output_drop and not supports_drop and args.framerate is None else framerate
        clamped = offset_blocks(blocks, args.offsetseconds, offset_rate, force_input_drop, offset_frames=offset_frames)
        if clamped:
            messages.append(f"Warning: {clamped} time value(s) clamped at 00:00:00 after applying offsets")
    if args.splitmulti:
        width = max((len(b.lines) for b in blocks), default=1)
        if width > split:
            messages.append(f"Warning: data has {width} languages, splitting into {split} files. "
                            "Excess lines joined")

    write_outputs(jobs, blocks, split, framerate, output_drop, args.copytimestamp, quote_out, args.decoder,
                  force_input_drop=force_input_drop)
    for message in messages:
        print(message)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("input_file", nargs="?")
    parser.add_argument("output_file", nargs="?")
    parser.add_argument("-i", "--input", action="append", dest="input_files")
    parser.add_argument("-o", "--output", dest="output_file_flag")
    parser.add_argument("-tl", "--tolerance", default="0")
    parser.add_argument("-s", "--offsetseconds", type=int, default=0, help="shift the displayed clock by whole seconds")
    parser.add_argument("-if", "--inputformat", action="append", choices=EXTENSIONS)
    parser.add_argument("-of", "--outputformat", action="append", choices=EXTENSIONS)
    parser.add_argument("-m", "--splitmulti", type=int)
    parser.add_argument("-r", "--framerate", metavar="FPS", help="playback rate as a decimal or ratio (e.g. 30000/1001)")
    parser.add_argument("-f", "--fromtimecode", default="00:00:00:00", help="source frame for timecode alignment")
    parser.add_argument("-t", "--totimecode", default="00:00:00:00", help="target frame for timecode alignment")
    parser.add_argument("-df", "--dropframe", action="store_true",
                        help="force drop-frame numbering, including for colon-written sources and anchors")
    parser.add_argument("-c", "--copytimestamp", action="store_true")
    parser.add_argument("-D", "--decoder", default="utf-8-sig")
    parser.add_argument("-qr", "--quoteread", nargs="?", const="PROMPT")
    parser.add_argument("-qw", "--quotewrite", nargs="?", const="PROMPT")
    args = parser.parse_args(argv)
    try:
        convert(args)
    except (ValueError, OSError, LookupError, csv.Error) as err:
        parser.error(str(err))


if __name__ == "__main__":
    main()
