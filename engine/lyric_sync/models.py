"""Explicit setup and integrity verification for supported model artifacts."""

import json
import os
import tempfile
from pathlib import Path
from urllib.request import urlopen

from .audio import file_sha256
from .errors import LyricSyncError

MODEL_ID = "facebook/wav2vec2-base-960h"
MODEL_REV = "22aad52d435eb6dbaf354bdad9b0da84ce7d6156"
MODEL_FILES = {
    "config.json": (1596, "d3ec255c063d9f95057b553b19c20135b259875834a4fe9deb218a6be25b4cf3"),
    "preprocessor_config.json": (159, "b225d617c025463b9e157e06afea8b90dc7078fc70b013c533328423e0486b4a"),
    "vocab.json": (291, "19727f8944fe6459fc3f240ae2c198395b740f6a029bd23e06656266b83bcf64"),
    "model.safetensors": (377607901, "8aa76ab2243c81747a1f832954586bc566090c83a0ac167df6f31f0fa917d74a"),
}


def models_root():
    root = Path(os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return root / "LyricSync Studio" / "models"


def model_directory():
    if configured := os.environ.get("LYRICSYNC_MODEL_DIR"):
        return Path(configured).expanduser()
    return models_root() / "wav2vec2-base-960h" / MODEL_REV


def artifact_status(path, verify=False, cancel=lambda: False):
    results = {}
    for name, (size, checksum) in MODEL_FILES.items():
        artifact = path / name
        if not artifact.is_file():
            results[name] = "missing"
        elif artifact.stat().st_size != size or (verify and file_sha256(artifact, cancel) != checksum):
            results[name] = "invalid"
        else:
            results[name] = "verified" if verify else "size_ok"
    return results


def require_model(path, cancel):
    problems = [name for name, result in artifact_status(path, True, cancel).items() if result != "verified"]
    if problems:
        raise LyricSyncError("model_setup", f"Missing or corrupt model files in {path}: {', '.join(problems)}. Run lyricsync model-install.")
    return json.loads((path / "vocab.json").read_text(encoding="utf-8"))


def install(path, progress):
    path.mkdir(parents=True, exist_ok=True)
    state = artifact_status(path, True)
    for name, (size, checksum) in MODEL_FILES.items():
        if state[name] == "verified":
            continue
        url = f"https://huggingface.co/{MODEL_ID}/resolve/{MODEL_REV}/{name}"
        label = "alignment model" if name == "model.safetensors" else name
        download_artifact(url, path / name, size, checksum, progress, label)


def download_artifact(url, destination, size, checksum, progress, label):
    destination.parent.mkdir(parents=True, exist_ok=True)
    progress(f"Downloading {label} ({size:,} bytes)")
    temporary = None
    try:
        with urlopen(url, timeout=60) as source, tempfile.NamedTemporaryFile(
            dir=destination.parent, delete=False,
        ) as out:
            temporary = Path(out.name)
            remaining = size
            previous_percent = 0
            while block := source.read(min(1 << 20, remaining + 1)):
                remaining -= len(block)
                if remaining < 0:
                    raise LyricSyncError("model_setup", f"Download exceeds expected size for {label}.")
                out.write(block)
                percent = (size - remaining) * 100 // size
                if size >= 10_000_000 and percent >= previous_percent + 5:
                    progress(f"Downloading {label} ({percent}%)")
                    previous_percent = percent
        if remaining or file_sha256(temporary) != checksum:
            raise LyricSyncError("model_setup", f"Download failed integrity checks for {label}.")
        temporary.replace(destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
