"""Explicit MP3 lyrics tagging on a new copy."""

import os
import shutil
import tempfile
from pathlib import Path

from .audio import file_sha256, probe
from .errors import LyricSyncError, check_cancel
from .project import validate


def write_mp3_copy(project, destination, *, audio=None, synchronized=False, cancel=lambda: False):
    validate(project)
    destination = Path(destination)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"Output exists: {destination}")
    source = Path(audio or project["audio"]["path"]).resolve(strict=True)
    if destination.suffix.lower() != ".mp3" or probe(source)["codec"] != "mp3":
        raise LyricSyncError("unsupported_format", "Tag-copy requires an MP3 source and a new .mp3 destination.")
    try:
        from mutagen.id3 import ID3, ID3NoHeaderError, SYLT, USLT
    except ImportError as exc:
        raise LyricSyncError("missing_dependency", "Install optional tag support with uv sync --locked --extra tags.") from exc
    lines = []
    if synchronized:
        lines = [(line["text"], line["start_ms"]) for line in project["lines"] if line["text"].strip()]
        if not lines or any(start is None for _, start in lines):
            raise LyricSyncError("incomplete_export", "Synchronized tags need a timestamp for every lyric line.")
        lines = [(("\n" if index else "") + text, start) for index, (text, start) in enumerate(lines)]
    description = "LyricSync Studio"
    language = "eng" if project["metadata"]["language"].lower() == "en" else "und"
    check_cancel(cancel)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".lyricsync-tag-") as temporary:
        staged = Path(temporary) / "copy.mp3"
        shutil.copyfile(source, staged)
        if file_sha256(staged, cancel) != project["audio"]["sha256"]:
            raise LyricSyncError("source_changed", "The selected MP3 differs from the project recording.")
        try:
            tags = ID3(staged)
        except ID3NoHeaderError:
            tags = ID3()
        tags.add(USLT(encoding=3, lang=language, desc=description, text=project["raw_lyrics"]))
        if synchronized:
            tags.add(SYLT(encoding=3, lang=language, desc=description, format=2, type=1, text=lines))
        tags.save(staged, v2_version=4, v1=1)
        with staged.open("r+b") as stream:
            os.fsync(stream.fileno())
        check_cancel(cancel)
        if os.name == "nt":
            staged.rename(destination)
        else:
            os.link(staged, destination)
