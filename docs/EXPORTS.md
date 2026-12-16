# Timing exports

Project JSON is the archive. It keeps the original text, millisecond timing, explicit nulls and provenance. TXT keeps the raw text and its original line endings.

| Format | Timing and text |
| --- | --- |
| Standard LRC | Centisecond line starts. Strict mode requires each nonblank line to be timed. Use `--partial` to retain missing or colliding lines as marked text. |
| SRT and WebVTT | Millisecond line starts and ends. Empty separators do not become cues. Text markup characters are escaped. |
| Enhanced LRC | Centisecond line starts and inline word starts with a trailing end marker. Text markup characters use HTML entities. This dialect holds the current word until the next tag. |
| ASS | Centisecond line and word timing, with `\k` karaoke spans and explicit silent intervals. Backslashes are separated from source characters by a zero-width marker, and literal braces are escaped for libass. |
| TTML1 | Presentation profile and media time. Paragraph timing is absolute and timed spans use millisecond offsets relative to the paragraph. Untimed text stays in the paragraph. |
| MP3 copy | Optional ID3v2.4 USLT lyrics and SYLT millisecond line starts. Use `--synchronized` to add SYLT. Player display compatibility varies. |

Rich subtitle formats require both boundaries of each nonblank line. Enhanced LRC and ASS require complete word timing. They reject spans that collapse or collide at centisecond resolution. Every format keeps the canonical JSON available for lossless editing.

```powershell
uv run --no-sync lyricsync export --project ./take-01/project.json --format vtt --out ./take-01/captions.vtt
uv sync --locked --extra tags
uv run --no-sync lyricsync tag-copy --project ./take-01/project.json --synchronized --out ./take-01/tagged.mp3
```

The tag command copies the source and verifies its fingerprint before writing tags. It refuses existing destinations. The original recording stays the backup. Optional tag support installs Mutagen separately under its upstream license. [Mutagen ID3 API](https://mutagen.readthedocs.io/en/latest/api/id3_frames.html)

- [SRT reference](https://www.loc.gov/preservation/digital/formats/fdd/fdd000569.shtml)
- [WebVTT specification](https://www.w3.org/TR/webvtt1/)
- [ASS guide](https://github.com/libass/libass/wiki/ASS-File-Format-Guide)
- [TTML1 specification](https://www.w3.org/TR/ttml1/)
