# Milestone checklist

## M0 — Repository, environment and contracts

- [x] Inventory, ADRs, README, agent instructions, dependency lock, schema and configured CI
- [x] Read-only doctor covering tools, CUDA/VRAM, cache and disk
- [x] Licensed human-singing spike and measured baseline
- [x] Rust/Python handshake and contract fixtures
- [x] Validate isolated Windows setup and record remaining machine-level and CUDA checks

## M1 — Functional local core and CLI

- [x] Probe/decode and source hash, text parsing with span mapping, database migration and canonical JSON
- [x] Reference aligner with cancellation and validation, optional stem, JSON/TXT/LRC
- [x] Document CLI, exit codes, offline mode and output semantics
- [x] Exercise real song, unmatched lyrics, JSON/LRC roundtrip and cancellation safely

## M2 — Desktop editing and persistence

- [x] Tauri and React project library, audio relink, waveform, playback/seek/rate, lyric editor, tap and regions
- [x] Job supervision, progress, cancellation, manual locks, stale candidates, undo/redo, autosave and preview
- [x] Native Windows offline editing, reopen and export gate

## M3 — LRCLIB and MVP delivery

- [x] Read-only exact/search, cache and candidate selection
- [x] Import plain or synced-only lyrics for editing and alignment, with optional publication back to the selected recording
- [x] Mocked prepare/publish, challenge, revision-bound confirmation and receipts
- [x] Windows dev/release packages, in-app runtime and model setup, notices and troubleshooting
- [x] Exercise packaged first-run provisioning and real alignment with empty caches and no prerequisite tools on PATH
- [ ] Verify the installer UI on a clean Windows VM
- [x] Offline regression and Wizzly interoperability marked pending explicit authorization

## M4 — Quality and formats

- [x] Annotated multi-song English baseline, a paired second-model anchor experiment and bounded region realignment
- [x] Desktop retry with locally separated vocals and preserved manual anchors
- [ ] Annotated raw-versus-separated benchmark, singing-specific backend, expanded held-out corpus and uncertainty calibration
- [x] SRT/VTT/ASS/enhanced LRC/TTML and opt-in MP3 tag copies
- [x] Coverage, onset/end accuracy, runtime and memory benchmarks

## M5 — Production ecosystem (optional)

- [ ] Scoped batch queue and non-destructive FLP links
- [ ] Local karaoke preview/render and separately approved remote processing
- [ ] Read-only workspace-scoped MCP with canonical schema
