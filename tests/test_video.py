import json
import subprocess
import wave

import numpy as np
import pytest

from lyric_sync.audio import find_tool
from lyric_sync.errors import LyricSyncError
from lyric_sync.project import create_draft
from lyric_sync.video import render_video


def call(command):
    return subprocess.run(command, check=True, capture_output=True).stdout


def test_video_uses_master_timing_for_preview_and_preserves_source(tmp_path):
    ffmpeg, ffprobe = find_tool("ffmpeg"), find_tool("ffprobe")
    if not ffmpeg or not ffprobe or b" ass " not in call([ffmpeg, "-hide_banner", "-filters"]):
        pytest.skip("FFmpeg with libass and FFprobe is required")
    if b" libx264 " not in call([ffmpeg, "-hide_banner", "-encoders"]):
        pytest.skip("FFmpeg with libx264 is required")
    audio = tmp_path / "test ['song'] å.wav"
    with wave.open(str(audio), "wb") as stream:
        stream.setparams((1, 2, 16_000, 0, "NONE", ""))
        samples = 8192 * np.sin(np.arange(32_000) * (2 * np.pi * 440 / 16_000))
        stream.writeframes(samples.astype("<i2").tobytes())
    original = audio.read_bytes()
    project, _ = create_draft(audio, "Hello world\nUntimed line", "en")
    line = project["lines"][0]
    line.update(start_ms=900, end_ms=1700, state="aligned", source="manual")
    for word, start in zip(line["words"], (900, 1300), strict=True):
        word.update(start_ms=start, end_ms=start + 300, state="aligned", source="manual")

    destination = tmp_path / "preview.mp4"
    with pytest.raises(LyricSyncError, match="omitted"):
        render_video(project, audio, destination, layout="portrait", palette="midnight")
    assert not destination.exists()
    render_video(project, audio, destination, layout="portrait", palette="midnight", preview_at=500)
    result = json.loads(call([ffprobe, "-v", "error", "-show_streams", "-of", "json", str(destination)]))
    video, track = result["streams"]
    assert (video["codec_name"], video["width"], video["height"]) == ("h264", 540, 960)
    assert track["codec_name"] == "aac"
    assert float(track["duration"]) == pytest.approx(1.5, abs=0.04)

    def frame(seconds):
        data = call([ffmpeg, "-v", "error", "-ss", str(seconds), "-i", str(destination), "-frames:v", "1",
                     "-f", "rawvideo", "-pix_fmt", "rgb24", "-threads", "1", "pipe:1"])
        return np.frombuffer(data, dtype=np.uint8).reshape(960, 540, 3)

    assert frame(0.2).max() < 80
    first = frame(0.55)
    second = frame(0.9)
    assert first.max() > 160
    assert np.count_nonzero(np.any(first != second, axis=2)) > 100
    saved = destination.read_bytes()
    with pytest.raises(LyricSyncError, match="new .mp4"):
        render_video(project, audio, destination, layout="landscape", palette="ink", allow_partial=True)
    assert destination.read_bytes() == saved
    assert audio.read_bytes() == original
