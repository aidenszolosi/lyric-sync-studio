# LyricSync Studio

LyricSync Studio aligns lyrics to a recording on Windows, lets you correct line and word timings, and renders lyric videos locally. Download the [latest Windows installer](https://github.com/aidenszolosi/lyric-sync-studio/releases/latest) or see the [implementation status](docs/IMPLEMENTATION_STATUS.md).

If you installed the Windows app, open it and choose **Install and download model** to enable alignment, or **Set up manual editing** to install just the editing tools. [Windows installation guide](docs/WINDOWS_SETUP.md)

## Windows development setup

Install 64-bit Python 3.12.7, uv (setup verified with 0.5.2), FFmpeg and FFprobe on PATH, and Rust 1.92 with the Windows MSVC target. The eventual Tauri build additionally requires Node, the MSVC C++ build tools, a Windows SDK and WebView2. The initial CLI runs on CPU with the checked-in Python lockfile.

```powershell
./scripts/bootstrap.ps1
uv run --no-sync lyricsync doctor
uv run --no-sync lyricsync model-install
uv run --locked pytest
cargo test --locked
cargo run --locked -p lyricsync-host --bin worker-probe -- .venv/Scripts/python.exe
```

`model-install` explicitly downloads about 378 MB from Hugging Face. `--model-dir` or the `LYRICSYNC_MODEL_DIR` environment variable selects the directory. The setup command verifies artifact hashes. Subsequent inference uses local files. See the [model registry](docs/MODELS.md) and [singing benchmark](benchmarks/README.md).

- [Milestone checklist](docs/MILESTONES.md)
- [Project JSON Schema](packages/schema/project-v1.json)

## Align and export locally

```powershell
uv run --no-sync lyricsync align --audio "C:/Music/track.mp3" --lyrics "C:/Music/track.txt" --out ./take-01
uv run --no-sync lyricsync export --project ./take-01/project.json --format lrc --partial --out ./take-01/track.lrc
uv run --no-sync lyricsync export --project ./take-01/project.json --format txt --out ./take-01/track.txt
```

The align command accepts UTF-8 English lyrics or basic LRC as reference text. It keeps unmatched words in JSON with null timings and a reason. Supply `--stem "C:/Music/vocal.wav"` to align from an isolated vocal, and `--stem-offset-ms N` when its first decoded sample corresponds to time `N` on the master. For example, `--stem-offset-ms 250` adds a 250 ms offset to stem-derived estimates. Duration differences are flagged for review. The current decoder limits each inference signal to one hour.

`align --out` takes a new directory whose parent exists. `export --out` takes a new file or sends UTF-8 to stdout when omitted. Writes are staged and refuse to replace existing output. Strict LRC rejects missing line starts and rounding collisions. Use `--partial` to retain affected lines with an explicit `[untimed]` marker. LRC carries centisecond line starts. Keep JSON for original text, line ends, word spans and provenance.

CLI exit codes are 0 for success, 1 for input/setup/runtime failures, 2 for command usage errors and 130 for cancellation. Ctrl+C cancels at the next safe checkpoint. Alignment and export run offline with an installed model.

The Rust host crate owns the SQLite migration and optimistic project revisions. The Windows CLI check can import a generated JSON snapshot with `cargo run --locked -p lyricsync-host --bin project-store -- <db> save <project.json> 0`, where 0 is the expected revision for a new project. The [worker protocol](docs/WORKER_PROTOCOL.md) documents native integration.

For an inaccurate phrase, run `lyricsync realign --project <project.json> --first-line 5 --last-line 8 --start-ms 14500 --end-ms 22300 --out <new directory>`. Line numbers are one-based. The selection must fit between neighboring timed lines and leave locked text outside the range. The result is a new revision that retains original IDs and timings outside the selection. The [export guide](docs/EXPORTS.md) covers subtitle and karaoke formats and optional MP3 tag copies.

## Desktop development build

```powershell
./scripts/dev.ps1
```

Projects default to the Windows app data directory. Set `LYRICSYNC_WORKSPACE` to a different directory before launch to use a separate library and cache.

Click the waveform to place the playhead. Under **Where to listen**, set the start and end of the search window. Under **Find timings**, choose **Original song** or **Isolated vocals**, then search all lyrics or your selection. In **Review timings**, listen to a sample and save suggestions for one line, several lines, or the whole lyric. Isolated vocals uses local HTDemucs and offers an optional setup on first use.

Use **Line start here** and **Line end here** (`S` and `E`) for manual edits. **Tap next line** (`T`) records a start and selects the next line while playback continues. Select a word under **Timing target** to mark its boundaries. Timing searches preserve manual words and locked lines.

Run `npm ci`, `npm test` and `npm run tauri -- build --debug --no-bundle --ci -- --locked` from `apps/desktop` to build and test the unbundled Windows app. It needs WebView2 and the managed Python environment. Set `LYRICSYNC_PYTHON` to that interpreter if launching from another checkout or moving the executable.

Choose **Find recording on LRCLIB** to search before selecting audio, or open **LRCLIB lyrics** from an existing project. Search by title, artist and album. **Show only untimed lyrics** filters for plain-lyrics records. Preview the text and choose **Edit these lyrics**. If synced lyrics are available for the recording, **Import existing timings** brings in their line starts separately. If you link the LRCLIB record on import, publication uses that recording's track details.

To publish synced lyrics, save the suggested timings, open **LRCLIB lyrics**, and review the line starts. Lock the reviewed timings, confirm you have permission to publish, and choose **Prepare publication**. Compare the existing entry with the proposed lyrics and track details, then confirm to publish a new revision. If the result still needs checking, reopen **LRCLIB lyrics** and choose **Check publication**. The app looks up the submitted lyrics again using the saved receipt. Wizzly interoperability is pending a separately authorized manual test.

## Render a lyric video

Open **Music video** from a timed project. Landscape and portrait both show the current lyric between dimmed previous and next lines. Short pauses keep the lyrics visible. Choose how long a pause should be before the lyrics clear, and toggle the audio spectrum, embedded cover art, and track details. Render a short preview before saving the full MP4. [Video export options](docs/EXPORTS.md#lyric-video)
