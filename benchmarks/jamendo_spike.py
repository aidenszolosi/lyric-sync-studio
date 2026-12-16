"""Measure alignment on a local annotated JamendoLyrics excerpt or full song."""

import argparse
import csv
import json
import math
import os
from pathlib import Path
from time import perf_counter

import numpy as np

from lyric_sync.audio import RATE, decode, file_sha256
from lyric_sync.backend import AlignmentRequest, Wav2Vec2Backend
from lyric_sync.models import model_directory
from lyric_sync.text import parse


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def errors(reference, candidates, field, column):
    errors_ms = [
        abs(float(row[column]) * 1000 - estimate[field])
        for row, estimate in zip(reference, candidates, strict=True)
        if estimate[field] is not None and math.isfinite(float(row[column]))
    ]
    count = len(errors_ms)
    return {
        "n": count, "reference_n": sum(math.isfinite(float(row[column])) for row in reference),
        "median_ms": round(float(np.median(errors_ms)), 1) if count else None,
        "p95_ms": round(float(np.percentile(errors_ms, 95)), 1) if count else None,
    }


def peak_rss_mib():
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class ProcessMemory(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
                (name, ctypes.c_size_t) for name in (
                    "peak_working_set", "working_set", "peak_pool_paged", "pool_paged",
                    "peak_pool_nonpaged", "pool_nonpaged", "pagefile", "peak_pagefile"
                )
            ]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        query = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
        query.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessMemory), wintypes.DWORD)
        query.restype = wintypes.BOOL
        info = ProcessMemory()
        info.cb = ctypes.sizeof(info)
        if query(kernel.GetCurrentProcess(), ctypes.byref(info), info.cb):
            return round(info.peak_working_set / 2**20, 1)
        return None

    import platform
    import resource

    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(rss / (2**20 if platform.system() == "Darwin" else 1024), 1)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("audio", type=Path)
    cli.add_argument("line_csv", type=Path)
    cli.add_argument("word_csv", type=Path)
    cli.add_argument("--first-lines", type=int)
    cli.add_argument("--model-dir", type=Path, default=model_directory())
    cli.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    cli.add_argument("--whisper-base-en", type=Path, help="Optional official local Whisper checkpoint for phrase hints")
    args = cli.parse_args()
    started = perf_counter()
    samples = decode(args.audio)
    line_reference = csv_rows(args.line_csv)
    if args.first_lines:
        line_reference = line_reference[:args.first_lines]
        end = round((float(line_reference[-1]["end_time"]) + 0.75) * RATE)
        samples = samples[:end]
    lines = parse("\n".join(row["lyrics_line"].strip() for row in line_reference))
    words = [word for line in lines for word in line["words"]]
    word_reference = csv_rows(args.word_csv)[:len(words)]
    totals = [sum(math.isfinite(float(row["line_end"])) for row in word_reference), len(line_reference)]
    if totals[0] != totals[1] or len(word_reference) != len(words):
        raise SystemExit("Annotation and tokenizer counts differ. Review the reference mapping.")

    observations, asr = None, None
    if args.whisper_base_en:
        from whisper_anchors import transcribe

        observations, asr = transcribe(samples, args.whisper_base_en, args.device)
    candidate = Wav2Vec2Backend(args.model_dir).align(AlignmentRequest(
        samples, lines, file_sha256(args.audio), device=args.device,
        anchor_words=tuple(observations) if observations else None,
    ))
    runtime = perf_counter() - started
    duration = len(samples) / RATE
    cuda = None
    if args.device == "cuda":
        import torch

        cuda = {
            "build": torch.version.cuda, "gpu": torch.cuda.get_device_name(),
            "compute_capability": list(torch.cuda.get_device_capability()),
            "peak_allocated_mib": round(torch.cuda.max_memory_allocated() / 2**20, 1),
            "peak_reserved_mib": round(torch.cuda.max_memory_reserved() / 2**20, 1),
        }
    print(json.dumps({
        "audio_sha256": file_sha256(args.audio), "duration_seconds": round(duration, 3),
        "line_onset": errors(line_reference, lines, "start_ms", "start_time"),
        "line_end": errors(line_reference, lines, "end_ms", "end_time"),
        "word_onset": errors(word_reference, words, "start_ms", "word_start"),
        "word_end": errors(word_reference, words, "end_ms", "word_end"),
        "wall_seconds": round(runtime, 3), "real_time_factor": round(runtime / duration, 3),
        "peak_rss_mib": peak_rss_mib(), "cuda": cuda, "asr": asr, "provenance": candidate.provenance,
    }, indent=2))


if __name__ == "__main__":
    main()
