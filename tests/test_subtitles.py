from uuid import uuid4
from xml.etree.ElementTree import fromstring

import pytest

from lyric_sync.errors import LyricSyncError
from lyric_sync.exporters import render
from lyric_sync.text import parse


def fixture():
    text = "🎵 Go <&> {blue}"
    lines = parse(text)
    lines[0].update(start_ms=3_661_000, end_ms=3_663_500, state="aligned", source="model", reason=None)
    for index, word in enumerate(lines[0]["words"]):
        first = 3_661_100 + index * 900
        word.update(start_ms=first, end_ms=first + 500, state="aligned", source="model", reason=None)
    return {
        "schema_version": 1, "project_id": str(uuid4()), "revision": 1, "created_at": "2026-12-15T00:00:00Z",
        "raw_lyrics": text, "lines": lines, "candidate": None,
        "audio": {"path": "long.wav", "sha256": "0" * 64, "duration_ms": 3_664_000, "sample_rate": 16000, "channels": 1},
        "metadata": {"title": "", "artist": "", "album": "", "language": "en"},
    }


def test_subrip_and_webvtt_keep_explicit_line_boundaries_past_one_hour():
    project = fixture()
    srt = render(project, "srt")
    vtt = render(project, "vtt")
    assert "01:01:01,000 --> 01:01:03,500" in srt
    assert "WEBVTT\n\n1\n01:01:01.000 --> 01:01:03.500" in vtt
    assert "🎵 Go &lt;&amp;&gt; {blue}" in srt
    assert "🎵 Go &lt;&amp;&gt; {blue}" in vtt


def test_karaoke_escaping_and_namespaced_ttml_word_times():
    project = fixture()
    enhanced = render(project, "enhanced-lrc")
    assert enhanced == "[61:01.00]🎵 <61:01.10>Go &lt;&amp;&gt; {<61:02.00>blue}<61:03.50>\n"
    ass = render(project, "ass")
    assert "Dialogue: 0,1:01:01.00,1:01:03.50" in ass
    assert r"\{" in ass and r"\}" in ass
    assert r"{\k50}Go" in ass and r"{\k40}" in ass
    root = fromstring(render(project, "ttml"))
    namespace = {"tt": "http://www.w3.org/ns/ttml", "ttp": "http://www.w3.org/ns/ttml#parameter"}
    assert root.find("tt:head/ttp:profile", namespace) is not None
    paragraph = root.find("tt:body/tt:div/tt:p", namespace)
    assert paragraph.attrib == {"begin": "3661000ms", "end": "3663500ms"}
    assert paragraph.find("tt:span", namespace).attrib == {"begin": "100ms", "end": "600ms"}
    assert "".join(paragraph.itertext()) == project["raw_lyrics"]


@pytest.mark.parametrize("format", ["ass", "enhanced-lrc"])
def test_karaoke_rejects_word_spans_that_collapse_at_centiseconds(format):
    project = fixture()
    word = project["lines"][0]["words"][0]
    word["end_ms"] = word["start_ms"] + 1
    with pytest.raises(LyricSyncError, match="resolution"):
        render(project, format)


def test_strict_formats_list_missing_boundaries():
    project = fixture()
    line = project["lines"][0]
    line.update(end_ms=None, source="manual")
    for word in line["words"]:
        word.update(start_ms=None, end_ms=None, source=None, state="unmatched")
    for format in ["srt", "vtt", "enhanced-lrc", "ass", "ttml"]:
        with pytest.raises(LyricSyncError, match="both start and end"):
            render(project, format)
