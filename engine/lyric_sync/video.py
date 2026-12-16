"""Render a lyric video locally from a saved alignment and its master audio."""

import os
import subprocess
import tempfile
from pathlib import Path

from .audio import LOCAL_AUDIO_INPUT, executable, file_sha256
from .errors import LyricSyncError, check_cancel
from .subtitles import ASS_HEADER, ass_text, centiseconds, karaoke_text, timestamp

SIZES = {"landscape": (1920, 1080), "portrait": (1080, 1920)}
# Background and highlight use RGB here. ASS takes BGR.
PALETTES = {
    "midnight": ("111827", "A7F3D0"),
    "ink": ("171717", "FFD689"),
    "violet": ("241532", "F5BEF0"),
}
PREVIEW_MS = 12_000


def video_cues(project):
    lyric_lines = [line for line in project["lines"] if line["text"].strip()]
    timed = [line for line in lyric_lines if line["start_ms"] is not None]
    duration = project["audio"]["duration_ms"]
    cues = []
    for index, line in enumerate(timed):
        start = line["start_ms"]
        after = timed[index + 1]["start_ms"] if index + 1 < len(timed) else duration
        end = line["end_ms"]
        if end is None:
            end = min(after, start + 6000)
        if centiseconds(end) > centiseconds(start):
            cues.append({**line, "end_ms": end})
    return cues, len(lyric_lines) - len(cues)


def bgr(rgb):
    return rgb[4:] + rgb[2:4] + rgb[:2]


def video_ass(cues, width, height, highlight, karaoke):
    header, styles = ASS_HEADER.split("Style: Lyrics,", 1)
    events_header = styles[styles.index("\n\n[Events]"):]
    header = header.replace("PlayResX: 1920", f"PlayResX: {width}").replace("PlayResY: 1080", f"PlayResY: {height}")
    scale = min(width, height)
    margin = round(width * 0.09)
    font_size = round(scale * (0.074 if width > height else 0.061))
    style = (
        f"Style: Lyrics,Arial,{font_size},&H00{bgr(highlight)},&H00E6DCDA,"
        f"&H40121212,&H80000000,-1,0,0,0,100,100,0,0,1,{scale / 540:.2f},0,5,{margin},{margin},0,1"
    )
    events = []
    for line in cues:
        start, end = centiseconds(line["start_ms"]), centiseconds(line["end_ms"])
        words = [
            (word, centiseconds(word["start_ms"]), centiseconds(word["end_ms"]))
            for word in line["words"] if word["start_ms"] is not None
            and centiseconds(word["end_ms"]) > centiseconds(word["start_ms"])
        ]
        text = karaoke_text(line["text"], start, words) if karaoke and words else ass_text(line["text"])
        events.append(
            f"Dialogue: 0,{timestamp(start * 10, digits=2)},{timestamp(end * 10, digits=2)},Lyrics,,0,0,0,,{text}"
        )
    return header + style + events_header + "\n".join(events) + "\n"


def render_video(project, audio, destination, *, layout, palette, karaoke=True, preview_at=None,
                 allow_partial=False, progress=False, cancel=lambda: False):
    width, height = SIZES[layout]
    background, highlight = PALETTES[palette]
    cues, omitted = video_cues(project)
    if not cues:
        raise LyricSyncError("incomplete_video", "Set the start time of at least one lyric line.")
    if preview_at is None and omitted and not allow_partial:
        raise LyricSyncError("incomplete_video", f"{omitted} lyric line(s) would be omitted. Time them or allow a partial video.")
    total = project["audio"]["duration_ms"]
    start = 0
    end = total
    if preview_at is not None:
        if not 0 <= preview_at < total:
            raise LyricSyncError("invalid_preview", "The preview start must be inside the track.")
        start = preview_at
        end = min(total, start + PREVIEW_MS)
        width, height = width // 2, height // 2
        if not any(line["start_ms"] < end and line["end_ms"] > start for line in cues):
            raise LyricSyncError("empty_preview", "Choose a preview start near a timed lyric.")
    destination = Path(destination).absolute()
    if destination.suffix.lower() != ".mp4" or destination.exists() or destination.is_symlink():
        raise LyricSyncError("invalid_video_output", "Choose a new .mp4 file.")
    audio = Path(audio).resolve(strict=True)
    audio_state = audio.stat()
    if not audio.is_file() or file_sha256(audio, cancel) != project["audio"]["sha256"]:
        raise LyricSyncError("source_changed", "Relink the original source audio before rendering.")
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".lyricsync-video-") as temporary:
        folder = Path(temporary)
        (folder / "lyrics.ass").write_text(video_ass(cues, width, height, highlight, karaoke), encoding="utf-8")
        # FFmpeg resolves this fixed subtitle filename in our private directory.
        # Video frames enter ASS on the master clock and leave on the clip clock.
        cue_filter = f"settb=AVTB,setpts=PTS+{start * 1000},ass=lyrics.ass,setpts=PTS-STARTPTS"
        duration = f"{(end - start) / 1000:.3f}"
        settings = ["-progress", "pipe:1", "-nostats"] if progress else []
        command = [
            executable("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-xerror", *settings,
            "-f", "lavfi", "-i", f"color=c=0x{background}:s={width}x{height}:r=30",
            *LOCAL_AUDIO_INPUT, "-ss", f"{start / 1000:.3f}", "-i", str(audio),
            "-map", "0:v:0", "-map", "1:a:0", "-map_metadata", "-1", "-map_chapters", "-1",
            "-t", duration, "-vf", cue_filter, "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-preset", "veryfast", "-crf", "20", "-threads", "4",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "render.mp4",
        ]
        check_cancel(cancel)
        with tempfile.TemporaryFile() as diagnostics:
            with subprocess.Popen(command, cwd=folder, stderr=diagnostics,
                                  stdout=None if progress else subprocess.DEVNULL) as process:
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
            if process.returncode:
                diagnostics.seek(0)
                detail = diagnostics.read(1200).decode("utf-8", errors="replace").strip()
                raise LyricSyncError("video_render_failed", f"FFmpeg could not render the video. {detail}")
        final_state = audio.stat()
        if (audio_state.st_size, audio_state.st_mtime_ns) != (final_state.st_size, final_state.st_mtime_ns):
            raise LyricSyncError("source_changed", "The source changed during rendering. Relink the original file.")
        check_cancel(cancel)
        rendered = folder / "render.mp4"
        if os.name == "nt":
            rendered.rename(destination)
        else:
            os.link(rendered, destination)
