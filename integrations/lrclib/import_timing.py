"""Convert an explicitly selected LRCLIB LRC into editable line starts."""

import re

from lyric_sync.exporters import LRC_METADATA, LRC_TIME
from lyric_sync.project import replace_lyrics, validate

from .client import ProviderError, Record

OFFSET = re.compile(r"\[offset:\s*([+-]?\d{1,8})\s*\]", re.IGNORECASE)


def timed_snapshot(snapshot, record: Record):
    if record.instrumental or not record.synced:
        raise ProviderError("no_timing", "This LRCLIB record has no synced line timings.")
    raw_rows = re.split(r"\r\n|\n|\r", record.synced)
    offset = 0
    rows = []
    repeats = []
    for row in raw_rows:
        if match := OFFSET.fullmatch(row.strip()):
            offset = int(match[1])
        if LRC_METADATA.fullmatch(row.strip()):
            continue
        starts = []
        while match := LRC_TIME.match(row):
            fraction = (match[3] or "").ljust(3, "0")
            starts.append((int(match[1]) * 60 + int(match[2])) * 1000 + int(fraction))
            row = row[match.end():]
        if starts:
            text = row.removeprefix(" ")
            rows.append((starts[0], text))
            repeats.extend((start, text) for start in starts[1:])
        else:
            rows.append((None, row))
    # Multiple LRC stamps on one line can describe repeated chorus occurrences.
    timed_indices = [index for index, (start, _) in enumerate(rows) if start is not None]
    ordered = sorted((rows[index] for index in timed_indices), key=lambda entry: entry[0])
    for index, entry in zip(timed_indices, ordered):
        rows[index] = entry
    extra = iter(sorted(repeats))
    pending = next(extra, None)
    expanded = []
    for start, text in rows:
        while pending is not None and start is not None and pending[0] < start:
            expanded.append(pending)
            pending = next(extra, None)
        expanded.append((start, text))
    if pending is not None:
        expanded.append(pending)
        expanded.extend(extra)
    rows = expanded
    result = replace_lyrics(snapshot, "\n".join(text for _, text in rows))
    duration = result["audio"]["duration_ms"]
    applied = 0
    for (start, _), line in zip(rows, result["lines"]):
        if start is None or not line["text"].strip():
            continue
        at = start - offset
        if not 0 <= at < duration:
            raise ProviderError("record_mismatch", "A synced timestamp is outside the selected recording.")
        if (line["locked"] or line["source"] == "manual"
                or any(word["locked"] or word["source"] == "manual" for word in line["words"])):
            if line["start_ms"] != at:
                raise ProviderError("locked_lyrics", "Imported timings conflict with a manual or locked line.")
            continue
        for word in line["words"]:
            word.update(start_ms=None, end_ms=None, state="unmatched", source=None,
                        confidence=None, reason="not_aligned")
        line.update(start_ms=at, end_ms=None, state="aligned", source="imported",
                    confidence=None, reason=None)
        applied += 1
    if not applied and not any(line["start_ms"] is not None for line in result["lines"]):
        raise ProviderError("no_timing", "This LRCLIB record has no usable synced line timings.")
    return validate(result)
