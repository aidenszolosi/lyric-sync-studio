# English singing spike

Use the local copy of **Bad Side** by **Rxbyn** (CC BY 3.0). JamendoLyrics supplies human annotations. Audio and lyric CSVs can be fetched for evaluation locally. This repository does not bundle that recording or its lyrics.

The files are pinned to JamendoLyrics revision `de188c963fd4539bc769b3feb83582e5a9595e36`. Use the actual MP3 at `subsets/en/mp3/Rxbyn_-_Bad_Side.mp3` and the CSVs under `annotations/lines` and `annotations/words`, both named `Rxbyn_-_Bad_Side.csv`. The audio SHA-256 is `24090af9ca4886bb0551f7c1896c249af3311cce1c585092054ed5c428834d44`.

```powershell
uv run --locked python benchmarks/jamendo_spike.py <audio.mp3> <lines.csv> <words.csv> --first-lines 5
```

Leave out `--first-lines` for a full recording. The excerpt keeps the opening instrumental section and 750 ms after the last selected line. The tool checks annotation alignment by counting line markers and reference words. It reports matched and eligible sample counts alongside error quantiles, plus runtime and peak process working set on Windows. The audio is processed locally.

- [Recording and artist](https://www.jamendo.com/track/1556580/bad-side)
- [Creative Commons Attribution 3.0](https://creativecommons.org/licenses/by/3.0/)
- [Pinned JamendoLyrics dataset tree and license information](https://huggingface.co/datasets/jamendolyrics/jamendolyrics/tree/de188c963fd4539bc769b3feb83582e5a9595e36)
- [JamendoLyrics annotation methodology](https://github.com/f90/jamendolyrics#time-aligned-lyrics-annotations)

## Stripped pop mix

The second recording is **Feel (Stripped)** by **Cortez** (CC BY 3.0) from the same pinned corpus. Use `subsets/en/mp3/Cortez_-_Feel__Stripped_.mp3` (SHA-256 `beefa48e4520bb290e739faa7c0a91e4e7296fb239577966b2129934ccf86b31`) and the corresponding `Cortez_-_Feel__Stripped_.csv` line and word annotations. See the [results and caveats](../docs/IMPLEMENTATION_STATUS.md#m1-local-core). [Jamendo recording](https://www.jamendo.com/track/1481500/feel-stripped)

## Optional second-model comparison

Run the same command with `--device cuda --whisper-base-en <official base.en.pt>` to constrain the CTC search using unique Whisper/reference phrases. The script checks the official checkpoint SHA-256 before loading. The verified isolated experimental packages were `openai-whisper==20250625`, `tiktoken==0.9.0`, `more-itertools==10.7.0`, `numba==0.61.2` and `llvmlite==0.44.0`, alongside the separate PyTorch 2.7.0+cu126 build. Keep these packages on a separate Python import path for the experiment. Use the [official pinned checkpoint URL](https://openaipublic.azureedge.net/main/whisper/models/25a8566e1d0c1e2231d1c762132cd20e0f96a85d16145c3a00adf5d1ac670ead/base.en.pt).

Paired measurements are in the [implementation status](../docs/IMPLEMENTATION_STATUS.md#m4-paired-gpu-comparison). The optional hints stay in the benchmark because they worsened some repeat errors.
