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

An additional end-to-end loopback test imported a plain draft for the CC0 singing fixture, corrected the text and ran the local CPU engine. It aligned 13 of 16 words and all four lines. The service dropped the POST response, and a later lookup verified the outgoing four timed lines and edited lyrics with exactly one POST. No lyrics or audio were sent to the live provider.

The unsigned 0.1.5 Windows installer is 14,072,925 bytes and has SHA-256 `3bfbca4fdc4747776905c95ff05572c89907c0e16f2929f3f426f01d7b302c03`. The packaged LRCLIB engine matched the release commit `bea50f8`.

## 2026-12-16

### Windows 0.1.6 timing and alignment preview

The editor keeps the newest compatible full-mix and separated-vocal timings for the same lyric document, recording and vocal range. It compares both on the master waveform and applies the chosen pass to a line or section. The review queue flags untimed or uncertain lines, gaps of at least six seconds, and pass differences of at least 250 ms. Each queue item can loop its local audio and supports **Accept & Next** with `A`. Shift-click sets a line range. A word range can be retried inside neighboring manual anchors, and a selected repeated section can preview and apply its relative timings at a marked target. The editor adds a focused waveform, adjustable keyboard nudges for either edge and two playhead marks for a word.

The project can link a user-supplied vocal WAV or other supported audio and set the signed offset in milliseconds. Audition switches between master and stem at the master position. Alignment rechecks the stored fingerprint and maps the stem onto the master sample clock. The model runs locally. CPU stays the desktop default. The editor suggests trying vocal separation when the full mix leaves at least three words and at least a quarter of the reference untimed. Those cutoffs are product heuristics and need calibration on more recordings.

A test using real CTC emissions from the licensed singing fixture produced a scoped word retry while keeping surrounding words and lines unchanged. A local test crop with a 17-second stem offset placed the same words at the same master times. The model download test exercised an interrupted transfer, a preserved verified file and a successful retry. The host regression test completed 61 full-mix candidates after a separated pass, interrupted a later job, and applied the earlier separated timing to a selected line while retaining the surrounding manual lines. The app reopens compatible journaled drafts and checks the original audio fingerprint before restoring playback permission.

#### Paired alignment benchmark

The [three-song test set](../benchmarks/README.md#paired-alignment-test-set) uses the published JamendoLyrics human annotations. The desktop host was an Intel i5-11400F with an RTX 3060 (12 GiB, driver 621.47). CPU used the pinned Wav2Vec2 engine and HTDemucs on Windows. CUDA full-mix trials used PyTorch 2.7.0+cu126 separately from the desktop runtime. The table gives absolute error median and P95 for timestamps the models returned, followed by P95 end error. RAM is peak process working set. CUDA figures additionally show peak PyTorch VRAM reservation. Each isolated Wav2Vec2 run includes preprocessing and model setup. CPU separated wall time includes stem extraction.

| Recording type and pass | Timed lines | Timed words | Line onset med / P95 ms | Word onset med / P95 ms | Line / word end P95 ms | Wall s | RAM / VRAM MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Dense R&B · CPU mix | 5/5 | 20/26 | 184 / 1852 | 89 / 918 | 2120 / 991 | 62.1 | 745 / — |
| Dense R&B · CPU vocals | 5/5 | 22/26 | 91 / 152 | 58 / 202 | 1276 / 238 | 117.7 | 1041 / — |
| Dense R&B · CUDA mix | 5/5 | 21/26 | 184 / 2732 | 91 / 2635 | 1112 / 969 | 23.9 | 1017 / 958 |
| Fast delivery · CPU mix | 5/5 | 15/45 | 1409 / 2297 | 1078 / 1718 | 1804 / 1999 | 42.4 | 708 / — |
| Fast delivery · CPU vocals | 5/5 | 26/45 | 104 / 1594 | 219 / 1530 | 851 / 1435 | 79.8 | 1069 / — |
| Fast delivery · CUDA mix | 5/5 | 15/45 | 1409 / 2297 | 1078 / 1718 | 1804 / 1999 | 23.4 | 1018 / 692 |
| Stripped, long intro · CPU mix | 5/5 | 28/28 | 646 / 14257 | 125 / 3217 | 1443 / 1239 | 50.0 | 978 / — |
| Stripped, long intro · CPU vocals | 4/5 | 26/28 | 201 / 582 | 121 / 250 | 169 / 238 | 145.8 | 1048 / — |
| Stripped, long intro · CUDA mix | 5/5 | 28/28 | 646 / 14257 | 125 / 3217 | 1443 / 1239 | 21.7 | 1019 / 954 |
| Indie · CPU mix | 3/5 | 12/40 | 180 / 7465 | 36 / 3823 | 10962 / 3972 | 44.2 | 1089 / — |
| Indie · CPU vocals | 5/5 | 36/40 | 74 / 11938 | 52 / 255 | 1013 / 377 | 175.9 | 1085 / — |
| Indie · CUDA mix | 3/5 | 12/40 | 180 / 7465 | 36 / 3823 | 10962 / 3972 | 27.5 | 993 / 1370 |

Separation increased coverage by 11 words in fast delivery and 24 in the indie excerpt. The stripped excerpt kept two more timed words in the full mix, while the separated pass had a smaller onset tail error. The indie vocals had an almost 12-second P95 line-onset error despite better word coverage. The RTX full-mix trial was 1.6–2.6 times faster than CPU at these excerpt lengths. Dense mix output changed on CUDA and three other excerpts kept the same coverage and timestamps. These short trials do not establish a minimum GPU size or predict review time on a full recording.

#### Singing-specific comparison

The MIT-licensed LyricsAlignment-Multilingual code and its repository checkpoint ran on the same corpus in a scratch environment. The checkout was `ca1a3923d6c8bf7d20eefa1080f3f104a6173d38` and `checkpoint_Baseline` had SHA-256 `d541bde0a0e2759c5eac1ee7b70e06169a2aada504bc2359a98c7de4344d4dfe`. The upstream example expects Python 3.9 and pre-separated vocals. The local experiment used Python 3.12.7, UTF-8 mode on Windows, PyTorch and TorchAudio 2.7.0+cu126, Phonemizer 3.3.0 with eSpeak NG, and a current librosa build. Reference words were phonemized in order without their annotated times. The model's forced decoder returns a timestamp for every word. Coverage here counts those outputs even where the error is several seconds. [Upstream model and code](https://github.com/jhuang448/LyricsAlignment-Multilingual/tree/ca1a3923d6c8bf7d20eefa1080f3f104a6173d38)

All cases returned five timed lines. Word totals match the test set above. Vocal inputs came from the same pinned HTDemucs model and were saved as mono PCM16 WAV before the run. Model wall time here excludes stem extraction. RAM is a running process peak, including earlier excerpts in that run. GPU reservation was reset before each excerpt.

| Recording type and pass | Line onset med / P95 ms | Word onset med / P95 ms | Line / word end P95 ms | Wall s | RAM / VRAM MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Dense R&B · mix | 5365 / 8736 | 2152 / 8774 | 7651 / 8773 | 3.04 | 1095 / 294 |
| Dense R&B · vocals | 103 / 137 | 61 / 140 | 2811 / 705 | 2.81 | 1093 / 294 |
| Fast delivery · mix | 6182 / 7688 | 5828 / 7317 | 6601 / 7286 | 1.55 | 1109 / 294 |
| Fast delivery · vocals | 4057 / 7549 | 1424 / 7317 | 5786 / 7220 | 0.85 | 1100 / 294 |
| Stripped, long intro · mix | 132 / 1986 | 142 / 211 | 635 / 564 | 2.26 | 1123 / 578 |
| Stripped, long intro · vocals | 78 / 186 | 135 / 194 | 1800 / 788 | 1.36 | 1113 / 578 |
| Indie · mix | 12133 / 25733 | 9320 / 15128 | 13186 / 15011 | 3.32 | 1128 / 958 |
| Indie · vocals | 67 / 190 | 40 / 155 | 1313 / 729 | 2.51 | 1124 / 958 |

The singing model was promising on the separated dense and indie recordings. It displaced many fast words by seconds and produced large mix errors on three cases. Wav2Vec2 stays the desktop default while this checkpoint needs broader validation and separate weight licensing review.

The SingAlign model card lists noncommercial checkpoint terms. Its linked toolkit repository returned `Repository not found`. The experiment used the runnable LyricsAlignment-Multilingual checkpoint. Neither alternative is bundled. [SingAlign model card](https://huggingface.co/pymaster/SingAlign)

#### Verification and outstanding gates

- `uv run --locked --extra tags pytest -q` passed 43 tests. `cargo test --locked` passed eight Rust host tests. The frontend passed nine tests and built in production mode.
- The managed runtime upgrade test started from 0.1.4 and installed 0.1.6 from extracted NSIS resources under `UV_OFFLINE=1`, with Python, the dependencies and FFmpeg available only in the isolated test cache or runtime. The installed runtime reported the engine, tools and model ready.
- The Windows app reached its setup screen against an isolated workspace. Timing review stopwatches for a missed phrase, a whole track and a repeated section are pending. The installer still needs a clean Windows VM install check.

The unsigned x64 NSIS preview is 14,088,155 bytes with SHA-256 `326a4ed8d60fe6424b50b0dea32b15751bec996425b9f3748526ca61acc2ac11`. The extracted alignment engine, setup, publication module and lock file matched the source files.

### Windows 0.1.7 music video and alignment repair

The Music video section renders a local preview and a full-song landscape or portrait MP4 from the saved project. It supports three color palettes, word highlighting, and start-only line timings. Full export asks before omitting untimed lines and writes to a new file. The original audio is fingerprinted and stays read-only. The underlying renderer uses the FFmpeg ASS filter, libx264 and AAC. [Export instructions](EXPORTS.md#lyric-video)

The end-only manual-anchor regression lost a line end when the start was free to move. The updated worker keeps the fixed end with or without new acoustic evidence. The separate installation check found a 0.1.1 desktop and a 0.1.0 managed engine on the default paths. The old worker can report protocol 1 without producing provenance required by the current desktop. The desktop now compares the installed worker version before starting inference and directs mismatches to Setup. The current worker also replayed an exact historically failed local revision in scratch, timing 136 of 175 words and 43 of 51 lines. The original recording hash was unchanged. The old job records were insufficient to identify their original error.

The headless desktop commands exercise the same project store and alignment supervisor using one JSON request at a time. The packaged executable rejected an old worker before inference, created and edited a scratch project, applied a real candidate, and reopened the saved revision. The selected line start moved from 13,250 to 14,120 ms, its manual end stayed at 18,500 ms, and its four words aligned. The neighboring lines were unchanged. [Headless command reference](WORKER_PROTOCOL.md#headless-desktop-commands)

- Python passed 46 tests, including a pixel check for lyrics and highlighting on the correct preview frames. Rust host passed eight tests. The frontend passed nine tests and built in production mode.
- FFprobe verified H.264 and AAC on a 12-second portrait preview and a full 48.7-second landscape export made from the licensed singing fixture.
- The Windows managed setup test upgraded an isolated 0.1.6 runtime to 0.1.7 under `UV_OFFLINE=1` and found the cached alignment model and audio tools ready.
- In-app video playback and a clean Windows VM install remain open. Desktop verification for this slice used the headless executable.

The unsigned x64 installer is 14,149,292 bytes with SHA-256 `cff9d8146a0979d1047323ec31f08ac4e3bcc814aca1fb45285d0589431ceda6`. The extracted desktop executable matched the binary used for the headless test, and the embedded rendering and alignment engine files matched the repository.

### Windows 0.1.8 timing controls and playback

The reported 135-word shortfall came from a saved original-song result that searched the marked 15.586–175.309 second window. It timed 320 of 455 words and 49 of 59 lines. The earlier whole-song search also timed 320 words. A read-only replay from the same saved revision and marked window timed 356 words and 49 lines after isolating vocals. The additional 36 word timings are model estimates. The replay did not change the project database or the recording.

The editor groups the listening window, audio source, search scope and suggested timings under separate labels. It shows result coverage beside the result. The remaining count uses the current edit and excludes locked words and lines. Changing the listening window hides older results until a result for that window is available. The results offer a direct retry with instruments reduced when many words still need timing.

Review navigation seeks without starting playback. A sample plays once, and the transport repeats only when **Repeat selection** is enabled. Saving suggested timings clears a sample or repeat. Regression tests cover query scope, the live untimed-word count and playback boundaries.

Python passed 46 tests, the Rust host passed eight, and the frontend passed 12 and built in production mode. The extracted installer upgraded the isolated 0.1.7 runtime to 0.1.8 with `UV_OFFLINE=1`. Its model and FFmpeg were ready afterward. The installer is 14,172,747 bytes with SHA-256 `8eb562d8b95b3776b2060e2f3b61086f5048e8622e70493df129cb6e136ba09c`. The extracted executable differed from the build only by Tauri's three-byte NSIS bundle marker. The playback checks ran as frontend unit tests.

### Windows 0.1.9 lyric video presentation (fork)

Forked the repository from `base-0.1.8` (`9c40f41`) and completed the upgraded local lyric video presentation. The renderer displays the active lyric alongside its previous and next context lines, clears the lyric area during gaps longer than the configured `--long-pause-ms` threshold (4, 6, or 10 seconds in the UI; 1–60 seconds in CLI), embeds track cover art and title/artist/album metadata when enabled, renders a live FFmpeg `showfreqs` audio spectrum bar, and adds scale-in emphasis on active lines. All visual layers can be toggled in the Music video workspace and CLI (`--no-visualizer`, `--no-artwork`, `--no-track-details`, `--long-pause-ms`).

Resolved three issues in the fork: clamped `lyric_scenes` lead-in and tail padding so scenes never overlap when `--long-pause-ms` is between 1,000 and 1,450 ms and never exceed track duration, switched landscape-with-artwork ASS margins to asymmetric `(margin_l, margin_r)` so long lyrics remain in the right column without overlapping embedded cover art, and included `project.revision` in the desktop preview cache key so saved timing edits never reuse stale preview renders.

- `uv run --locked --extra tags pytest -q`: 49 passed, including tight-pause scene bounds, disabled visual options, portrait artwork, and long-line column margin checks.
- `cargo test --locked`: 8 Rust host tests passed.
- `cargo check --locked -p lyricsync-desktop`: exited 0 for version `0.1.9`.
- `npm ci --no-fund --no-audit`, `npm test`, and `npm run build` in `apps/desktop`: 12 Vitest tests passed and TypeScript + Vite production build succeeded.
- NSIS installer packaging and clean Windows VM install checks were not run for `0.1.9` in this fork.
