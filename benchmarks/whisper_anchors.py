"""Opt-in acoustic phrase hints from a local, verified Whisper checkpoint."""

import math
from time import perf_counter

from lyric_sync.anchors import ObservedWord
from lyric_sync.audio import file_sha256
from lyric_sync.text import WORD, normalize

MODEL = "openai/whisper base.en"
CHECKSUM = "25a8566e1d0c1e2231d1c762132cd20e0f96a85d16145c3a00adf5d1ac670ead"


def transcribe(samples, checkpoint, device):
    import torch
    import whisper

    if file_sha256(checkpoint) != CHECKSUM:
        raise ValueError("This experiment requires the official Whisper base.en checkpoint.")
    started = perf_counter()
    model = whisper.load_model(str(checkpoint), device=device)
    try:
        result = model.transcribe(samples, language="en", word_timestamps=True, fp16=device == "cuda",
                                  verbose=None, temperature=0, condition_on_previous_text=False)
    finally:
        del model
        if device == "cuda":
            torch.cuda.empty_cache()
    observations = []
    for segment in result["segments"]:
        for word in segment.get("words", []):
            matches = WORD.findall(word["word"])
            if len(matches) != 1:
                continue
            first, after = word["start"], word["end"]
            if not math.isfinite(first) or not math.isfinite(after) or not 0 <= first < after:
                continue
            observations.append(ObservedWord(normalize(matches[0]), round(first / 0.02), round(after / 0.02)))
    return observations, {
        "model": MODEL, "weights_sha256": CHECKSUM, "device": device,
        "observed_words": len(observations), "runtime_seconds": round(perf_counter() - started, 3),
    }
