"""Local reference alignment using Wav2Vec2 character emissions."""

import os
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter

import numpy as np

from .audio import RATE
from .anchors import ObservedWord, fixed_line_span, greedy_words, reference_windows
from .ctc import align_tokens
from .errors import LyricSyncError, check_cancel
from .models import MODEL_FILES, MODEL_ID, MODEL_REV, require_model
from .text import normalize

STRIDE = 320
RECEPTIVE_FIELD = 400
MIN_LOG_EVIDENCE = -3.0


@dataclass(frozen=True)
class AlignmentRequest:
    samples: np.ndarray
    lines: list[dict]
    audio_sha256: str
    language: str = "en"
    device: str = "cpu"
    origin_ms: int = 0
    signal: str = "mix"
    master_duration_ms: int | None = None
    anchor_words: tuple[ObservedWord, ...] | None = None
    manual_windows: dict[str, tuple[int, int]] | None = None


@dataclass
class Candidate:
    lines: list[dict]
    provenance: dict


class Wav2Vec2Backend:
    def __init__(self, path: Path):
        self.path = path

    @staticmethod
    def capabilities():
        return {
            "id": MODEL_ID, "revision": MODEL_REV, "languages": ["en"],
            "devices": ["cpu", "cuda"], "input": "mono 16000 Hz", "weight_license": "Apache-2.0",
        }

    def prepare(self, device, cancel):
        import torch
        from transformers import Wav2Vec2ForCTC

        if device not in {"cpu", "cuda"}:
            raise LyricSyncError("unsupported_device", f"Unsupported device {device!r}.")
        if device == "cuda" and not torch.cuda.is_available():
            raise LyricSyncError("unsupported_device", "CUDA is unavailable in this runtime. Use --device cpu.")
        if device == "cpu":
            torch.set_num_threads(min(os.cpu_count() or 1, 4))
        vocab = require_model(self.path, cancel)
        check_cancel(cancel)
        model = Wav2Vec2ForCTC.from_pretrained(
            self.path, local_files_only=True, use_safetensors=True,
        ).eval().to(device)
        return torch, model, vocab

    def align(self, request, progress=lambda *_: None, cancel=lambda: False):
        import torch

        if request.language.lower() != "en":
            raise LyricSyncError("unsupported_language", "The initial reference aligner supports English (en).")
        if len(request.samples) < RECEPTIVE_FIELD:
            raise LyricSyncError("invalid_audio", "The analysis signal is shorter than one model frame.")
        started_at = perf_counter()
        progress("preparing_model", None)
        def run_inference(seconds):
            runtime, model, vocabulary = self.prepare(request.device, cancel)
            return infer(runtime, model, request.samples, request.device, progress, cancel, seconds), vocabulary

        cuda_oom = False
        try:
            emissions, vocab = run_inference(24)
        except torch.cuda.OutOfMemoryError:
            if request.device != "cuda":
                raise
            cuda_oom = True
        if cuda_oom:
            torch.cuda.empty_cache()
            progress("retrying_cuda", None)
            try:
                emissions, vocab = run_inference(8)
            except torch.cuda.OutOfMemoryError as retry_error:
                raise LyricSyncError("insufficient_vram", "CUDA ran out of memory. Retry with --device cpu.") from retry_error
            finally:
                torch.cuda.empty_cache()
        indexed = []
        for line in request.lines:
            for word in line["words"]:
                if request.manual_windows is not None and word["id"] not in request.manual_windows:
                    continue
                text = normalize(word["text"])
                if text and all(c in vocab and c != "|" for c in text):
                    indexed.append((word, text, [vocab[c] for c in text]))
                else:
                    word["reason"] = "unsupported_token"
        words = [tokens for _, _, tokens in indexed]
        reference = [text for _, text, _ in indexed]
        windows, anchors = reference_windows(reference, request.anchor_words) if request.anchor_words else (None, 0)
        anchor_source = "external" if windows is not None else "greedy_ctc"
        if windows is None:
            windows, anchors = reference_windows(reference, list(greedy_words(emissions, vocab)))
        if request.manual_windows is not None:
            windows = constrain_windows(indexed, request.manual_windows, request.origin_ms, windows)
            anchor_source = "manual_and_acoustic" if anchors else "manual"
        spans = align_tokens(emissions, words, vocab["<pad>"], vocab["|"], cancel,
                             lambda fraction: progress("alignment", fraction), windows=windows)
        matched = 0
        for (word, _, _), span in zip(indexed, spans):
            if span is None or span[2] < MIN_LOG_EVIDENCE:
                word["reason"] = "insufficient_acoustic_evidence"
                continue
            first, after, _ = span
            start_ms, end_ms = request.origin_ms + first * 20, request.origin_ms + after * 20
            if start_ms < 0 or (request.master_duration_ms is not None and end_ms > request.master_duration_ms):
                word["reason"] = "outside_master_timeline"
                continue
            word.update(start_ms=start_ms, end_ms=end_ms,
                        source="model", state="aligned", reason=None)
            matched += 1
        total = 0
        for line in request.lines:
            total += len(line["words"])
            if request.manual_windows is not None and line["locked"]:
                continue
            fixed_start, fixed_end = fixed_line_span(line) if request.manual_windows is not None else (None, None)
            timed = [word for word in line["words"] if word["start_ms"] is not None]
            if timed or fixed_start is not None or fixed_end is not None:
                complete = len(timed) == len(line["words"])
                guessed_start = timed[0]["start_ms"] if timed else line["start_ms"]
                line.update(start_ms=fixed_start if fixed_start is not None else guessed_start,
                            end_ms=fixed_end if fixed_end is not None else timed[-1]["end_ms"] if timed else None,
                            source="manual" if fixed_start is not None or fixed_end is not None else "model",
                            state="aligned" if complete else "uncertain",
                            reason=None if complete else "partially_matched")
            elif line["words"]:
                line["reason"] = "no_matched_words"
        return Candidate(request.lines, {
            "backend": MODEL_ID, "revision": MODEL_REV, "weights_sha256": MODEL_FILES["model.safetensors"][1],
            "signal": request.signal, "signal_origin_ms": request.origin_ms, "device": request.device,
            "signal_sha256": request.audio_sha256, "runtime_seconds": round(perf_counter() - started_at, 3),
            "matched_words": matched, "reference_words": total, "match_ratio": matched / total if total else 0,
            "phrase_anchor_words": anchors,
            "phrase_anchor_source": anchor_source,
            "score_semantics": "Uncalibrated mean log emission of per-character peaks, rejection threshold -3.0.",
            "warnings": ["English speech-trained model. Review boundaries against the recording."],
        })


def constrain_windows(indexed, bounds, origin_ms, acoustic_windows):
    windows = []
    for index, (word, _, _) in enumerate(indexed):
        start, end = bounds[word["id"]]
        lower = (start - origin_ms + 19) // 20
        upper = (end - origin_ms) // 20
        if acoustic_windows is not None:
            soft_lower, soft_upper = acoustic_windows[index]
            left = max(lower, soft_lower)
            right = min(upper, soft_upper) if soft_upper is not None else upper
            if right > left:
                lower, upper = left, right
        windows.append((lower, upper))
    return windows


def infer(torch, model, samples, device, progress, cancel, seconds=24):
    step = seconds * RATE
    context = RATE
    pieces = []
    with torch.inference_mode():
        for first in range(0, len(samples), step):
            check_cancel(cancel)
            start = max(0, first - context)
            end = min(first + step + context, len(samples))
            chunk = samples[start:end]
            normalized = (chunk - chunk.mean()) / np.sqrt(chunk.var() + 1e-7)
            inputs = torch.from_numpy(normalized).unsqueeze(0).to(device)
            scores = torch.log_softmax(model(inputs).logits[0], dim=-1)
            left = (first - start) // STRIDE
            pieces.append(scores[left:left + step // STRIDE].cpu().numpy())
            progress("inference", min(1.0, (first + step) / len(samples)))
    return np.concatenate(pieces)
