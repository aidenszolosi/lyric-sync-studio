"""Lossless internal JSON, verbatim TXT, and standard line-timed LRC."""

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .errors import LyricSyncError, check_cancel
from .project import validate
from . import subtitles

import re

LRC_TIME = re.compile(r"^\[(\d+):([0-5]\d)(?:[.:](\d{1,3}))?\]")
LRC_METADATA = re.compile(r"^\[(ti|ar|al|au|by|offset|length|re|ve):[^\r\n]*\]$", re.IGNORECASE)
UNTIMED = "[untimed] "


@dataclass(frozen=True)
class LrcLine:
    text: str
    start_ms: int | None


def parse_lrc(document):
    lines = []
    header = True
    for text in re.split(r"\r\n|\n|\r", document):
        if match := LRC_TIME.match(text):
            fraction = (match[3] or "").ljust(3, "0")
            timestamp = (int(match[1]) * 60 + int(match[2])) * 1000 + int(fraction)
            lines.append(LrcLine(text[match.end():], timestamp))
            header = False
        elif header and LRC_METADATA.fullmatch(text):
            if text.lower().startswith("[offset:") and text[8:-1].strip() not in {"0", "+0", "-0"}:
                raise LyricSyncError("unsupported_lrc", "Apply the nonzero LRC offset before reusing it as a reference.")
        else:
            lines.append(LrcLine(text.removeprefix(UNTIMED), None))
            header = False
    return lines


def render(project, format, partial=False):
    validate(project)
    if format == "json":
        return json.dumps(project, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    if format == "txt":
        return project["raw_lyrics"]
    if format in subtitles.FORMATS:
        return subtitles.render(project, format)
    if format != "lrc":
        raise LyricSyncError("unsupported_format", f"Unsupported export format {format!r}.")
    metadata = project["metadata"]
    header = [
        f"[{tag}:{clean_value(metadata[key])}]"
        for tag, key in (("ti", "title"), ("ar", "artist"), ("al", "album")) if metadata[key]
    ]
    body = []
    problems = []
    previous = -1
    duration = project["audio"]["duration_ms"]
    for index, line in enumerate(project["lines"], 1):
        if line["start_ms"] is None:
            if line["text"].strip():
                problems.append(f"line {index} is untimed")
                body.append(UNTIMED + line["text"])
            else:
                body.append(line["text"])
            continue
        tick = (line["start_ms"] + 5) // 10
        if tick <= previous or tick * 10 >= duration:
            problems.append(f"line {index} has a rounded timestamp collision or reaches the end of the audio")
            body.append(UNTIMED + line["text"])
            continue
        previous = tick
        minutes, rest = divmod(tick, 6000)
        seconds, hundredths = divmod(rest, 100)
        body.append(f"[{minutes:02}:{seconds:02}.{hundredths:02}]{line['text']}")
    if problems and not partial:
        summary = "; ".join(problems[:4])
        raise LyricSyncError("incomplete_export", f"Strict LRC needs valid line starts: {summary}. Use --partial to keep marked text.")
    return "\n".join(header + body)


def clean_value(value):
    return re.sub(r"[\r\n\]]", " ", value)


def save_new_file(destination: Path, content: str, cancel=lambda: False):
    """Publish a complete UTF-8 file atomically without replacing any destination."""
    destination = Path(destination)
    temp_path = None
    check_cancel(cancel)
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
            temp_path = Path(stream.name)
            stream.write(content.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        check_cancel(cancel)
        if os.name == "nt":
            temp_path.rename(destination)
        else:
            os.link(temp_path, destination)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def save_project_directory(destination, project, cancel=lambda: False):
    destination = Path(destination)
    parent = destination.parent
    project_json = render(project, "json")
    check_cancel(cancel)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"Output exists: {destination}")
    with tempfile.TemporaryDirectory(dir=parent, prefix=".lyricsync-") as staging:
        pending = Path(staging) / "complete"
        pending.mkdir()
        save_new_file(pending / "project.json", project_json, cancel)
        check_cancel(cancel)
        if os.name == "nt":
            pending.rename(destination)
        else:
            destination.mkdir()
            try:
                pending.rename(destination)
            except OSError:
                destination.rmdir()
                raise
    return destination / "project.json"
