import shutil
import subprocess

import pytest

from lyric_sync.audio import file_sha256
from lyric_sync.project import create_draft
from lyric_sync.tags import write_mp3_copy

id3 = pytest.importorskip("mutagen.id3")


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires FFmpeg")
def test_mp3_tags_are_verified_on_a_new_copy(tmp_path):
    source = tmp_path / "source.mp3"
    output = tmp_path / "tagged.mp3"
    result = subprocess.run(
        [shutil.which("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
         "-c:a", "libmp3lame", "-metadata", "title=Original fixture", str(source)],
        capture_output=True, timeout=25,
    )
    assert result.returncode == 0, result.stderr
    original = file_sha256(source)
    project, _ = create_draft(source, "Original café", "en")
    project["lines"][0].update(start_ms=20, end_ms=700, state="aligned", source="manual", reason=None)
    write_mp3_copy(project, output, synchronized=True)
    tags = id3.ID3(output)
    assert tags.getall("TIT2")[0].text == ["Original fixture"]
    assert tags.getall("USLT")[0].text == "Original café"
    assert tags.getall("SYLT")[0].text == [("Original café", 20)]
    assert tags.getall("SYLT")[0].format == 2
    assert file_sha256(source) == original
    with pytest.raises(FileExistsError):
        write_mp3_copy(project, output)
