"""Render a lyric video locally from a saved alignment and its master audio."""

import json
import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from unicodedata import combining, east_asian_width

import numpy as np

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
LONG_PAUSE_MS = 6_000
LEAD_IN_MS = 650
TAIL_MS = 800


@dataclass(frozen=True)
class VideoDesign:
    width: int
    height: int
    artwork: bool

    @property
    def portrait(self):
        return self.width < self.height

    @property
    def lyric_x(self):
        return round(self.width * (0.687 if self.artwork and not self.portrait else 0.5))

    @property
    def lyric_rows(self):
        rows = (0.49, 0.608, 0.732) if self.artwork and self.portrait else (0.357, 0.508, 0.661)
        return tuple(round(self.height * row) for row in rows)

    @property
    def lyric_margins(self):
        if self.artwork and not self.portrait:
            return round(self.width * 0.434), round(self.width * 0.06)
        margin = round(self.width * 0.09)
        return margin, margin

    @property
    def cover(self):
        size = round(min(self.width, self.height) * (0.27 if self.portrait else 0.364))
        x = (self.width - size) // 2 if self.portrait else round(self.width * 0.091)
        y = round(self.height * (0.128 if self.portrait else 0.246))
        return x, y, size

    @property
    def spectrum(self):
        width = round(self.width * (0.70 if self.portrait else 0.818))
        return ((self.width - width) // 2, round(self.height * 0.843),
                width, round(min(self.width, self.height) * 0.058))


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


def lyric_scenes(cues, duration, long_pause_ms):
    """Use display intervals without changing the recorded word or line times."""
    scenes = []
    for index, line in enumerate(cues):
        previous = cues[index - 1] if index else None
        following = cues[index + 1] if index + 1 < len(cues) else None
        onset, finish = line["start_ms"], line["end_ms"]
        previous_end = previous["end_ms"] if previous else 0
        next_start = following["start_ms"] if following else duration
        if onset - previous_end > long_pause_ms:
            if previous is None:
                start = max(0, onset - LEAD_IN_MS)
            else:
                prev_gap = onset - previous_end
                lead = min(LEAD_IN_MS, max(0, (prev_gap - 100) // 2))
                start = max(previous_end, onset - lead)
        else:
            start = onset if previous else 0
        if next_start - finish > long_pause_ms:
            if following is None:
                end = min(duration, finish + TAIL_MS)
            else:
                next_gap = next_start - finish
                tail = min(TAIL_MS, max(0, (next_gap - 100) // 2))
                end = min(duration, finish + tail)
        else:
            end = next_start
        scenes.append((start, end, previous, line, following))
    return scenes


def fit_lyric(text, size, width):
    # Keep unusually long lines within their row and preserve normal lyric sizes.
    widest = max(map(len, text.split()), default=0)
    return max(round(size * 0.57), min(size, round(width / max(len(text) * 0.34, widest * 0.66, 1))))


def fit_credit(text, size, width):
    units = 0.0
    for index, char in enumerate(text):
        units += 0 if combining(char) else (1.02 if east_asian_width(char) in {"W", "F"} else 0.65)
        if (units + 0.85) * size > width:
            return text[:index].rstrip() + "…"
    return text


def video_ass(scenes, design, highlight, karaoke, metadata, duration):
    width, height = design.width, design.height
    header, styles = ASS_HEADER.split("Style: Lyrics,", 1)
    events_header = styles[styles.index("\n\n[Events]"):]
    header = header.replace("PlayResX: 1920", f"PlayResX: {width}").replace("PlayResY: 1080", f"PlayResY: {height}")
    scale = min(width, height)
    margin_l, margin_r = design.lyric_margins
    font_size = round(scale * (0.067 if design.portrait else 0.072))
    context_size = round(font_size * 0.61)
    body_width = width - margin_l - margin_r
    def style(name, size, primary, secondary, bold, left_margin, right_margin):
        return (f"Style: {name},Arial,{size},&H00{bgr(primary)},&H00{bgr(secondary)},"
                f"&H40121212,&H80000000,{bold},0,0,0,100,100,0,0,1,{scale / 720:.2f},0,5,{left_margin},{right_margin},0,1")

    styles = [
        style("Lyrics", font_size, highlight, "E5EAF2", -1, margin_l, margin_r),
        style("Context", context_size, "8996A8", "8996A8", 0, margin_l, margin_r),
        style("Title", round(scale * 0.037), "F0F3F7", "F0F3F7", -1, 0, 0),
        style("Credits", round(scale * 0.021), "ADB9C8", "ADB9C8", 0, 0, 0),
    ]
    events = []

    def dialogue(start, end, style_name, text, layer=0):
        events.append(f"Dialogue: {layer},{timestamp(start * 10, digits=2)},{timestamp(end * 10, digits=2)},"
                      f"{style_name},,0,0,0,,{text}")

    first_row, current_row, last_row = design.lyric_rows
    lyric_x = design.lyric_x
    for start_ms, end_ms, previous, line, following in scenes:
        start, end = centiseconds(start_ms), centiseconds(end_ms)
        for other, y in ((previous, first_row), (following, last_row)):
            if other is not None:
                size = fit_lyric(other["text"], context_size, body_width)
                dialogue(start, end, "Context",
                         rf"{{\pos({lyric_x},{y})\fs{size}}}" + ass_text(other["text"]))
        words = [
            (word, centiseconds(word["start_ms"]), centiseconds(word["end_ms"]))
            for word in line["words"] if word["start_ms"] is not None
            and centiseconds(word["end_ms"]) > centiseconds(word["start_ms"])
        ]
        text = karaoke_text(line["text"], start, words) if karaoke and words else ass_text(line["text"])
        size = fit_lyric(line["text"], font_size, body_width)
        motion = r"\fscx97\fscy97\t(0,180,\fscx100\fscy100)" if end - start > 18 else ""
        dialogue(start, end, "Lyrics", rf"{{\pos({lyric_x},{current_row})\fs{size}{motion}}}" + text, 1)

    if metadata:
        cover_x, cover_y, cover_size = design.cover
        x = width // 2 if design.portrait else cover_x
        y = cover_y + cover_size + round(scale * 0.036) if design.artwork else round(height * 0.097)
        title = " ".join(metadata.get("title", "").split())[:95]
        credits = " · ".join(" ".join(value.split()) for value in
                             (metadata.get("artist", ""), metadata.get("album", "")) if value.strip())[:120]
        available = round(width * (0.28 if design.artwork and not design.portrait else 0.79))
        anchor = 8 if design.portrait else 7
        if title:
            size = round(scale * 0.037)
            dialogue(0, centiseconds(duration), "Title",
                     rf"{{\an{anchor}\pos({x},{y})\q2}}" + ass_text(fit_credit(title, size, available)), 2)
            y += round(scale * 0.047)
        if credits:
            size = round(scale * 0.021)
            dialogue(0, centiseconds(duration), "Credits",
                     rf"{{\an{anchor}\pos({x},{y})\q2}}" + ass_text(fit_credit(credits, size, available)), 2)
    return header + "\n".join(styles) + events_header + "\n".join(events) + "\n"


def write_backdrop(folder, design, background, highlight, visualizer):
    """Paint one reusable frame with a soft palette glow and the artwork matte."""
    width, height = design.width, design.height
    y, x = np.ogrid[0:1:complex(0, height), 0:1:complex(0, width)]
    light = np.exp(-4.5 * ((x - 0.16) ** 2 + (y - 0.79) ** 2)) * 0.12
    ambient = np.exp(-3.4 * ((x - 0.83) ** 2 + (y - 0.04) ** 2)) * 0.33 + 0.65
    base = np.array([int(background[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float32)
    accent = np.array([int(highlight[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float32)
    image = np.clip(ambient[:, :, None] * base + light[:, :, None] * accent, 0, 255).astype(np.uint8)
    if design.artwork:
        cover_x, cover_y, size = design.cover
        edge = max(1, width // 640)
        image[cover_y - edge:cover_y + size + edge, cover_x - edge:cover_x + size + edge] = accent * 0.42
    if visualizer:
        x, y, w, h = design.spectrum
        image[y + h:y + h + max(1, height // 650), x:x + w] = accent * 0.35
    with (folder / "backdrop.ppm").open("wb") as stream:
        stream.write(f"P6\n{width} {height}\n255\n".encode("ascii"))
        stream.write(image.tobytes())


def run_ffmpeg(command, folder, cancel, *, progress=False):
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
        if not process.returncode:
            return None
        diagnostics.seek(0)
        return diagnostics.read(1200).decode("utf-8", errors="replace").strip() or f"Exit {process.returncode}."


def extract_cover(ffmpeg, audio, folder, cancel):
    check_cancel(cancel)
    try:
        probe = subprocess.run([
            executable("ffprobe"), "-v", "error", "-select_streams", "v",
            "-show_entries", "stream=index:stream_disposition=attached_pic", "-of", "json",
            *LOCAL_AUDIO_INPUT, "-i", str(audio),
        ], capture_output=True, check=True, timeout=15)
        streams = json.loads(probe.stdout).get("streams", [])
    except (subprocess.SubprocessError, ValueError):
        return False
    index = next((stream["index"] for stream in streams
                  if stream.get("disposition", {}).get("attached_pic") == 1), None)
    if index is None:
        return False
    result = run_ffmpeg([
        ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-max_pixels", "24000000",
        *LOCAL_AUDIO_INPUT, "-i", str(audio), "-map", f"0:{index}", "-frames:v", "1",
        "-vf", "scale=512:512:force_original_aspect_ratio=increase,crop=512:512",
        "-threads", "1", "-update", "1", "cover.png",
    ], folder, cancel)
    return result is None and (folder / "cover.png").is_file()


def scene_graph(design, start, highlight, visualizer):
    filters = ["[0:v]loop=loop=-1:size=1:start=0,setpts=N/(30*TB),format=yuv420p[canvas]"]
    picture = "canvas"
    if design.artwork:
        x, y, size = design.cover
        filters += [f"[2:v]scale={size}:{size}[cover]", f"[canvas][cover]overlay={x}:{y}[artwork]"]
        picture = "artwork"
    if visualizer:
        x, y, width, height = design.spectrum
        filters += [
            "[1:a:0]asplit=2[audio][spectrum_in]",
            f"[spectrum_in]aformat=channel_layouts=mono,showfreqs=s={width}x{height}:r=30:mode=bar:"
            f"fscale=log:ascale=log:averaging=5:win_size=2048:colors=0x{highlight},"
            "format=rgba,colorkey=0x000000:0.025:0.04[spectrum]",
            f"[{picture}][spectrum]overlay={x}:{y}[reactive]",
        ]
        picture = "reactive"
    # Read lyric events on the master clock, then restore clip-local video time.
    filters.append(f"[{picture}]settb=AVTB,setpts=PTS+{start * 1000},ass=lyrics.ass,setpts=PTS-STARTPTS[video]")
    return ";".join(filters)


def render_video(project, audio, destination, *, layout, palette, karaoke=True, preview_at=None,
                 allow_partial=False, progress=False, cancel=lambda: False, visualizer=True,
                 use_artwork=True, track_details=True, long_pause_ms=LONG_PAUSE_MS):
    width, height = SIZES[layout]
    background, highlight = PALETTES[palette]
    cues, omitted = video_cues(project)
    if not cues:
        raise LyricSyncError("incomplete_video", "Set the start time of at least one lyric line.")
    if preview_at is None and omitted and not allow_partial:
        raise LyricSyncError("incomplete_video", f"{omitted} lyric line(s) would be omitted. Time them or allow a partial video.")
    total = project["audio"]["duration_ms"]
    if not 1000 <= long_pause_ms <= 60_000:
        raise LyricSyncError("invalid_pause", "Choose a lyric pause threshold from 1 to 60 seconds.")
    scenes = lyric_scenes(cues, total, long_pause_ms)
    start = 0
    end = total
    if preview_at is not None:
        if not 0 <= preview_at < total:
            raise LyricSyncError("invalid_preview", "The preview start must be inside the track.")
        start = preview_at
        end = min(total, start + PREVIEW_MS)
        width, height = width // 2, height // 2
        if not any(first < end and after > start for first, after, _, _, _ in scenes):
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
        ffmpeg = executable("ffmpeg")
        artwork = use_artwork and extract_cover(ffmpeg, audio, folder, cancel)
        design = VideoDesign(width, height, artwork)
        metadata = {**project["metadata"]} if track_details else {}
        if track_details and not metadata.get("title", "").strip():
            metadata["title"] = audio.stem
        write_backdrop(folder, design, background, highlight, visualizer)
        (folder / "lyrics.ass").write_text(
            video_ass(scenes, design, highlight, karaoke, metadata, total), encoding="utf-8",
        )
        duration = f"{(end - start) / 1000:.3f}"
        settings = ["-progress", "pipe:1", "-nostats"] if progress else []
        cover_input = ["-i", "cover.png"] if artwork else []
        tags = [argument for key in ("title", "artist", "album") if metadata.get(key, "").strip()
                for argument in ("-metadata", f"{key}={metadata[key]}")]
        command = [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-xerror", *settings,
            "-framerate", "30", "-i", "backdrop.ppm",
            *LOCAL_AUDIO_INPUT, "-ss", f"{start / 1000:.3f}", "-i", str(audio), *cover_input,
            "-filter_complex_threads", "2", "-filter_complex", scene_graph(design, start, highlight, visualizer),
            "-map", "[video]", "-map", "[audio]" if visualizer else "1:a:0", "-map_metadata", "-1", "-map_chapters", "-1",
            *tags, "-t", duration, "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-preset", "veryfast", "-crf", "20", "-threads", "4",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "render.mp4",
        ]
        detail = run_ffmpeg(command, folder, cancel, progress=progress)
        if detail is not None:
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
