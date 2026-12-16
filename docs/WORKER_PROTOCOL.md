# Worker protocol version 1

Start `python -m lyric_sync.worker` over local stdio. Rust owns the process and sends newline-terminated UTF-8 JSON. The message limit is 65,536 bytes. Diagnostics go to stderr. Every request has `v`, `id`, `method` and object `params`. Replies reuse the ID and include exactly one of `result` or `error`. An unparseable request without a usable ID returns `id: null`.

| Method | Parameters | Result |
| --- | --- | --- |
| `hello` | empty object | Protocol version, installed engine version, methods and capabilities |
| `ping` | empty object | `{"alive":true}` |
| `align` | `job_id`, `manifest_path` | Running job acknowledgement |
| `cancel` | `job_id` | Cancellation requested acknowledgement |

The host enables jobs by configuring an existing `--job-root` in the worker process arguments. Model directory may also be set at startup. Each canonical UUID job directory contains `manifest.json` and a local UTF-8 reference lyrics file. The manifest uses `v: 1`, absolute canonical `audio` and `lyrics` paths, optional `stem` and `stem_offset_ms`, and optional `language` and `device`. Rust supplies these from locally selected files and is responsible for validating candidates against the corresponding project revision before applying a result.

Desktop jobs also provide the canonical path to `snapshot.json` inside that job directory. The worker checks its project schema, reference text and audio fingerprint. It uses the snapshot's vocal range and manual or locked timings to constrain editable words before decoding the CTC path. Manifests without a snapshot retain the original untimed-reference workflow.

A desktop manifest can set `separate_vocals: true` to run the optional local HTDemucs model over the selected vocal interval before CTC. This mode requires a snapshot. The worker reports the separator's provenance and sets the candidate signal to `separated_vocals`. Model installation is handled by Setup.

Events include `v`, original `id`, `job_id` and `event`. Progress carries a stage and fractional progress or null for indeterminate work. The terminal event is `result` (complete `alignment.json`), `cancelled` or `failed`. The worker accepts one active alignment at a time and responds to heartbeats during inference. Cancellation is cooperative at decode/model chunk/alignment checkpoints. Transport events may interleave with replies. Closing stdin signals cancellation and waits for the active thread to finish.

The Windows desktop starts the worker in a Job Object and retains its handle through completion. It checks that the installed engine version matches the desktop before sending the alignment request. It enforces heartbeat, overall and cancellation deadlines and validates the result against the selected recording, reference text and database revision. A workspace lock prevents simultaneous desktop writers. On startup the host marks jobs left running in a previous session as interrupted.

## Headless desktop commands

The desktop executable accepts one local JSON request using `--automation <workspace> <request.json> <new-report.json>`. It runs headlessly over local files and uses the same database lock, source fingerprint checks, worker supervisor, candidate validation and revision checks as the windowed app. Use a scratch workspace for regression tests. Close the windowed app before opening the same workspace.

| Action | Request fields |
| --- | --- |
| `doctor` | None. Reports app and engine versions, FFmpeg and cached model status. |
| `list` | None. Lists workspace projects. |
| `create` | `audio`, `lyrics` paths. Creates a draft from the source recording and text. |
| `import` | `file` path to a project snapshot. |
| `inspect` | `project_id`. Returns the saved snapshot and available alignment passes. |
| `save` | `file` path to an edited snapshot and `expected_revision`. The snapshot revision must be the next revision. |
| `align` | `project_id`, optional `signal` (`mix`, `separated_vocals`, `vocal_stem`) and optional `selection`. Returns a candidate UUID. |
| `apply` | `project_id`, `candidate_id` and optional `lines` array of line UUIDs. Saves the timings as a new revision. |

A selection uses `first_line_id`, `last_line_id` and optional `first_word_id`, `last_word_id`. A report contains `ok`, the result or error, and the stages reached by alignment. Exit status is 0 on success, 1 on request failure, and 2 when arguments or the report destination are unusable. The command refuses to overwrite a report. It uses the normal installed runtime, or `LYRICSYNC_RUNTIME_DIR` / `LYRICSYNC_PYTHON` for an explicit test runtime.

Example after setting `$app` to the built desktop executable and `$workspace` to a scratch directory.

~~~powershell
$request = Join-Path $workspace 'doctor.json'
$report = Join-Path $workspace 'doctor-result.json'
'{"action":"doctor"}' | Set-Content -LiteralPath $request -Encoding utf8
$arguments = @('--automation', ('"{0}"' -f $workspace), ('"{0}"' -f $request), ('"{0}"' -f $report))
Start-Process -FilePath $app -ArgumentList $arguments -WindowStyle Hidden -Wait
Get-Content -LiteralPath $report
~~~
