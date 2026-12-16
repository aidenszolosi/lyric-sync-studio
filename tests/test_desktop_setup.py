import zipfile
from hashlib import sha256
from io import BytesIO

import pytest

from lyric_sync.audio import find_tool
from lyric_sync.desktop_setup import stage_binaries
from lyric_sync.errors import LyricSyncError
from lyric_sync.models import download_artifact


def test_managed_audio_tool_does_not_need_system_path(tmp_path, monkeypatch):
    monkeypatch.setenv("LYRICSYNC_FFMPEG_DIR", str(tmp_path))
    monkeypatch.setenv("PATH", "")
    import os

    executable = tmp_path / ("ffprobe.exe" if os.name == "nt" else "ffprobe")
    executable.write_bytes(b"fixture")
    assert find_tool("ffprobe") == str(executable)
    assert find_tool("ffmpeg") is None


def test_installer_extracts_only_audio_executables(tmp_path):
    archive = tmp_path / "tools.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("ffmpeg/bin/ffmpeg.exe", b"ffmpeg")
        bundle.writestr("ffmpeg/bin/ffprobe.exe", b"ffprobe")
        bundle.writestr("../../not-a-tool.exe", b"ignored")
    destination = tmp_path / "staged"
    destination.mkdir()
    stage_binaries(archive, destination)
    assert {item.name for item in destination.iterdir()} == {"ffmpeg.exe", "ffprobe.exe"}
    assert (destination / "ffprobe.exe").read_bytes() == b"ffprobe"


def test_installer_rejects_an_incomplete_archive(tmp_path):
    archive = tmp_path / "tools.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("ffmpeg/bin/ffmpeg.exe", b"ffmpeg")
    with pytest.raises(LyricSyncError, match="ffprobe.exe"):
        stage_binaries(archive, tmp_path)


def test_interrupted_model_download_leaves_last_file_and_can_retry(tmp_path, monkeypatch):
    class Interrupted(BytesIO):
        def read(self, _size):
            if self.tell():
                raise OSError("connection lost")
            return super().read(2)

    contents = b"complete"
    destination = tmp_path / "weights"
    destination.write_bytes(b"old")
    checksum = sha256(contents).hexdigest()
    monkeypatch.setattr("lyric_sync.models.urlopen", lambda *_args, **_kwargs: Interrupted(contents))
    with pytest.raises(OSError, match="connection lost"):
        download_artifact("https://example.invalid/weights", destination, len(contents), checksum, lambda *_: None, "fixture")
    assert destination.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [destination]
    monkeypatch.setattr("lyric_sync.models.urlopen", lambda *_args, **_kwargs: BytesIO(contents))
    download_artifact("https://example.invalid/weights", destination, len(contents), checksum, lambda *_: None, "fixture")
    assert destination.read_bytes() == contents
