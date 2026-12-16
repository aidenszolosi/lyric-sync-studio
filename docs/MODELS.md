# Model registry

## English Wav2Vec2 CTC baseline

| Item | Value |
| --- | --- |
| Checkpoint | `facebook/wav2vec2-base-960h` |
| Immutable revision | `22aad52d435eb6dbaf354bdad9b0da84ce7d6156` |
| Weights | `model.safetensors`, 377,607,901 bytes, SHA-256 `8aa76ab2243c81747a1f832954586bc566090c83a0ac167df6f31f0fa917d74a` |
| Weights license | Apache-2.0 on the upstream model card |
| Runtime code | Transformers (Apache-2.0), PyTorch (BSD-3-Clause), NumPy (BSD-3-Clause). The worker uses the installed Transformers model implementation and local safetensors. |
| Native signal | English, mono 16 kHz float-32, 20 ms frame stride |
| CPU | Windows x64 PyTorch CPU build, four intra-op threads |
| GPU | Verified PyTorch 2.7.0+cu126 on an RTX 3060, using float-32 inference. Peak PyTorch reservation was 1370.0 MiB on a 216.6-second raw mix. |

The model card identifies LibriSpeech speech training. An English singing baseline must be qualified on music separately. The setup command downloads the pinned artifacts explicitly. Production inference reads only integrity-checked local files. Configuration, vocabulary and weights are checked together.

- [Pinned checkpoint and license declaration](https://huggingface.co/facebook/wav2vec2-base-960h/tree/22aad52d435eb6dbaf354bdad9b0da84ce7d6156)
- [Upstream safetensors checksum](https://huggingface.co/facebook/wav2vec2-base-960h/blob/22aad52d435eb6dbaf354bdad9b0da84ce7d6156/model.safetensors)
- [Transformers license](https://github.com/huggingface/transformers/blob/v4.52.3/LICENSE)
- [PyTorch license](https://github.com/pytorch/pytorch/blob/v2.7.0/LICENSE)
- [Published PyTorch CUDA/CPU build combinations](https://pytorch.org/get-started/previous-versions/)
- [NVIDIA driver compatibility table](https://docs.nvidia.com/deploy/cuda-compatibility/minor-version-compatibility.html)

## Optional HTDemucs vocal separation

| Item | Value |
| --- | --- |
| Checkpoint | HTDemucs `955717e8` |
| Weights | `955717e8-8726e21a.th`, 84,141,911 bytes, SHA-256 `8726e21a993978c7ba086d3872e7608d7d5bfca646ca4aca459ffda844faa8b4` |
| Weights distribution | Published by Meta in the upstream model list. No separate checkpoint redistribution grant was identified. Setup fetches the weights on explicit opt-in. |
| Runtime code | Demucs 4.0.1 (MIT) with matching PyTorch and TorchAudio 2.7.0 CPU builds. |
| Audio | 44.1 kHz stereo input, 16 kHz mono vocal output for CTC on the master's timeline |
| Windows desktop | CPU, up to four intra-op threads. Processes five-second center windows with up to one second of context on either side. |

Setup verifies the published hash prefix against the downloaded artifact and pins the full digest above. The worker checks that digest and uses weights-only loading with an allowlist for the pinned archive's architecture metadata. [Demucs checkpoint list](https://github.com/facebookresearch/demucs/blob/v4.0.1/demucs/remote/files.txt), [Demucs license](https://github.com/facebookresearch/demucs/blob/v4.0.1/LICENSE), [TorchAudio 2.7.0 compatibility](https://docs.pytorch.org/audio/2.7.0/installation.html), [PyTorch weights-only loading](https://docs.pytorch.org/docs/2.7/notes/serialization.html#torch-load-with-weights-only-true)

## Candidates reviewed

LyricsAlignment-MTL and its multilingual successor publish MIT-licensed repositories. The multilingual example uses phonemization, pretrained checkpoints, separated vocal input and CUDA. Keep adaptation pending a separate checkpoint/data rights review, dependency port and a raw-versus-stem benchmark. The English CTC approach needs neither a separator nor an ASR transcript to run the initial spike.

- [LyricsAlignment-MTL code and inference](https://github.com/jhuang448/LyricsAlignment-MTL)
- [Multilingual model and example](https://github.com/jhuang448/LyricsAlignment-Multilingual)
- [Known-text CTC reference](https://docs.pytorch.org/audio/stable/tutorials/forced_alignment_tutorial.html)
