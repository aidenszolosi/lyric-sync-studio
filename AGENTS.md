# LyricSync Studio

Follow the attached LYRICSYNC_CODEX_PLAN.md revision 1.0. Its SHA-256 is
`8a9dad1142e7f0c96f706cb912db67ba0b09a1d9c43ea98e6e3034e8cd28e956`.
Use [the milestone checklist](docs/MILESTONES.md) and [implementation status](docs/IMPLEMENTATION_STATUS.md) to resume work.

- Verify each milestone before expanding scope. Test actual acoustic alignment on rights-cleared singing and record coverage alongside timing errors.
- Keep source audio read-only. Treat imported lyrics and paths as local project data. Never publish lyrics, upload audio or edit source metadata without explicit user authorization for that action.
- Keep nullable timing and original Unicode text and line endings. Character offsets count Unicode code points. Track model candidates separately from user revisions.
- Pin verified dependencies and model artifacts. Record model code and weight licenses separately. Model installation is an explicit action. Alignment and tests use local files.
- Keep JSON Lines on worker stdout and diagnostics on stderr. Rust owns project persistence and worker supervision. Keep file paths and process spawning out of generic webview commands.
- Run `uv run --locked pytest` and `cargo test --locked` from the repository root. Record environment, exact commands, results and known limitations in the status document.
