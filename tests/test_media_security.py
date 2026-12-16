import shutil

import pytest
from lyric_sync.audio import probe
from lyric_sync.errors import LyricSyncError


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires FFprobe")
@pytest.mark.parametrize("data", [b"not an audio file", b"#EXTM3U\n#EXTINF:2.0,\nhttps://example.invalid/audio\n"])
def test_invalid_inputs_and_remote_playlists_are_rejected(tmp_path, data):
    path = tmp_path / "recording.wav"
    path.write_bytes(data)
    with pytest.raises(LyricSyncError, match="FFprobe"):
        probe(path)
