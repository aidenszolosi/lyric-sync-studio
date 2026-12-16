"""Command-line entry point."""

import argparse
import json
import signal
import sys
from contextlib import contextmanager
from pathlib import Path
from threading import Event

import numpy as np

from .audio import decode
from .doctor import report
from .errors import Cancelled, LyricSyncError
from .exporters import parse_lrc, render, save_new_file, save_project_directory
from .models import MODEL_ID, MODEL_REV, install, model_directory
from .project import align_project, create_draft, load_project, realign_region, replace_lyrics
from .subtitles import FORMATS as SUBTITLE_FORMATS
from .tags import write_mp3_copy
from .video import LONG_PAUSE_MS, PALETTES, SIZES, render_video

MAX_LYRIC_BYTES = 2 * 1024 * 1024


def read_lyrics(path):
    with path.open("rb") as stream:
        content = stream.read(MAX_LYRIC_BYTES + 1)
    if len(content) > MAX_LYRIC_BYTES:
        raise LyricSyncError("resource_limit", "Reference lyrics must fit within 2 MiB.")
    text = content.decode("utf-8")
    if path.suffix.lower() == ".lrc":
        return "\n".join(line.text for line in parse_lrc(text.removeprefix("\ufeff")))
    return text


@contextmanager
def cancellation():
    requested = Event()
    previous = signal.signal(signal.SIGINT, lambda *_: requested.set())
    try:
        yield requested.is_set
    finally:
        signal.signal(signal.SIGINT, previous)


def log_progress(stage, fraction):
    progress = "" if fraction is None else f" {fraction:.0%}"
    print(f"{stage}{progress}", file=sys.stderr, flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="lyricsync")
    commands = parser.add_subparsers(dest="command", required=True)
    doctor = commands.add_parser("doctor", help="Report local prerequisites and model cache status")
    doctor.add_argument("--model-dir", type=Path, default=model_directory())
    setup = commands.add_parser("model-install", help="Fetch and verify the supported model (~378 MB)")
    setup.add_argument("--model-dir", type=Path, default=model_directory())
    align = commands.add_parser("align", help="Compute a local known-text alignment and write project.json")
    align.add_argument("--audio", required=True, type=Path)
    align.add_argument("--lyrics", required=True, type=Path)
    align.add_argument("--out", required=True, type=Path, help="New output directory")
    align.add_argument("--model-dir", type=Path, default=model_directory())
    align.add_argument("--language", default="en")
    align.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    align.add_argument("--stem", type=Path)
    align.add_argument("--stem-offset-ms", type=int, default=0)
    region = commands.add_parser("realign", help="Realign an unlocked range and retain timings outside the selection")
    region.add_argument("--project", required=True, type=Path)
    region.add_argument("--out", required=True, type=Path)
    region.add_argument("--first-line", required=True, type=int)
    region.add_argument("--last-line", required=True, type=int)
    region.add_argument("--start-ms", required=True, type=int)
    region.add_argument("--end-ms", required=True, type=int)
    region.add_argument("--audio", type=Path, help="Alternate path to the same source recording")
    region.add_argument("--model-dir", type=Path, default=model_directory())
    region.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    export = commands.add_parser("export", help="Render a project as JSON, lyrics, subtitles or karaoke")
    export.add_argument("--project", required=True, type=Path)
    export.add_argument("--format", choices=["json", "txt", "lrc", *SUBTITLE_FORMATS], required=True)
    export.add_argument("--out", type=Path, help="New export file. Defaults to stdout.")
    export.add_argument("--partial", action="store_true", help="Mark untimed or colliding lines in an LRC export")
    video = commands.add_parser("render-video", help="Render a local lyric video with the project audio")
    video.add_argument("--project", required=True, type=Path)
    video.add_argument("--audio", type=Path, help="Alternate path to the original project audio")
    video.add_argument("--out", required=True, type=Path, help="New MP4 file")
    video.add_argument("--layout", choices=SIZES, default="landscape")
    video.add_argument("--palette", choices=PALETTES, default="midnight")
    video.add_argument("--line-only", action="store_true", help="Show each line in one color")
    video.add_argument("--no-visualizer", action="store_true", help="Hide the audio spectrum")
    video.add_argument("--no-artwork", action="store_true", help="Hide embedded cover art")
    video.add_argument("--no-track-details", action="store_true", help="Hide the track title, artist and album")
    video.add_argument("--long-pause-ms", type=int, default=LONG_PAUSE_MS,
                       help="Leave the lyrics area empty during gaps longer than this")
    video.add_argument("--preview-at-ms", type=int, help="Render up to twelve seconds from this position")
    video.add_argument("--allow-partial", action="store_true", help="Omit lines without usable timing")
    video.add_argument("--progress", action="store_true", help="Stream FFmpeg progress records to stdout")
    draft = commands.add_parser("draft", help="Create an untimed local project for manual editing")
    draft.add_argument("--audio", required=True, type=Path)
    draft.add_argument("--lyrics", required=True, type=Path)
    draft.add_argument("--language", default="en")
    draft.add_argument("--allow-empty", action="store_true", help="Create an audio-first project before adding lyrics")
    waveform = commands.add_parser("waveform", help="Return bounded mono waveform peaks for a local audio file")
    waveform.add_argument("--audio", required=True, type=Path)
    edit = commands.add_parser("edit-lyrics", help="Replace reference lyrics while preserving unchanged lines")
    edit.add_argument("--project", required=True, type=Path)
    edit.add_argument("--lyrics", required=True, type=Path)
    tag = commands.add_parser("tag-copy", help="Write lyrics to a new MP3 copy")
    tag.add_argument("--project", required=True, type=Path)
    tag.add_argument("--out", required=True, type=Path)
    tag.add_argument("--audio", type=Path)
    tag.add_argument("--synchronized", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "doctor":
            print(json.dumps(report(args.model_dir), indent=2))
        elif args.command == "model-install":
            print(f"Verifying and installing {MODEL_ID} at {MODEL_REV}.", file=sys.stderr)
            install(args.model_dir, lambda message: print(message, file=sys.stderr, flush=True))
            print(args.model_dir.resolve())
        elif args.command in {"align", "realign"}:
            if args.out.exists() or args.out.is_symlink():
                raise FileExistsError(f"Output exists: {args.out}")
            if not args.out.parent.is_dir():
                raise FileNotFoundError(f"Output parent is missing: {args.out.parent}")
            with cancellation() as cancel:
                if args.command == "align":
                    project = align_project(
                        args.audio, read_lyrics(args.lyrics), args.model_dir, language=args.language,
                        device=args.device, stem=args.stem, stem_offset_ms=args.stem_offset_ms,
                        progress=log_progress, cancel=cancel,
                    )
                else:
                    project = realign_region(
                        load_project(args.project), args.model_dir, first=args.first_line, last=args.last_line,
                        start_ms=args.start_ms, end_ms=args.end_ms, audio=args.audio, device=args.device,
                        progress=log_progress, cancel=cancel,
                    )
                saved = save_project_directory(args.out, project, cancel)
            print(saved)
        elif args.command == "export":
            if args.partial and args.format != "lrc":
                parser.error("--partial applies only to LRC")
            result = render(load_project(args.project), args.format, args.partial)
            if args.out:
                save_new_file(args.out, result)
            else:
                sys.stdout.buffer.write(result.encode("utf-8"))
        elif args.command == "render-video":
            project = load_project(args.project)
            with cancellation() as cancel:
                render_video(project, args.audio or project["audio"]["path"], args.out, layout=args.layout,
                             palette=args.palette, karaoke=not args.line_only, preview_at=args.preview_at_ms,
                             allow_partial=args.allow_partial, progress=args.progress, cancel=cancel,
                             visualizer=not args.no_visualizer, use_artwork=not args.no_artwork,
                             track_details=not args.no_track_details, long_pause_ms=args.long_pause_ms)
        elif args.command == "draft":
            project, _ = create_draft(args.audio, read_lyrics(args.lyrics), args.language, allow_empty=args.allow_empty)
            sys.stdout.buffer.write(render(project, "json").encode("utf-8"))
        elif args.command == "waveform":
            samples = decode(args.audio)
            buckets = np.array_split(samples, min(2400, len(samples)))
            peaks = [round(float(np.max(np.abs(group)).clip(0, 1)), 4) for group in buckets]
            print(json.dumps(peaks, separators=(",", ":")))
        elif args.command == "edit-lyrics":
            updated = replace_lyrics(load_project(args.project), read_lyrics(args.lyrics))
            sys.stdout.buffer.write(render(updated, "json").encode("utf-8"))
        elif args.command == "tag-copy":
            with cancellation() as cancel:
                write_mp3_copy(load_project(args.project), args.out, audio=args.audio,
                               synchronized=args.synchronized, cancel=cancel)
            print(args.out)
    except (KeyboardInterrupt, Cancelled):
        print("Cancelled.", file=sys.stderr)
        return 130
    except (LyricSyncError, OSError, ValueError) as exc:
        print(f"{getattr(exc, 'code', 'input_error')}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
