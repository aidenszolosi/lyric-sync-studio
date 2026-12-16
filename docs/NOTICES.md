# Third-party notices

LyricSync Studio uses third-party libraries covered by their respective licenses. Source and version hashes are recorded in `Cargo.lock`, `apps/desktop/package-lock.json` and `uv.lock`.

- Tauri and its Rust/JavaScript components use MIT or Apache-2.0 licensing. [Tauri license files](https://github.com/tauri-apps/tauri)
- React and Zustand use the MIT license. [React](https://github.com/facebook/react/blob/main/LICENSE), [Zustand](https://github.com/pmndrs/zustand/blob/main/LICENSE)
- Tailwind CSS and WaveSurfer use the MIT license. [Tailwind CSS](https://github.com/tailwindlabs/tailwindcss/blob/main/LICENSE), [WaveSurfer](https://github.com/katspaugh/wavesurfer.js/blob/main/LICENSE)
- The Rust host uses SQLite through rusqlite. [SQLite copyright](https://sqlite.org/copyright.html), [rusqlite license](https://github.com/rusqlite/rusqlite/blob/master/LICENSE)
- First-run setup provisions the managed Python environment with PyTorch and Transformers from the installer's LyricSync source and lockfile. The alignment model downloads when selected in Setup. [PyTorch](https://github.com/pytorch/pytorch/blob/v2.7.0/LICENSE), [Transformers](https://github.com/huggingface/transformers/blob/v4.52.3/LICENSE), [Apache-2.0 checkpoint](https://huggingface.co/facebook/wav2vec2-base-960h/tree/22aad52d435eb6dbaf354bdad9b0da84ce7d6156)
- Optional MP3 tag support uses Mutagen 1.48.1, licensed GPL-2.0-or-later. [Mutagen project and license](https://pypi.org/project/mutagen/1.48.1/)
- Optional vocal separation installs Demucs 4.0.1 (MIT) and TorchAudio 2.7.0 (BSD-2-Clause). Setup fetches HTDemucs weights directly from the upstream release. [Demucs license](https://github.com/facebookresearch/demucs/blob/v4.0.1/LICENSE), [TorchAudio license](https://github.com/pytorch/audio/blob/v2.7.0/LICENSE), [checkpoint listing](https://github.com/facebookresearch/demucs/blob/v4.0.1/demucs/remote/files.txt)
- The Windows installer bundles uv 0.5.2 under its MIT or Apache-2.0 license. Copies are in the installer's `setup-tools` directory. The first-run setup obtains FFmpeg 9.1 Essentials from Gyan's release if FFmpeg and FFprobe are missing. [uv 0.5.2 release](https://github.com/astral-sh/uv/releases/tag/0.5.2), [Gyan FFmpeg 9.1 release](https://github.com/GyanD/codexffmpeg/releases/tag/9.1), [FFmpeg legal and licensing](https://ffmpeg.org/legal.html)
