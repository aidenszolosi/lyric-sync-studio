import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from .errors import LyricSyncError, check_cancel

RATE = 16_000
MAX_SECONDS = 3600
LOCAL_AUDIO_INPUT = [
    "-protocol_whitelist", "file,pipe",
    "-format_whitelist", "aac,aiff,amr,ape,asf,caf,flac,matroska,webm,mov,mp4,m4a,3gp,3g2,mj2,mp3,ogg,wav,w64,wv",
]


def find_tool(name):
    if directory := os.environ.get("LYRICSYNC_FFMPEG_DIR"):
        managed = Path(directory) / (name + ".exe" if os.name == "nt" else name)
        if managed.is_file():
            return str(managed)
    return shutil.which(name)


def executable(name):
    path = find_tool(name)
    if not path:
        raise LyricSyncError("missing_dependency", f"Install {name} and add it to PATH.")
    return path


def file_sha256(path, cancel=lambda: False):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while data := stream.read(1 << 20):
            check_cancel(cancel)
            digest.update(data)
    return digest.hexdigest()


def probe(path):
    path = Path(path).resolve(strict=True)
    if not path.is_file():
        raise LyricSyncError("invalid_audio", "Select a local audio file.")
    command = [
        executable("ffprobe"), "-v", "error", "-select_streams", "a:0",
        "-show_streams", "-show_format", "-of", "json", *LOCAL_AUDIO_INPUT, "-i", str(path),
    ]
    try:
        result = subprocess.run(command, capture_output=True, timeout=30, check=True)
        details = json.loads(result.stdout)
        stream = details["streams"][0]
    except (subprocess.SubprocessError, ValueError, KeyError, IndexError) as exc:
        raise LyricSyncError("invalid_audio", "FFprobe could not read an audio stream from the selected file.") from exc
    return {
        "sample_rate": int(stream["sample_rate"]),
        "channels": int(stream["channels"]),
        "codec": stream["codec_name"],
        "tags": {**details.get("format", {}).get("tags", {}), **stream.get("tags", {})},
    }


@contextmanager
def decoded_pcm(path, cancel, *, rate=RATE, channels=1):
    """Decode the first stream into a seekable, timeline-preserving PCM file."""
    path = Path(path).resolve(strict=True)
    command = [
        executable("ffmpeg"), "-hide_banner", "-nostdin", "-v", "error", "-xerror",
        "-threads", "1", *LOCAL_AUDIO_INPUT, "-i", str(path), "-map", "0:a:0", "-vn", "-sn", "-dn",
        "-t", str(MAX_SECONDS + 1), "-ac", str(channels), "-ar", str(rate),
        "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1",
    ]
    check_cancel(cancel)
    with tempfile.TemporaryFile() as samples, tempfile.TemporaryFile() as diagnostics:
        with subprocess.Popen(command, stdout=samples, stderr=diagnostics) as process:
            try:
                while process.poll() is None:
                    check_cancel(cancel)
                    try:
                        process.wait(timeout=0.1)
                    except subprocess.TimeoutExpired:
                        continue
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
            if process.returncode != 0:
                diagnostics.seek(0)
                detail = diagnostics.read(1000).decode("utf-8", errors="replace").strip()
                raise LyricSyncError("invalid_audio", f"FFmpeg could not decode the audio. {detail}")
        sample_count = samples.seek(0, 2) // (channels * np.dtype("f4").itemsize)
        if not sample_count:
            raise LyricSyncError("invalid_audio", "The audio stream decoded to zero samples.")
        if sample_count > MAX_SECONDS * rate:
            raise LyricSyncError("resource_limit", "The initial aligner accepts recordings up to 60 minutes.")
        samples.seek(0)
        yield samples, sample_count


def decode(path, cancel=lambda: False):
    """Decode the first audio stream to 16 kHz without applying voice activity cuts."""
    with decoded_pcm(path, cancel) as (samples, sample_count):
        decoded = np.fromfile(samples, dtype="<f4", count=sample_count)
        if not np.isfinite(decoded).all():
            raise LyricSyncError("invalid_audio", "The decoded signal has non-finite samples.")
        return decoded
