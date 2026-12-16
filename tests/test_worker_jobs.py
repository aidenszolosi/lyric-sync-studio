import json
import subprocess
import sys
import wave
from threading import Timer
from uuid import uuid4

import pytest

from lyric_sync.errors import LyricSyncError
from lyric_sync.jobs import align_job


def write(process, request_id, method, **params):
    request = {"v": 1, "id": request_id, "method": method, "params": params}
    process.stdin.write(json.dumps(request, ensure_ascii=True) + "\n")
    process.stdin.flush()


def test_worker_rejects_outside_manifest_and_cancels_active_job(tmp_path):
    root = tmp_path / "jobs"
    job_id = str(uuid4())
    folder = root / job_id
    folder.mkdir(parents=True)
    audio = tmp_path / "żółć.wav"
    with wave.open(str(audio), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(b"\0" * 32000)
    lyrics = folder / "lyrics.txt"
    lyrics.write_text("A test line.", encoding="utf-8")
    payload = {"v": 1, "lyrics": str(lyrics), "audio": str(audio)}
    manifest = folder / "manifest.json"
    manifest.write_text(json.dumps(payload), encoding="utf-8")
    cmd = [sys.executable, "-m", "lyric_sync.worker", "--job-root", str(root),
           "--model-dir", str(tmp_path / "missing-model")]
    process = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, encoding="utf-8")
    timeout = Timer(45, process.kill)
    timeout.start()
    try:
        write(process, "hello", "hello")
        assert "align" in json.loads(process.stdout.readline())["result"]["methods"]
        write(process, "rejected", "align", job_id=job_id, manifest_path=str(lyrics))
        assert json.loads(process.stdout.readline())["error"]["code"] == "invalid_job"
        write(process, "alignment", "align", job_id=job_id, manifest_path=str(manifest))
        assert json.loads(process.stdout.readline())["result"]["state"] == "running"
        assert json.loads(process.stdout.readline())["stage"] == "decoding_master"
        write(process, "cancel", "cancel", job_id=job_id)
        output, _ = process.communicate(timeout=30)
        messages = [json.loads(line) for line in output.splitlines()]
        assert any(item.get("event") == "cancelled" for item in messages)
        assert any(item.get("id") == "cancel" and "result" in item for item in messages)
        assert not (folder / "alignment.json").exists()
        assert sorted(path.name for path in folder.iterdir()) == ["lyrics.txt", "manifest.json"]
    finally:
        timeout.cancel()
        if process.poll() is None:
            process.kill()
            process.communicate()


def test_separated_retry_requires_the_saved_timing_snapshot(tmp_path):
    folder = tmp_path.resolve()
    audio, lyrics = folder / "source.wav", folder / "reference.txt"
    audio.touch()
    lyrics.write_text("A test line.", encoding="utf-8")
    manifest = folder / "manifest.json"
    manifest.write_text(json.dumps({"v": 1, "lyrics": str(lyrics), "audio": str(audio),
                                    "separate_vocals": True}), encoding="utf-8")
    with pytest.raises(LyricSyncError) as exc:
        align_job(manifest, None, lambda *_: None, lambda: False)
    assert exc.value.code == "invalid_job"
    assert not (folder / "alignment.json").exists()
