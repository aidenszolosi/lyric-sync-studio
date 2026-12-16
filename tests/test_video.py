import json
import subprocess
import wave

import numpy as np
import pytest

from lyric_sync.audio import find_tool
from lyric_sync.errors import LyricSyncError
from lyric_sync.project import create_draft
from lyric_sync.video import lyric_scenes, render_video


def call(command):
    return subprocess.run(command, check=True, capture_output=True).stdout


def video_tools():
    ffmpeg, ffprobe = find_tool("ffmpeg"), find_tool("ffprobe")
    if not ffmpeg or not ffprobe or b" ass " not in call([ffmpeg, "-hide_banner", "-filters"]):
        pytest.skip("FFmpeg with libass and FFprobe is required")
    if b" libx264 " not in call([ffmpeg, "-hide_banner", "-encoders"]):
        pytest.skip("FFmpeg with libx264 is required")
    return ffmpeg, ffprobe


def frame(ffmpeg, destination, seconds, width, height):
    data = call([ffmpeg, "-v", "error", "-ss", str(seconds), "-i", str(destination), "-frames:v", "1",
                 "-f", "rawvideo", "-pix_fmt", "rgb24", "-threads", "1", "pipe:1"])
    return np.frombuffer(data, dtype=np.uint8).reshape(height, width, 3)


def write_tone(audio, samples):
    with wave.open(str(audio), "wb") as stream:
        stream.setparams((1, 2, 16_000, 0, "NONE", ""))
        stream.writeframes(samples.astype("<i2").tobytes())


def test_short_lyric_gaps_stay_visible_and_long_gaps_release_the_stage():
    lines = [dict(start_ms=start, end_ms=end) for start, end in
             ((500, 900), (1500, 2700), (10000, 11400), (12500, 13500))]
    scenes = lyric_scenes(lines, 14800, 6000)
    assert [(first, after) for first, after, *_ in scenes] == [
        (0, 1500), (1500, 3500), (9350, 12500), (12500, 14800),
    ]
    assert scenes[1][2:] == (lines[0], lines[1], lines[2])
    assert [(first, after) for first, after, *_ in lyric_scenes(lines[2:], 22000, 6000)] == [
        (9350, 12500), (12500, 14300),
    ]
    assert lines[1] == {"start_ms": 1500, "end_ms": 2700}


def test_video_uses_master_timing_for_preview_and_preserves_source(tmp_path):
    ffmpeg, ffprobe = video_tools()
    audio = tmp_path / "test ['song'] å.wav"
    write_tone(audio, 8192 * np.sin(np.arange(32_000) * (2 * np.pi * 440 / 16_000)))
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

    def lyric_frame(seconds):
        return frame(ffmpeg, destination, seconds, 540, 960)[400:560, 20:520]

    def highlight(image):
        return (image[:, :, 1] > 210) & (image[:, :, 0] < 190) & (image[:, :, 2] > 155)

    lead = lyric_frame(0.2)
    first = lyric_frame(0.55)
    second = lyric_frame(0.9)
    assert lead.max() > 160
    assert np.count_nonzero(highlight(lead)) == 0
    assert first.max() > 160
    assert np.count_nonzero(highlight(first)) > 30
    assert np.count_nonzero(np.any(first != second, axis=2)) > 100
    saved = destination.read_bytes()
    with pytest.raises(LyricSyncError, match="new .mp4"):
        render_video(project, audio, destination, layout="landscape", palette="ink", allow_partial=True)
    assert destination.read_bytes() == saved
    assert audio.read_bytes() == original


def test_video_renders_context_album_cover_and_audio_motion(tmp_path):
    ffmpeg, ffprobe = video_tools()
    if b" showfreqs " not in call([ffmpeg, "-hide_banner", "-filters"]):
        pytest.skip("FFmpeg with the audio spectrum filter is required")
    audio, cover, tagged = (tmp_path / name for name in ("tone.wav", "cover.png", "recording.m4a"))
    t = np.arange(16_000 * 13) / 16_000
    samples = np.where((t >= 1) & (t < 2),
                       10_000 * (np.sin(2 * np.pi * 440 * t) + np.sin(2 * np.pi * 780 * t)), 0)
    write_tone(audio, samples)
    call([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=0xC04638:s=128x128",
          "-frames:v", "1", "-threads", "1", "-update", "1", str(cover)])
    call([ffmpeg, "-v", "error", "-i", str(audio), "-i", str(cover), "-map", "0:a:0", "-map", "1:v:0",
          "-c:a", "aac", "-c:v", "copy", "-disposition:v:0", "attached_pic",
          "-metadata", "title=Evening Song", "-metadata", "artist=Test Artist", "-metadata", "album=Night Album", str(tagged)])
    master = tagged.read_bytes()
    project, _ = create_draft(tagged, "Previous line\nCurrent line\nNext line\nAfter the break", "en")
    for line, start, end in zip(project["lines"], (500, 1600, 3500, 12000), (900, 2600, 4000, 12800), strict=True):
        line.update(start_ms=start, end_ms=end, state="aligned", source="manual")
    destination = tmp_path / "artwork-preview.mp4"
    render_video(project, tagged, destination, layout="landscape", palette="midnight", preview_at=0)
    tags = json.loads(call([ffprobe, "-v", "error", "-show_entries", "format_tags=title,artist,album",
                            "-of", "json", str(destination)]))["format"]["tags"]
    assert (tags["title"], tags["artist"], tags["album"]) == ("Evening Song", "Test Artist", "Night Album")
    active = frame(ffmpeg, destination, 1.9, 960, 540)
    gap = frame(ffmpeg, destination, 3.08, 960, 540)
    long_pause = frame(ffmpeg, destination, 7.1, 960, 540)
    cover_region = active[170:250, 116:180]
    assert cover_region[:, :, 0].mean() > 130 and cover_region[:, :, 1].mean() < 105
    assert active[176:205, 400:921].max() in range(110, 190)
    assert active[340:374, 400:921].max() in range(110, 190)
    assert active[247:300, 400:921].max() > 200
    assert gap[247:300, 400:921].max() > 200
    assert long_pause[176:374, 400:921].max() < 100
    assert np.count_nonzero(active[455:482, 85:875, 1] > 155) > 100
    assert active[455:482, 85:875, 1].mean() > long_pause[455:482, 85:875, 1].mean()
    assert tagged.read_bytes() == master
