# Worker protocol version 1

Start `python -m lyric_sync.worker` over local stdio. Rust owns the process and sends newline-terminated UTF-8 JSON. The message limit is 65,536 bytes. Diagnostics go to stderr. Every request has `v`, `id`, `method` and object `params`. Replies reuse the ID and include exactly one of `result` or `error`. An unparseable request without a usable ID returns `id: null`.

| Method | Parameters | Result |
| --- | --- | --- |
| `hello` | empty object | Protocol version, methods and capabilities |
| `ping` | empty object | `{"alive":true}` |
| `align` | `job_id`, `manifest_path` | Running job acknowledgement |
| `cancel` | `job_id` | Cancellation requested acknowledgement |

The host enables jobs by configuring an existing `--job-root` in the worker process arguments. Model directory may also be set at startup. Each canonical UUID job directory contains `manifest.json` and a local UTF-8 reference lyrics file. The manifest uses `v: 1`, absolute canonical `audio` and `lyrics` paths, optional `stem` and `stem_offset_ms`, and optional `language` and `device`. Rust supplies these from locally selected files and is responsible for validating candidates against the corresponding project revision before applying a result.

Desktop jobs also provide the canonical path to `snapshot.json` inside that job directory. The worker checks its project schema, reference text and audio fingerprint. It uses the snapshot's vocal range and manual or locked timings to constrain editable words before decoding the CTC path. Manifests without a snapshot retain the original untimed-reference workflow.

A desktop manifest can set `separate_vocals: true` to run the optional local HTDemucs model over the selected vocal interval before CTC. This mode requires a snapshot. The worker reports the separator's provenance and sets the candidate signal to `separated_vocals`. Model installation is handled by Setup.

Events include `v`, original `id`, `job_id` and `event`. Progress carries a stage and fractional progress or null for indeterminate work. The terminal event is `result` (complete `alignment.json`), `cancelled` or `failed`. The worker accepts one active alignment at a time and responds to heartbeats during inference. Cancellation is cooperative at decode/model chunk/alignment checkpoints. Transport events may interleave with replies. Closing stdin signals cancellation and waits for the active thread to finish.

The Windows desktop starts the worker in a Job Object and retains its handle through completion. It enforces heartbeat, overall and cancellation deadlines and validates the result against the selected recording, reference text and database revision. A workspace lock prevents simultaneous desktop writers. On startup the host marks jobs left running in a previous session as interrupted.
