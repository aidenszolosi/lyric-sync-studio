# ADR 0001 — Local runtime and worker boundary

Status: Accepted for M0

Use a managed Python 3.12 development environment. The Rust process owns local project files and talks to the Python process through UTF-8 JSON Lines over stdio. Use versioned envelopes, correlation IDs and declared capabilities. Start with a lightweight Rust crate so the engine and protocol can be validated before introducing a webview. Use FFmpeg/ffprobe executables for local media decoding. Keep installer and Python sidecar distribution open for M3.

PyTorch can execute the pinned CTC checkpoint directly with local safetensors. The CPU environment is the reproducible baseline. A matching CUDA build and a successful live kernel are required before reporting GPU inference. Keep the model cache independent from package installation.

- [Tauri sidecar packaging and target triples](https://v2.tauri.app/develop/sidecar/)
- [Tauri Windows prerequisites](https://v2.tauri.app/start/prerequisites/)
- [PyTorch version and CUDA indexes](https://pytorch.org/get-started/previous-versions/)
