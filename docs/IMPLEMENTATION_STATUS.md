# Implementation status

## 2026-12-14

The supplied plan was read in full and verified by SHA-256. The starting folder held empty scratch and deliverables directories. The nearby Downloads `lyrics_sync_app` and `manuscopy` directories are incomplete or empty source trees. `codexBuild/forcedAlignmentGUI` is a separate Python GUI prototype that maps reference words to Faster-Whisper output. Git reported no usable repository in any of these locations. Initialized a fresh Git repository under the task outputs on `lyricsync-core`.

Windows 11 x64 Insider build 26320, Python 3.12.7, FFmpeg 7.1 (Gyan full), Node 24.14.0, npm 11.9.0, Rust/Cargo 1.92.0 MSVC, about 15.7 GiB visible system RAM, and roughly 30 GiB disk free at inventory. NVIDIA reported RTX 3060, driver 621.47 and 12,288 MiB total / 10,213 MiB free at sampling. The global interpreter had PyTorch 2.7.0+cpu, TorchAudio 2.3.1+cu118 (a different PyTorch release), and Transformers 4.52.3. The project requires an isolated runtime and does not import TorchAudio.

See [the checklist](MILESTONES.md) for implementation gates and [the runtime ADR](adr/0001-local-runtime.md) for the initial architecture.

### M0 gate

Selected the pinned English Wav2Vec2 checkpoint as a CPU baseline for M1. On 25.671 seconds (first five lines) of the human-annotated Rxbyn recording, it timed 20/26 reference words (76.9%) and 5/5 lines. Word onset median/P95 error was 89.3/917.6 ms and line onset median/P95 was 184.1/1852.4 ms. Word end median/P95 was 148.4/991.0 ms and line end median/P95 was 260.0/2120.1 ms. Wall time was 77.3 s (3.011 real-time factor, cold run), with 736.3 MiB peak process working set and CPU-only inference on an i5-11400F. This clears the real-inference spike gate. Line accuracy and word coverage missed the proposed quality targets. Treat this adapter as a source of editable candidates and improve quality against a rights-cleared multi-song set in M4. The checkpoint initializes a missing training-mask embedding; eval mode leaves training masking inactive.

| Command | Local result |
| --- | --- |
| `uv lock` and `uv sync --locked` | Exit 0. Installed 34 packages in a new isolated environment. The unrelated global environment failed to import Wav2Vec2 because of a Torch/TorchVision binary mismatch. |
| `python -m lyric_sync.cli doctor --model-dir ../../work/wav2vec2-base-960h` from the isolated interpreter | Exit 0. All model file sizes matched. RTX 3060 compute capability 8.6, 10,072 MiB free at report time. The CPU wheel cannot execute CUDA. |
| `python -m pytest -q` from the isolated interpreter | 3 passed. |
| `cargo test --locked` | 2 passed after correcting the Rust library import name. |
| `cargo run --locked -p lyricsync-host --bin worker-probe -- .venv/Scripts/python.exe` | Exit 0. Rust verified version 1 and heartbeat response from a real subprocess. |
| `python benchmarks/jamendo_spike.py ../../work/jamendo/bad-side.mp3 ../../work/jamendo/annotations_lines_Rxbyn_-_Bad_Side.csv ../../work/jamendo/annotations_words_Rxbyn_-_Bad_Side.csv --first-lines 5 --model-dir ../../work/wav2vec2-base-960h` from the isolated interpreter | Exit 0. See the excerpt results above. |

GitHub Actions is configured for Windows. The isolated environment was created on this existing Windows installation. A clean OS installation, hosted CI, CUDA kernel and VRAM measurements remain unverified. PyTorch publishes CUDA 11.8/12.6/12.8 builds for the selected release; the NVIDIA driver is compatible on paper. A separate CUDA wheel and live run are required to establish runtime compatibility. The [model registry](MODELS.md) identifies the artifacts and licenses. The [LRCLIB API notes](LRCLIB_API.md) capture official endpoint and payload checks before M3. No audio or lyrics were transmitted to any service.

### M1 local core

Python probes and decodes local media with FFmpeg, hashes sources, tokenizes preserved Unicode text, runs reference alignment and validates JSON before writing. Manual draft creation, optional stems, TXT and line-timed LRC are exposed by the CLI. Rust validates the same project format, creates the project database, preserves revisions and rejects stale writes. Alignment jobs now support a host-approved manifest, progress, heartbeat and cancellation over stdio.

| Full recording / device | Timed words | Timed lines | Word onset median / P95 | Line onset median / P95 | Wall |
| --- | ---: | ---: | ---: | ---: | ---: |
| Rxbyn, Bad Side / CPU | 286 / 440 (65.0%) | 70 / 72 | 69.3 / 13,736.6 ms | 117.4 / 15,533.2 ms | 87.7 s before phrase-window pass |
| Rxbyn, Bad Side / RTX 3060 | 287 / 440 (65.2%) | 70 / 72 | 69.6 / 13,735.1 ms | 117.4 / 15,533.2 ms | 31.7 s |
| Cortez, Feel (Stripped) / CPU | 310 / 355 (87.3%) | 42 / 42 | 54.3 / 234.7 ms | 92.6 / 764.6 ms | 145.5 s |

The R&B CPU CLI result with eight phrase-anchor words had the same timing and coverage as the unanchored CPU benchmark. Large repeat/tail errors on that mix remain a quality blocker for unattended use. The stripped mix had 41 phrase-anchor words. Across these three runs, word end median/P95 was 111.6/13,758.6, 112.2/13,753.5 and 102.8/412.0 ms. Line end median/P95 was 531.6/14,489.9, 531.6/14,489.9 and 263.1/1487.5 ms. The denominator includes unmatched reference words. Both tracks are documented in the [benchmark manifest](../benchmarks/README.md).

The CUDA 12.6 check used `torch==2.7.0+cu126` from the official PyTorch index in a scratch directory. A live tensor computation and full local inference succeeded on compute capability 8.6. GPU benchmark real-time factor was 0.146. Peak working set was 1195.1 MiB and PyTorch tracked 861.1 MiB peak CUDA allocation and 1370.0 MiB peak CUDA reservation. Reservation does not include other GPU processes or all driver overhead. The lockfile continues to select the CPU wheel by default.

| Command | Local result |
| --- | --- |
| `uv run --locked pytest -q` | 10 passed including worker cancellation, strict/partial LRC, Unicode/CRLF, invalid inputs and remote playlist rejection. |
| `cargo test --locked` | 4 passed for the core Rust crate, including migration, reopen, stale revisions and timing validation. |
| `lyricsync align --audio <Bad Side MP3> --lyrics <JamendoLyrics reference TXT> --out <new folder> --model-dir <verified cache>` | Exit 0, full track. Project JSON retained 154 unmatched reference words and 2 untimed lines. |
| `lyricsync export --project <saved JSON> --format lrc --partial --out <new LRC>` | Exit 0. `ffprobe -v error -select_streams s -show_entries packet=pts_time -of csv=p=0 <LRC>` read 70 timed packets. |
| `project-store <scratch DB> save <saved JSON> 0` and `project-store <scratch DB> open <project UUID>` | Exit 0. Reopened JSON equaled the Python-exported snapshot after parsing. |
| `lyricsync model-install --model-dir <verified cache>` | Exit 0. Independently rehashed every installed artifact. |

Source separation, automatic stem sync and calibrated confidence remain open. The first desktop editing slice follows M1. LRCLIB and Wizzly are still pending.

## 2026-12-15

### M2 Windows desktop

The Tauri app owns native file pickers, the SQLite workspace, source fingerprint checks and read-only asset permissions. React, Zustand and WaveSurfer use the audio element position for playback and editing. The editor includes lyric text edits, line/word timing controls, locks, nudging, split/merge, offsets, tap, preview, autosave and revision history. The job supervisor keeps the worker and FFmpeg in a Windows Job Object, validates candidates before storage and rejects stale application. Workspaces are selected with `LYRICSYNC_WORKSPACE`. Newly opened snapshots can require relinking before playback because the WebView asset permission is session-scoped.

Windows x64 build verification used the installed Rust 1.92.0 and Node 24.14.0. Tauri dialog 2.9 and its FS dependency require Rust 1.94. The checked lock uses dialog 2.6.0 with its portal feature to avoid the cross-target GTK link conflict and selects FS 2.7.0. Vite and Vitest were updated after npm audit identified development dependency advisories. The latest verified npm audit returned zero advisories.

| Command or workflow | Local result |
| --- | --- |
| `cargo check --locked -p lyricsync-desktop` | Exit 0 once the Windows threading feature was enabled for Job Objects. |
| `npm test` in `apps/desktop` | 4 timeline tests passed with Vitest 5.1.2. |
| `npm audit --audit-level=moderate` in `apps/desktop` | Exit 0, zero advisories. |
| `npm run tauri -- build --debug --no-bundle --ci -- --locked` | Exit 0. Built the unbundled Windows executable. |
| Native WebView2 and SQLite smoke test | Opened and played the CC0 recording, watched the waveform/playhead advance, ran the real CPU worker, applied its 13/16-word candidate, nudged the first line from 14.120 s to 14.170 s, sought to that line and saved revision 3. The SQL readback confirmed the manual timestamp and succeeded job. |
| Native LRC preview and Save As | Preview displayed the corrected 14.17 s timestamp. `ffprobe -v error -select_streams s -show_entries packet=pts_time -of csv=p=0 <native export>` read four cues beginning at 14.170, 18.620, 23.040 and 29.680 s. |
| Native restart and reopen | A fresh app process reopened the scratch library through the native UI, showing revision 3, 13/16 timed words and the retained 14.170 s cue. |

The native smoke recording is WKG-518’s “Happy Birthday To You” CC0 public preview (SHA-256 `30c57f2afd28eb00dec2e86113b84f8c7572f064a306f0a09d54e1486735018e`). Inference, project editing and export were local. [Source and license](https://freesound.org/people/WKG-518/sounds/574342/)

The core editor gate is met for the tested local project. Wider Windows smoke coverage is open for playback-rate changes over long recordings, keyboard combinations, the native cancellation deadline and display scaling. The editor runs the CPU profile, links one master waveform and rechecks asset permission after restart. Optional stems and CUDA are available through the CLI.

### M3 LRCLIB and Windows packages

The exact/search client compares normalized signature and duration, honors bounded `Retry-After` handling, caches by signature in SQLite and lets the user choose a different recording. A read-only lookup with the API documentation’s public example track on the live service returned 20 candidate records. The app sends the track signature after an explicit lookup action.

Publication is a separate workflow with rights attestation, locked reviewed line timing, exact outgoing preview, an existing-record check and native confirmation bound to the saved revision and payload hash. Proof of work uses the official decimal nonce scheme with a deadline and cancellation. The host reserves a receipt before submission, validates its payload hash and checks exact lookup after an ambiguous outcome. Publication and challenge tests use an offline transport. There were no live challenge or publication requests.

| Check | Result |
| --- | --- |
| `uv run --locked pytest -q` | 21 passed after adding provider and publication cases. |
| `cargo test --locked -p lyricsync-host` | 6 passed after adding the publication receipt binding test. |
| `./scripts/package-windows.ps1 -DebugBuild -ArtifactDir <dir> -ScratchDir <scratch>` | Built a Windows x64 NSIS development installer. 7-Zip confirmed it contains the app, runtime source, lockfile, bundled setup script and notices. |
| `./scripts/package-windows.ps1 -ArtifactDir <dir> -ScratchDir <scratch>` | Built a Windows x64 NSIS release installer. |
| `7z x <development installer> -o<scratch>`, then `setup-runtime.ps1 -RuntimeDir <new directory>` with `UV_OFFLINE=1` | Clean managed virtual environment from installer resources using the existing package cache; doctor passed and the real engine aligned 13/16 words with the verified model cache. No system-wide install was performed. |

The installers are unsigned local builds. Clean Windows VM installation and full distribution license review remain open. Wizzly documents LRCLIB lookup for current media; native Wizzly retrieval, seeking, cache behavior and word/LRC compatibility remain untested pending separate authorization for the interoperability recording. [Wizzly documentation](https://github.com/loganmaxx/wizzly#optional-external-network-requests)

### M4 export and targeted correction slice

The CLI and desktop export SRT, WebVTT, enhanced LRC, ASS and TTML1. FFprobe read an identical 18.620 s onset and 3.840 s cue length from SRT, WebVTT and ASS files built from actual final word and line timings. The automated format tests cover Unicode, escaping, XML namespacing, durations beyond one hour and centisecond collisions. Optional Mutagen 1.48.1 tag support verified ID3v2.4 USLT and SYLT on a new MP3 copy with the source hash unchanged.

`lyricsync realign --project <CC0 project> --first-line 2 --last-line 2 --start-ms 18000 --end-ms 22500 --out <new folder>` ran real inference and matched three reference words within the requested window. The revised JSON kept neighboring lines exactly equal and retained the selected line's UUID. Region bounds and locked ranges are checked before model load. See [export semantics](EXPORTS.md).

### M4 paired GPU comparison

Measured both whole recordings on the same RTX 3060 and float-32 Wav2Vec2 CTC runtime, with and without phrase hints from OpenAI Whisper base.en. The benchmark matches ASR phrases against the reference and still requires CTC evidence for output boundaries. The official checkpoint was 145,261,783 bytes with SHA-256 `25a8566e1d0c1e2231d1c762132cd20e0f96a85d16145c3a00adf5d1ac670ead`. Whisper code and weights are MIT. Windows Whisper timing used its slower median/DTW fallbacks because Triton timing kernels did not start.

| Track and configuration | Words timed | Line onset median / P95 | Word onset median / P95 | Wall | Peak CUDA reservation |
| --- | ---: | ---: | ---: | ---: | ---: |
| Bad Side, baseline | 287/440 (65.2%) | 117.4 / 15,533.2 ms | 69.6 / 13,735.1 ms | 9.1 s | 1370 MiB |
| Bad Side, Whisper anchors | 281/440 (63.9%) | 108.4 / 25,885.6 ms | 70.3 / 26,042.3 ms | 19.8 s | 1390 MiB |
| Feel (Stripped), baseline | 310/355 (87.3%) | 92.6 / 764.6 ms | 54.3 / 234.7 ms | 8.8 s | 1370 MiB |
| Feel (Stripped), Whisper anchors | 310/355 (87.3%) | 92.6 / 764.6 ms | 54.3 / 234.7 ms | 17.0 s | 1390 MiB |

Baseline versus Whisper-anchor line end P95 was 14,489.9/26,712.8 ms on Bad Side and 1487.5/978.7 ms on Feel. Word end P95 was 13,753.5/26,122.3 ms and 412.0/394.9 ms, respectively. Wav2Vec2 remains the default. The experiment did not improve R&B coverage or tail errors. Runtime varied with caches and process startup across runs. [Official Whisper license and checkpoint](https://github.com/openai/whisper/tree/v20250625)

Remaining quality work is a raw-versus-vocal-stem comparison, a separately cleared singing-specific checkpoint, a broader held-out corpus and calibrated disagreement review. Demucs code is MIT. The reviewed upstream material did not establish independent redistribution terms for the chosen checkpoint. No separation model is bundled. The M4 quality gate is open, and the optional M5 workflow integrations have not started. [Demucs project](https://github.com/facebookresearch/demucs)

### Final local verification

- `uv run --locked --extra tags pytest -q` passed 28 Python tests.
- `cargo test --locked` passed 6 Rust tests, and `cargo check --locked -p lyricsync-desktop` passed on Windows.
- `npm test` passed 4 desktop timeline tests. `npm run build` succeeded and `npm audit --audit-level=moderate` reported zero advisories.
- Rebuilt and extracted the development and release installers. The release files contain the new format code and optional tag setup. A release-archive runtime refresh under `UV_OFFLINE=1` imported Mutagen 1.48.1 and produced a WebVTT file whose four timestamped cues were read by FFprobe.
- Release installer SHA-256 `97c52c7a781cc333ce23e5aa54fc1363661c8064a7305b6b0dbe40175dc56824`.
- Development installer SHA-256 `c3224c96f10352e488ed13054b10e208916ded556e27f7247101bc546e2de275`.

### Windows 0.1.1 first-run setup

The 0.1.0 package included a PowerShell bootstrap and relied on a preinstalled audio toolchain. The 0.1.1 app provisions its locked CPU runtime from the installer resources with bundled uv 0.5.2, using an app-local Python installation and virtual environment. It uses FFmpeg and FFprobe from the app directory or PATH. If either is missing, Setup downloads the pinned 119,467,219-byte Windows essentials archive, verifies its SHA-256 and extracts the two executables. [uv 0.5.2 release](https://github.com/astral-sh/uv/releases/tag/0.5.2), [Gyan FFmpeg 9.1 release](https://github.com/GyanD/codexffmpeg/releases/tag/9.1)

Manual setup installs the runtime and audio tools. Alignment setup additionally verifies or downloads the four artifacts for the existing 378 MB Wav2Vec2 model revision. The Setup dialog shows progress and can retry a failed download. Align opens Setup when the model is missing, including when a same-size damaged artifact fails the engine's checksum check. [Pinned Wav2Vec2 checkpoint](https://huggingface.co/facebook/wav2vec2-base-960h/tree/22aad52d435eb6dbaf354bdad9b0da84ce7d6156)

The native `packaged_first_run` test exercised the same provisioning routine used by the app against resources extracted from the NSIS build. It started with empty runtime, model and uv caches and a PATH without Python, uv, FFmpeg or FFprobe. Manual mode installed Python 3.12.7, PyTorch 2.7.0+cpu, Transformers 4.52.3 and FFmpeg/FFprobe 9.1. It left the model absent. Alignment setup downloaded the model and the installed engine timed 13 of 16 reference words in the CC0 singing fixture. The full test took 370 seconds on this Windows host, including downloads and inference.

A second check changed one byte of the cached `config.json` while preserving its size. The engine's hash check detected the damage and setup restored the original file.

The Python suite passed 31 tests. The Rust host passed 6 tests and the frontend passed 4 tests plus its production build. The unsigned 0.1.1 installer was checked by extracting its packaged resources. It is 14,027,583 bytes and has SHA-256 `ef5ae9d4c800fb0836fcbf67b60bf36282effc82af5109613894a0e95a41b10e`. A separate clean Windows VM installation remains open.

### Windows 0.1.2 timing controls and anchored realignment

The editor stores optional vocal start and end markers in each project. They constrain the next alignment to that part of the audio. The waveform displays the markers and the selected line or word. Dedicated playhead controls mark boundaries without a numeric entry step. Line selection keeps the current playhead position, and each timestamp offers a separate seek control. Starting a line with `T` advances the selection.

Manually timed words are fixed by identity and exact milliseconds. Locked timing also takes precedence. The worker derives hard CTC frame windows for the remaining words and rounds window edges inward to prevent crossing an anchor. An explicit line start stays fixed while the engine may estimate its end until the user sets it. Timing edits may clear estimates that conflict with the new manual span. Locked and manual timings require an explicit adjustment when they conflict. The editor can release word or line anchors for a later pass.

The worker's real protocol test used the local CC0 singing fixture and a vocal interval of 13,825–35,201 ms. It preserved the 14,079 ms line start and two manual word spans exactly. It timed 11 additional words before, between and after the anchors. The project and worker checks covered repeated words, explicit range constraints and legacy projects without markers. Python passed 33 tests, the Rust host passed 7 and the frontend passed 7. The production frontend build succeeded.

The packaged runtime upgrade replaced engine 0.1.0 from the 0.1.1 release with engine 0.1.2 under `UV_OFFLINE=1`, reusing the existing model and audio tools. A second anchored run through the upgraded engine returned the same 11 additional word timings and kept both anchors exact. Both checks used files extracted from the installer and isolated app-data directories.

The unsigned Windows x64 installer is 14,027,260 bytes. Its SHA-256 is `a0f19cd27d2738e8f631584f295ecb03c043835def72b695604960f3434ef95e`. A clean Windows VM installation remains open.

### Windows 0.1.3 vocal separation retry

**Retry with separated vocals** runs HTDemucs locally on the selected vocal range and passes its mono 16 kHz vocal estimate to the same constrained CTC aligner. The first retry offers to install the optional Demucs and TorchAudio packages and the 84 MB checkpoint. The worker reports progress and checks for cancellation between windows. It reads stereo PCM in bounded windows with one second of context, keeps the alignment on the original sample clock and discards the temporary decode. The candidate records the separator revision, checkpoint digest and signal checksum. The source recording and applied project are untouched until the user applies a timing candidate. [HTDemucs release files](https://github.com/facebookresearch/demucs/blob/v4.0.1/demucs/remote/files.txt), [TorchAudio 2.7.0 CPU compatibility](https://docs.pytorch.org/audio/2.7.0/installation.html)

The real local worker test used the same CC0 singing recording, vocal interval and two manual word anchors as the 0.1.2 raw-mix check. The separation retry timed 14 automatic words compared with 11 from the full mix, alongside two manual anchors at their exact timestamps. For the 11 shared automatic words, the median absolute onset change was 0 ms and the maximum was 120 ms. This comparison measures coverage and timing changes on one clip. Evaluation against hand-annotated onsets across a broader set remains open. Python passed 34 tests, the Rust host passed 7 and the frontend passed 7 plus the production build.

The Windows `packaged_vocal_install` test started with the base 0.1.3 runtime and the existing alignment weights. It installed the optional packages and fetched the verified separator through Setup using resources extracted from the release installer. A separate worker check cancelled during HTDemucs inference and returned a cancellation with no timing candidate.

The unsigned Windows x64 installer is 14,039,536 bytes and has SHA-256 `27c1d64cf3be9afebc7cf1b4823d0ecc401856627169d55c4fadd425b2649811`. Its engine files match the tested source. A clean Windows VM installation remains open.

### Windows 0.1.4 LRCLIB import and publication workflow

An audio-first project lets the user look up lyrics using the recording's metadata. The desktop can also search versions of a track, filter for untimed records, preview a result and open it as an editable reference. Plain text takes priority. A synced-only record contributes its text and the editor can align it to the chosen recording. The user can link an imported record when its duration is within two seconds of the local recording. Publication rechecks the exact linked ID and reviewed revision, uses the record's duration and shows the outgoing metadata and lyrics.

The release keeps the public confirmation and rights attestation. The line-start review allows explicit approval of complete line timing even when individual words still need review. Live read-only checks returned one exact and twenty search results for the official documentation's example. A separate smoke test imported an untimed fixture, corrected the text, aligned 12 words with the local Wav2Vec2 engine and verified the synced revision of the original record using an offline publication transport. Python passed 37 tests. The Rust host and frontend passed 7 each, and the production frontend build succeeded. [LRCLIB API](https://lrclib.net/docs)

The extracted Windows installer upgraded an isolated 0.1.3 runtime offline. The existing alignment and separation models were ready afterward. The unsigned installer is 14,036,361 bytes and has SHA-256 `fabb3860149dca8dfb183d51cc93ab51e4125964257471e916453d3e1b6bb10e`. A clean Windows VM installation remains open.

### Windows 0.1.5 LRCLIB release gate

Recording-first search sends title, artist and album through stable LRCLIB v1. A selected result can seed a project after checking the local audio duration and any populated title or artist tags. Plain text opens as an editable reference. Existing synced lines can instead be imported with their exact line starts, including repeated LRC stamps and the declared offset. Publication previews the existing entry beside the new lyrics and track details. The action publishes a new revision because the provider retains earlier revisions. [LRCLIB API](https://lrclib.net/docs)

The host stores the prepared payload before requesting a token. A successful response, a rejection, and a connection loss have distinct outcomes. An interrupted receipt remains available after reopening the project. A read-only check verifies the exact saved payload, using the stable record ID for a linked recording.

The loopback HTTP tests exercised album search, plain-to-synced publication, wrong target identity, an existing synced version, a rejected request and a disconnected POST. After the test service exposed the accepted revision, a GET verified the interrupted submission without a second POST. Python passed 41 tests. The Rust host and frontend passed 7 each. Public write tests used the loopback service.
