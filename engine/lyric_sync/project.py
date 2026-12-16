"""Canonical project construction and validation."""

import json
from hashlib import sha256
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from importlib.resources import files
from pathlib import Path
from uuid import uuid4

import numpy as np
from jsonschema import Draft202012Validator, FormatChecker

from .anchors import fixed_line_span, manual_windows
from .audio import RATE, decode, file_sha256, probe
from .backend import AlignmentRequest, Wav2Vec2Backend
from .errors import LyricSyncError, check_cancel
from .separation import SEPARATOR_ID, SEPARATOR_REV, SEPARATOR_SHA256, separate_vocals
from .selection import selected_lines
from .text import LINE_BREAK, parse

SCHEMA = json.loads(files("lyricsync_schema").joinpath("project-v1.json").read_text(encoding="utf-8"))
VALIDATOR = Draft202012Validator(SCHEMA, format_checker=FormatChecker())


def validate(snapshot):
    try:
        json.dumps(snapshot, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise LyricSyncError("invalid_project", "Project values must be finite JSON data.") from exc
    error = next(VALIDATOR.iter_errors(snapshot), None)
    if error:
        location = ".".join(map(str, error.absolute_path)) or "project"
        raise LyricSyncError("invalid_project", f"{location}: {error.message}")
    duration = snapshot["audio"]["duration_ms"]
    if type(duration) is not int or type(snapshot["revision"]) is not int:
        raise LyricSyncError("invalid_project", "Duration and revision must be integers.")
    vocal_bounds(snapshot)
    try:
        created_at = datetime.fromisoformat(snapshot["created_at"])
        if created_at.utcoffset() != timedelta(0):
            raise ValueError()
    except ValueError as exc:
        raise LyricSyncError("invalid_project", "Project creation time must include a UTC offset.") from exc
    lines = snapshot["lines"]
    if LINE_BREAK.split(snapshot["raw_lyrics"]) != [line["text"] for line in lines]:
        raise LyricSyncError("invalid_project", "Stored lines do not match the original lyrics.")
    used = set()
    last_line_end = 0
    for line in lines:
        require_unique(used, line["id"])
        start, end = check_span(line, last_line_end, duration)
        if start is not None:
            last_line_end = end if end is not None else start
        offset = 0
        last_word_end = start or 0
        for word in line["words"]:
            require_unique(used, word["id"])
            first, after = word["char_start"], word["char_end"]
            if (type(first) is not int or type(after) is not int or not offset <= first < after <= len(line["text"])
                    or line["text"][first:after] != word["text"]):
                raise LyricSyncError("invalid_project", f"Invalid Unicode word span for {word['id']}.")
            offset = after
            word_start, word_end = check_span(word, last_word_end, end if end is not None else duration)
            if word_start is not None:
                if start is None or end is None or word_end is None:
                    raise LyricSyncError("invalid_project", "Timed words require complete line and word spans.")
                last_word_end = word_end
    return snapshot


def require_unique(used, item):
    if item in used:
        raise LyricSyncError("invalid_project", f"Repeated document ID {item}.")
    used.add(item)


def check_span(item, lower, upper):
    start, end = item["start_ms"], item["end_ms"]
    if start is None:
        if end is not None or item["state"] != "unmatched":
            raise LyricSyncError("invalid_project", f"Incomplete timing span for {item['id']}.")
    elif (type(start) is not int or not lower <= start < upper or item["state"] == "unmatched"
          or item["source"] is None or (end is None and item["source"] == "model")
          or (end is not None and (type(end) is not int or not start < end <= upper))):
        raise LyricSyncError("invalid_project", f"Invalid, unordered or out-of-bounds timing span for {item['id']}.")
    return start, end


def load_project(path):
    try:
        snapshot = json.loads(path.read_text(encoding="utf-8-sig"))
    except (ValueError, OSError) as exc:
        raise LyricSyncError("invalid_project", f"Unable to read project JSON: {exc}") from exc
    return validate(snapshot)


def vocal_bounds(snapshot):
    bounds = snapshot.get("vocal_range", {})
    start, end = bounds.get("start_ms"), bounds.get("end_ms")
    lower = 0 if start is None else start
    upper = snapshot["audio"]["duration_ms"] if end is None else end
    if type(lower) is not int or type(upper) is not int or not 0 <= lower < upper <= snapshot["audio"]["duration_ms"]:
        raise LyricSyncError("invalid_project", "Vocal start and end must form a positive range inside the recording.")
    return lower, upper


def replace_lyrics(snapshot, lyrics):
    replacement = parse(lyrics)
    if not any(line["words"] for line in replacement):
        raise LyricSyncError("invalid_lyrics", "Supply lyrics with at least one reference word.")
    existing = snapshot["lines"]
    matcher = SequenceMatcher(None, [line["text"] for line in existing], [line["text"] for line in replacement], autojunk=False)
    for operation, old_first, old_after, new_first, new_after in matcher.get_opcodes():
        if operation == "equal":
            replacement[new_first:new_after] = existing[old_first:old_after]
        elif any(line["locked"] or any(word["locked"] for word in line["words"])
                 for line in existing[old_first:old_after]):
            raise LyricSyncError("locked_lyrics", "Unlock the affected lyric before editing or removing it.")
    return validate({**snapshot, "raw_lyrics": lyrics, "lines": replacement, "candidate": None})


def read_signal(path, cancel):
    path = Path(path).resolve(strict=True)
    before = path.stat()
    digest = file_sha256(path, cancel)
    check_cancel(cancel)
    details = probe(path)
    normalized = decode(path, cancel)
    after = path.stat()
    if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
        raise LyricSyncError("source_changed", f"{path.name} changed during import. Try again.")
    received = {
        "sha256": digest, "path": str(path), "duration_ms": (len(normalized) * 1000 + RATE - 1) // RATE,
        "sample_rate": details["sample_rate"], "channels": details["channels"],
    }
    return received, details["tags"], normalized


def create_draft(audio, lyrics, language, cancel=lambda: False, *, allow_empty=False):
    lines = parse(lyrics)
    if not any(line["words"] for line in lines) and not (allow_empty and not lyrics):
        raise LyricSyncError("invalid_lyrics", "Supply lyrics with at least one reference word.")
    asset, tags, samples = read_signal(audio, cancel)
    tags = {key.lower(): value for key, value in tags.items()}
    snapshot = {
        "schema_version": 1, "project_id": str(uuid4()), "revision": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "raw_lyrics": lyrics, "audio": asset, "candidate": None, "lines": lines,
        "metadata": {**{key: tags.get(key, "") for key in ("title", "artist", "album")}, "language": language},
    }
    return validate(snapshot), samples


def align_project(audio, lyrics, model_path, *, language="en", device="cpu", stem=None, stem_offset_ms=0,
                  progress=lambda *_: None, cancel=lambda: False):
    if language.lower() != "en":
        raise LyricSyncError("unsupported_language", "The initial reference aligner supports English (en).")
    if stem is None and stem_offset_ms:
        raise LyricSyncError("invalid_stem", "A stem offset requires --stem.")
    progress("decoding_master", None)
    snapshot, samples = create_draft(audio, lyrics, language, cancel)
    asset = snapshot["audio"]
    warnings = []
    if stem is not None:
        progress("decoding_stem", None)
        asset, _, samples = read_signal(stem, cancel)
        snapshot["stem"] = {**asset, "offset_ms": stem_offset_ms}
        if abs(asset["duration_ms"] - snapshot["audio"]["duration_ms"]) > 250:
            warnings.append("Stem duration differs from master by more than 250 ms. Verify playback sync and offset.")
        if (stem_offset_ms >= snapshot["audio"]["duration_ms"] or stem_offset_ms + asset["duration_ms"] <= 0):
            raise LyricSyncError("invalid_stem", "The stem and master timelines do not overlap with this offset.")
    request = AlignmentRequest(
        samples=samples, lines=snapshot["lines"], audio_sha256=asset["sha256"], language=language, device=device,
        origin_ms=stem_offset_ms, signal="vocal_stem" if stem is not None else "mix",
        master_duration_ms=snapshot["audio"]["duration_ms"],
    )
    candidate = Wav2Vec2Backend(model_path).align(request, progress, cancel)
    candidate.provenance["warnings"].extend(warnings)
    snapshot["candidate"] = candidate.provenance
    check_cancel(cancel)
    return validate(snapshot)


def reset_timing(item):
    item.update(start_ms=None, end_ms=None, state="unmatched", source=None, confidence=None,
                reason="non_vocal_text" if "words" in item and not item["words"] else "not_aligned")
    item.pop("fixed_start", None)
    item.pop("fixed_end", None)


def realign_project(snapshot, model_path, *, audio, device="cpu", separate=False, stem_audio=None, selection=None,
                    progress=lambda *_: None,
                    cancel=lambda: False):
    """Build a candidate on the current revision with manual boundaries as hard constraints."""
    validate(snapshot)
    if snapshot["metadata"]["language"].lower() != "en":
        raise LyricSyncError("unsupported_language", "The initial reference aligner supports English (en).")
    start_ms, end_ms = vocal_bounds(snapshot)
    if end_ms - start_ms < 25:
        raise LyricSyncError("invalid_region", "Choose at least 25 ms of audio between the vocal markers.")
    result = deepcopy(snapshot)
    lines = result["lines"]
    temporary = []
    if selection is not None:
        lines, start_ms, end_ms, temporary = selected_lines(lines, selection, start_ms, end_ms)
    bounds = manual_windows(lines, start_ms, end_ms)
    if not bounds:
        raise LyricSyncError("no_editable_words", "All words are timed manually or locked. Release a word's timing or unlock a line to realign it.")
    for line in lines:
        if line["locked"]:
            continue
        start, end = fixed_line_span(line)
        if start is None and end is None:
            reset_timing(line)
        else:
            line["end_ms"] = end
        for word in line["words"]:
            if word["id"] in bounds:
                reset_timing(word)
    progress("decoding_master", None)
    before = Path(audio).stat() if separate else None
    asset, _, samples = read_signal(audio, cancel)
    if asset["sha256"] != snapshot["audio"]["sha256"] or asset["duration_ms"] != snapshot["audio"]["duration_ms"]:
        raise LyricSyncError("source_changed", "The selected source differs from the original project recording.")
    first = start_ms * RATE // 1000
    after = min(len(samples), end_ms * RATE // 1000)
    signal = "mix"
    signal_sha256 = asset["sha256"]
    if stem_audio is not None:
        if separate or "stem" not in snapshot:
            raise LyricSyncError("invalid_stem", "Choose a verified vocal stem for this project.")
        progress("decoding_vocal_stem", None)
        stem_asset, _, vocals = read_signal(stem_audio, cancel)
        supplied = snapshot["stem"]
        if stem_asset["sha256"] != supplied["sha256"]:
            raise LyricSyncError("source_changed", "The vocal stem changed. Relink the original stem.")
        offset = supplied["offset_ms"] * RATE // 1000
        overlap_start = max(first, offset)
        overlap_end = min(after, offset + len(vocals))
        if overlap_start >= overlap_end:
            raise LyricSyncError("invalid_stem", "The stem does not cover this range. Check its offset.")
        samples = np.zeros(after - first, dtype=np.float32)
        samples[overlap_start - first:overlap_end - first] = vocals[overlap_start - offset:overlap_end - offset]
        signal = "vocal_stem"
        signal_sha256 = stem_asset["sha256"]
    elif separate:
        del samples
        samples = separate_vocals(audio, first=first, after=after, progress=progress, cancel=cancel)
        current = Path(audio).stat()
        if (before.st_size, before.st_mtime_ns, before.st_ino) != (current.st_size, current.st_mtime_ns, current.st_ino):
            raise LyricSyncError("source_changed", "The recording changed during vocal separation. Try again.")
        signal = "separated_vocals"
        signal_sha256 = sha256(samples).hexdigest()
    else:
        samples = samples[first:after]
    request = AlignmentRequest(
        samples=samples, lines=lines, audio_sha256=signal_sha256, signal=signal,
        language=snapshot["metadata"]["language"], device=device,
        origin_ms=start_ms, master_duration_ms=end_ms, manual_windows=bounds,
    )
    candidate = Wav2Vec2Backend(model_path).align(request, progress, cancel)
    if separate:
        candidate.provenance["separator"] = {
            "model": SEPARATOR_ID, "revision": SEPARATOR_REV, "weights_sha256": SEPARATOR_SHA256,
        }
    if stem_audio is not None:
        candidate.provenance["stem_offset_ms"] = snapshot["stem"]["offset_ms"]
        if overlap_start != first or overlap_end != after:
            candidate.provenance["warnings"].append("The supplied vocal stem covers only part of the alignment range.")
    candidate.provenance["vocal_range"] = {"start_ms": start_ms, "end_ms": end_ms}
    candidate.provenance["preserved_words"] = sum(
        word["start_ms"] is not None and word["id"] not in bounds for line in lines for word in line["words"]
    )
    if selection is not None:
        candidate.provenance["selection"] = selection
        for word in temporary:
            word["locked"] = False
    result["candidate"] = candidate.provenance
    check_cancel(cancel)
    return validate(result)


def realign_region(snapshot, model_path, *, first, last, start_ms, end_ms, audio=None, device="cpu",
                   progress=lambda *_: None, cancel=lambda: False):
    validate(snapshot)
    if not 1 <= first <= last <= len(snapshot["lines"]):
        raise LyricSyncError("invalid_region", "Choose a valid, inclusive range of one-based lyric line numbers.")
    if not 0 <= start_ms < end_ms <= snapshot["audio"]["duration_ms"]:
        raise LyricSyncError("invalid_region", "Select a positive window within the master audio.")
    if snapshot["metadata"]["language"].lower() != "en":
        raise LyricSyncError("unsupported_language", "The initial reference aligner supports English (en).")
    result = deepcopy(snapshot)
    lines = result["lines"]
    selected = lines[first - 1:last]
    words = [word for line in selected for word in line["words"]]
    if not words or any(item["locked"] for item in (*selected, *words)):
        raise LyricSyncError("invalid_region", "Select reference lyrics without any locked lines or words in the region.")
    previous = next((line for line in reversed(lines[:first - 1]) if line["start_ms"] is not None), None)
    following = next((line for line in lines[last:] if line["start_ms"] is not None), None)
    lower = (previous["end_ms"] or previous["start_ms"]) if previous else 0
    upper = following["start_ms"] if following else snapshot["audio"]["duration_ms"]
    if start_ms < lower or end_ms > upper:
        raise LyricSyncError("invalid_region", "The selected window crosses timing on a neighboring line.")
    progress("decoding_master", None)
    asset, _, samples = read_signal(audio or snapshot["audio"]["path"], cancel)
    if asset["sha256"] != snapshot["audio"]["sha256"] or asset["duration_ms"] != snapshot["audio"]["duration_ms"]:
        raise LyricSyncError("source_changed", "The selected source differs from the original project recording.")
    for item in (*selected, *words):
        reset_timing(item)
    request = AlignmentRequest(
        samples=samples[start_ms * RATE // 1000:end_ms * RATE // 1000], lines=selected,
        audio_sha256=asset["sha256"], language=snapshot["metadata"]["language"], device=device,
        origin_ms=start_ms, master_duration_ms=end_ms,
    )
    candidate = Wav2Vec2Backend(model_path).align(request, progress, cancel)
    candidate.provenance["region"] = {"first_line": first, "last_line": last, "start_ms": start_ms, "end_ms": end_ms}
    result["candidate"] = candidate.provenance
    result["revision"] += 1
    check_cancel(cancel)
    return validate(result)
