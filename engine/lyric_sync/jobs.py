"""Worker jobs accepted only from an explicitly configured local job root."""

import json
from pathlib import Path
from uuid import UUID

from .cli import read_lyrics
from .errors import LyricSyncError
from .exporters import render, save_new_file
from .models import model_directory
from .project import align_project, realign_project

MAX_MANIFEST_BYTES = 65_536
MAX_SNAPSHOT_BYTES = 16 * 1024 * 1024


def locate_manifest(root, params):
    if root is None:
        raise LyricSyncError("jobs_disabled", "This worker was started without a host-approved job root.")
    job_id = params.get("job_id")
    try:
        if not isinstance(job_id, str) or str(UUID(job_id)) != job_id:
            raise ValueError()
    except ValueError as exc:
        raise LyricSyncError("invalid_job", "A canonical UUID is required for job_id.") from exc
    expected = root / job_id / "manifest.json"
    supplied = params.get("manifest_path")
    if not isinstance(supplied, str):
        raise LyricSyncError("invalid_job", "A host-approved manifest path is required.")
    try:
        if (not Path(supplied).is_absolute() or Path(supplied).resolve(strict=True) != expected
                or expected.resolve(strict=True) != expected or not expected.is_file()):
            raise ValueError()
    except (ValueError, OSError) as exc:
        raise LyricSyncError("invalid_job", "Expected a regular manifest directly inside the job directory.") from exc
    return job_id, expected


def align_job(manifest_path, configured_model_path, progress, cancel):
    with manifest_path.open("rb") as stream:
        encoded = stream.read(MAX_MANIFEST_BYTES + 1)
    if len(encoded) > MAX_MANIFEST_BYTES:
        raise LyricSyncError("invalid_job", "Job manifest exceeds the size limit.")
    try:
        spec = json.loads(encoded)
        if not isinstance(spec, dict) or type(spec.get("v")) is not int or spec["v"] != 1:
            raise ValueError()
        language = spec.get("language", "en")
        device = spec.get("device", "cpu")
        offset = spec.get("stem_offset_ms", 0)
        separate = spec.get("separate_vocals", False)
        selection = spec.get("selection")
        if (not isinstance(language, str) or device not in ("cpu", "cuda") or type(offset) is not int
                or type(separate) is not bool):
            raise ValueError()
        paths = {}
        for key in ("audio", "lyrics", "stem", "snapshot"):
            value = spec.get(key)
            if key in ("stem", "snapshot") and value is None:
                continue
            if not isinstance(value, str) or not Path(value).is_absolute():
                raise ValueError()
            candidate = Path(value).resolve(strict=True)
            if candidate != Path(value) or not candidate.is_file():
                raise ValueError()
            paths[key] = candidate
        if paths["lyrics"].parent != manifest_path.parent:
            raise ValueError()
        if "snapshot" in paths and paths["snapshot"] != manifest_path.with_name("snapshot.json"):
            raise ValueError()
        if ((separate or selection is not None) and "snapshot" not in paths
                or (separate and "stem" in paths) or ("snapshot" in paths and offset)):
            raise ValueError()
    except (KeyError, UnicodeError, ValueError, OSError) as exc:
        raise LyricSyncError("invalid_job", "Job manifest must specify canonical local audio and lyrics paths.") from exc
    artifact = manifest_path.parent / "alignment.json"
    if artifact.exists() or artifact.is_symlink():
        raise LyricSyncError("artifact_exists", "This job already has an output artifact.")
    model = configured_model_path or model_directory()
    lyrics = read_lyrics(paths["lyrics"])
    if "snapshot" in paths:
        with paths["snapshot"].open("rb") as stream:
            encoded = stream.read(MAX_SNAPSHOT_BYTES + 1)
        try:
            if len(encoded) > MAX_SNAPSHOT_BYTES:
                raise ValueError()
            base = json.loads(encoded)
            if not isinstance(base, dict) or base.get("raw_lyrics") != lyrics:
                raise ValueError()
        except (ValueError, UnicodeError) as exc:
            raise LyricSyncError("invalid_job", "The saved project must match the job reference lyrics.") from exc
        snapshot = realign_project(
            base, model, audio=paths["audio"], device=device, separate=separate, stem_audio=paths.get("stem"), selection=selection,
            progress=progress, cancel=cancel,
        )
    else:
        snapshot = align_project(
            paths["audio"], lyrics, model, language=language, device=device, stem=paths.get("stem"),
            stem_offset_ms=offset, progress=progress, cancel=cancel,
        )
    save_new_file(artifact, render(snapshot, "json"), cancel)
    return artifact.name
