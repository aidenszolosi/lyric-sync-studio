"""Provision decoding tools and model files for the installed desktop."""

import argparse
import json
import os
import shutil
import sys
import tempfile
import zipfile
from importlib.metadata import version
from pathlib import Path, PurePosixPath
from urllib.request import Request, urlopen

from .audio import file_sha256, find_tool
from .errors import LyricSyncError
from .models import artifact_status, install, model_directory
from .separation import install_separator, separator_dependencies, separator_path, separator_ready

FFMPEG_URL = "https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip"
FFMPEG_SIZE = 119_467_219
FFMPEG_SHA256 = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"
FFMPEG_TOOLS = ("ffmpeg", "ffprobe")


def provision_tools(directory, report):
    if all(find_tool(name) for name in FFMPEG_TOOLS):
        return
    if os.name != "nt":
        raise LyricSyncError("missing_tools", "Install FFmpeg and FFprobe for this platform.")
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="install-", dir=directory) as staging:
        archive = Path(staging) / "ffmpeg.zip"
        request = Request(FFMPEG_URL, headers={"User-Agent": "LyricSync-Studio/0.1"})
        report("Downloading FFmpeg (120 MB)")
        with urlopen(request, timeout=60) as response, archive.open("wb") as stream:
            written = 0
            last_percent = 0
            while block := response.read(1024 * 1024):
                written += len(block)
                if written > FFMPEG_SIZE:
                    raise LyricSyncError("invalid_download", "FFmpeg download exceeded the expected size.")
                stream.write(block)
                percent = written * 100 // FFMPEG_SIZE
                if percent >= last_percent + 5:
                    report(f"Downloading FFmpeg ({percent}%)")
                    last_percent = percent
        if written != FFMPEG_SIZE or file_sha256(archive) != FFMPEG_SHA256:
            raise LyricSyncError("invalid_download", "FFmpeg did not pass its integrity check.")
        report("Installing audio tools")
        stage_binaries(archive, Path(staging))
        for name in FFMPEG_TOOLS:
            (Path(staging) / f"{name}.exe").replace(directory / f"{name}.exe")


def stage_binaries(archive, staging):
    with zipfile.ZipFile(archive) as bundle:
        for name in FFMPEG_TOOLS:
            filename = f"{name}.exe"
            matches = [
                item for item in bundle.infolist()
                if PurePosixPath(item.filename).parts[-2:] == ("bin", filename) and not item.is_dir()
            ]
            if len(matches) != 1:
                raise LyricSyncError("invalid_download", f"FFmpeg archive is missing a unique {filename}.")
            with bundle.open(matches[0]) as source, (staging / filename).open("wb") as destination:
                shutil.copyfileobj(source, destination)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["status", "install"])
    parser.add_argument("--tools-dir", type=Path)
    parser.add_argument("--with-model", action="store_true")
    parser.add_argument("--with-vocals", action="store_true")
    options = parser.parse_args(argv)
    if options.action == "status":
        print(json.dumps({
            "version": version("lyricsync-studio"),
            "tools": all(find_tool(name) for name in FFMPEG_TOOLS),
            "model": all(value == "size_ok" for value in artifact_status(model_directory()).values()),
            "separator_runtime": separator_dependencies(),
            "separator": separator_ready(separator_path()),
        }))
        return 0
    if options.tools_dir is None:
        parser.error("install requires --tools-dir")

    def report(message):
        print(message, file=sys.stderr, flush=True)

    try:
        provision_tools(options.tools_dir, report)
        if options.with_model:
            report("Checking the alignment model")
            install(model_directory(), report)
        if options.with_vocals:
            if not separator_dependencies():
                raise LyricSyncError("separator_setup", "The optional vocal separation packages are missing.")
            report("Checking the vocal separation model")
            install_separator(report)
    except (LyricSyncError, OSError, ValueError, zipfile.BadZipFile) as exc:
        report(str(exc))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
