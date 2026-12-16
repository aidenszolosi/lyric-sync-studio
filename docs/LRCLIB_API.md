# LRCLIB API review

Reviewed the official Markdown documentation for M0, ahead of implementation in M3.

- Exact lookup uses `GET /api/get` with `track_name`, `artist_name`, `album_name` and duration in seconds. The documented tolerance is ±2 seconds. V1 search uses `GET /api/search`. Search hits may be alternative recordings and require selection.
- Requests identify the app through `User-Agent`. Clients honor `Retry-After` on throttling and service overload.
- Publishing requests a challenge with `POST /api/request-challenge`. The challenge includes a prefix and target and expires after five minutes. `POST /api/publish` accepts a single-use `X-Publish-Token` in `prefix:nonce` form. Documented JSON keys include `trackName`, `artistName`, `albumName`, `duration`, `plainLyrics`, `syncedLyrics` and optional `lyricsfile`.
- `lyricsfile` is YAML in the provider envelope. When present during publication it takes precedence over plain and synced payload fields. `hasWordSync` represents provider data and leaves Wizzly rendering unverified.
- The official LRCGET solver confirms SHA-256 of the prefix followed by the decimal nonce, with a big-endian digest less than or equal to the target. The implementation bounds work and checks cancellation during the proof. [LRCGET challenge solver](https://github.com/tranxuanthang/lrcget/blob/main/src-tauri/src/lrclib/challenge_solver.rs)
- The native publish flow requires rights attestation, an exact outgoing preview, complete reviewed line timing and an additional Windows confirmation. A timeout always leads to a fresh exact lookup before a retry can be considered. The desktop records a local receipt keyed to the approved revision and payload hash.
- Automated tests use an injected transport and make no publish or challenge requests. Wizzly testing is pending an authorized manual workflow.

[LRCLIB API documentation](https://lrclib.net/docs.md)
