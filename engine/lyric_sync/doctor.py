"""Read-only dependency and hardware report."""

import platform
import shutil
import subprocess
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from .models import artifact_status, model_directory


def command_output(args):
    path = shutil.which(args[0])
    if path is None:
        return {"path": None, "output": None}
    try:
        process = subprocess.run(
            [path, *args[1:]], capture_output=True, timeout=20, text=True,
            encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"path": path, "output": None, "error": str(exc)}
    if process.returncode:
        return {"path": path, "output": None, "error": process.stderr.strip() or f"exit {process.returncode}"}
    return {"path": path, "output": process.stdout.strip()}


def report(path=None):
    path = (path or model_directory()).resolve()
    disk_root = next(candidate for candidate in (path, *path.parents) if candidate.is_dir())
    nvidia = command_output(["nvidia-smi", "--query-gpu=name,driver_version,memory.total,memory.free,compute_cap",
                             "--format=csv,noheader,nounits"])
    gpus = []
    for row in (nvidia["output"] or "").splitlines():
        fields = row.split(", ")
        if len(fields) == 5 and all(item.isdigit() for item in fields[2:4]):
            name, driver, total, free, capability = fields
            gpus.append(dict(name=name, driver=driver, total_mib=int(total), free_mib=int(free), compute_capability=capability))
    warnings = []
    versions = {}
    for name in ("numpy", "torch", "transformers", "safetensors", "jsonschema"):
        try:
            versions[name] = version(name)
        except PackageNotFoundError:
            versions[name] = None
            warnings.append(f"{name} is not installed. Run uv sync --locked.")
    runtime = {"available": False, "build": None}
    try:
        import torch
        runtime.update(available=torch.cuda.is_available(), build=torch.version.cuda)
    except (ImportError, OSError, RuntimeError) as exc:
        warnings.append(f"PyTorch failed to load: {exc}")
    if gpus and not runtime["available"]:
        warnings.append("NVIDIA hardware is visible, but the current PyTorch environment cannot use CUDA. CPU mode is available when PyTorch imports.")
    prerequisites = {}
    for name, flag in (("ffmpeg", "-version"), ("ffprobe", "-version"), ("node", "--version"),
                       ("npm", "--version"), ("rustc", "--version"), ("cargo", "--version")):
        prerequisites[name] = command_output([name, flag])
        if information := prerequisites[name]["output"]:
            prerequisites[name]["output"] = information.splitlines()[0]
        else:
            warnings.append(f"{name} did not report a version.")
    return {
        "platform": platform.platform(), "python": {"version": platform.python_version(), "path": sys.executable},
        "packages": versions, "tools": prerequisites, "nvidia": gpus, "cuda": runtime,
        "model": {"path": str(path), "files": artifact_status(path)},
        "disk": {"path": str(disk_root), "free_bytes": shutil.disk_usage(disk_root).free},
        "warnings": warnings,
    }
