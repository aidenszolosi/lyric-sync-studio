# Windows setup

1. Run the Windows installer and launch LyricSync Studio.
2. In **Set up LyricSync Studio**, choose **Install and download model** to enable alignment, or **Set up manual editing** to add only the audio tools and runtime.
3. Keep the app open while setup runs. A first-time installation needs internet access for the locked runtime and any missing tools. The English model download is about 378 MB. The app checks the FFmpeg archive and model file hashes.
4. After setup, create or open a project. **Setup** stays available in the window header for installing or repairing the model later.

The installer includes uv and provisions Python in the app's data directory. The app uses an existing working FFmpeg and FFprobe on PATH or downloads a verified copy to that same directory. Once the needed components are installed, the local editing and alignment workflow runs offline.

After upgrading from 0.1.1, choose **Update local engine** in Setup when prompted. Setup will reuse the verified model and audio tools already installed.

The optional MP3 tag-copy CLI uses Mutagen. To add it from the installed folder, use `./setup-runtime.ps1 -InstallTagSupport`. See the [export guide](EXPORTS.md).

Model files, projects, settings and waveform caches use OS application data by default. Set `LYRICSYNC_WORKSPACE` at launch to use a different library directory and `LYRICSYNC_PYTHON` to use a different locked managed interpreter. These environment variables affect only the launched app.

## Troubleshooting

- **The engine, audio tools, or model are missing.** Open **Setup** and choose **Install and download model**. A failed download can be retried from the same screen. Existing verified model files are reused.
- **Audio is unlinked.** Pick the original recording. Relink checks its SHA-256 before giving WebView2 access.
- **CUDA is unavailable.** The desktop uses the CPU lockfile. The verified Windows CUDA configuration for the CLI uses PyTorch 2.7.0+cu126 on the RTX 3060. See the [model registry](MODELS.md).
- **Published status is unknown.** Prepare again to do a fresh exact lookup before considering another attempt. Publication approval covers the displayed payload and saved revision.

## Build for Windows

Run `./scripts/package-windows.ps1` from the repository root to build an unsigned release installer. Use `-DebugBuild` for a development installer and `-ArtifactDir <directory>` to copy the selected installer. The script checks the npm lockfile and invokes the Tauri build with Cargo locked.

A clean OS installation and Wizzly compatibility require separate verification. Local alignment, playback and exports run without LRCLIB once required models are installed.

- [Third-party notices](NOTICES.md)
- [Tauri Windows installer documentation](https://v2.tauri.app/distribute/windows-installer/)
