"""Offline HTDemucs vocals on the original recording's sample clock."""

import os
from fractions import Fraction
from importlib.util import find_spec
from pathlib import Path

import numpy as np

from .audio import RATE, decoded_pcm, file_sha256
from .errors import LyricSyncError, check_cancel
from .models import download_artifact, models_root

SEPARATOR_ID = "htdemucs"
SEPARATOR_REV = "955717e8"
SEPARATOR_FILE = "955717e8-8726e21a.th"
SEPARATOR_URL = f"https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/{SEPARATOR_FILE}"
SEPARATOR_SIZE = 84_141_911
SEPARATOR_SHA256 = "8726e21a993978c7ba086d3872e7608d7d5bfca646ca4aca459ffda844faa8b4"
SEPARATOR_RATE = 44_100
CHANNELS = 2
CHUNK_SAMPLES = 5 * RATE
CONTEXT_SAMPLES = RATE


def separator_path():
    if configured := os.environ.get("LYRICSYNC_SEPARATOR_DIR"):
        return Path(configured).expanduser() / SEPARATOR_FILE
    return models_root() / SEPARATOR_ID / SEPARATOR_REV / SEPARATOR_FILE


def separator_dependencies():
    return all(find_spec(name) is not None for name in ("demucs", "torchaudio"))


def separator_ready(path, *, verify=False, cancel=lambda: False):
    return (path.is_file() and path.stat().st_size == SEPARATOR_SIZE
            and (not verify or file_sha256(path, cancel) == SEPARATOR_SHA256))


def install_separator(progress):
    path = separator_path()
    if not separator_ready(path, verify=True):
        download_artifact(SEPARATOR_URL, path, SEPARATOR_SIZE, SEPARATOR_SHA256, progress, "vocal separation model")


def load_separator(torch, path):
    from demucs.htdemucs import HTDemucs
    from numpy._core.multiarray import scalar

    # The pinned archive stores architecture settings as well as tensors.
    allowed = [HTDemucs, Fraction, np.dtype, (scalar, "numpy.core.multiarray.scalar"), np.dtypes.Float64DType]
    with torch.serialization.safe_globals(allowed):
        package = torch.load(path, map_location="cpu", weights_only=True)
    if package["klass"] is not HTDemucs:
        raise LyricSyncError("separator_setup", "Install or repair vocal separation in Setup.")
    model = HTDemucs(*package["args"], **package["kwargs"])
    model.load_state_dict(package["state"])
    return model.eval()


def separate_vocals(audio, *, first, after, progress, cancel):
    """Return only the requested timeline span as 16 kHz mono vocals."""
    path = separator_path()
    if not separator_dependencies() or not separator_ready(path, verify=True, cancel=cancel):
        raise LyricSyncError("separator_setup", "Install or repair vocal separation in Setup.")

    import torch
    from demucs.apply import apply_model
    from torchaudio.transforms import Resample

    progress("preparing_vocal_separator", None)
    torch.set_num_threads(min(os.cpu_count() or 1, 4))
    model = load_separator(torch, path)
    vocal_index = model.sources.index("vocals")
    resample = Resample(SEPARATOR_RATE, RATE)
    values = np.zeros(after - first, dtype=np.float32)
    first_second = first // RATE * RATE
    progress("decoding_for_vocal_separation", None)
    with decoded_pcm(audio, cancel, rate=SEPARATOR_RATE, channels=CHANNELS) as (samples, frame_count):
        with torch.inference_mode():
            for position in range(first_second, after, CHUNK_SAMPLES):
                check_cancel(cancel)
                copy_start = max(first, position)
                copy_end = min(after, position + CHUNK_SAMPLES)
                left = max(0, position - CONTEXT_SAMPLES)
                right = copy_end + CONTEXT_SAMPLES
                first_frame = left * SEPARATOR_RATE // RATE
                after_frame = min(frame_count, (right * SEPARATOR_RATE + RATE - 1) // RATE)
                if first_frame >= after_frame:
                    raise LyricSyncError("source_changed", "The vocal signal no longer covers the selected audio range.")
                samples.seek(first_frame * CHANNELS * 4)
                pcm = np.fromfile(samples, dtype="<f4", count=(after_frame - first_frame) * CHANNELS)
                if not np.isfinite(pcm).all():
                    raise LyricSyncError("invalid_audio", "The decoded recording has non-finite samples.")
                mix = torch.from_numpy(pcm.reshape(-1, CHANNELS).T)
                reference = mix.mean(dim=0)
                mean = reference.mean()
                scale = reference.std(unbiased=False).clamp_min(1e-8)
                progress("separating_vocals", (copy_start - first) / len(values))
                estimate = apply_model(model, ((mix - mean) / scale).unsqueeze(0), shifts=0, split=False)
                mono = estimate[0, vocal_index].mean(dim=0) * scale + mean
                converted = resample(mono)[copy_start - left:copy_end - left].numpy()
                # FFmpeg's two resampling rates may disagree by a sample at EOF.
                if copy_end - copy_start - len(converted) > 2:
                    raise LyricSyncError("source_changed", "The vocal signal no longer covers the selected audio range.")
                offset = copy_start - first
                values[offset:offset + len(converted)] = converted
    check_cancel(cancel)
    if not np.isfinite(values).all():
        raise LyricSyncError("separation_failed", "Vocal separation produced non-finite audio. Try aligning the full mix.")
    progress("separating_vocals", 1.)
    return values
