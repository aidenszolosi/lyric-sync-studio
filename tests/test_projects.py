import json
import math
import wave

import numpy as np
import pytest
from lyric_sync.anchors import manual_windows
from lyric_sync import backend
from lyric_sync.errors import Cancelled, LyricSyncError
from lyric_sync.exporters import parse_lrc, render, save_new_file
from lyric_sync.project import create_draft, realign_project, realign_region, replace_lyrics, validate
from lyric_sync.selection import selected_lines
from lyric_sync.text import parse


@pytest.fixture
def draft(tmp_path):
    audio = tmp_path / "源 recording.wav"
    with wave.open(str(audio), "wb") as wav:
        wav.setparams((1, 2, 16_000, 0, "NONE", ""))
        wav.writeframes(b"\0" * 32_000)
    text = "😀 Cafe\u0301\r\n[Chorus]\r\n再見"
    project, _ = create_draft(audio, text, "en")
    return project


def test_project_preserves_crlf_and_codepoint_span(draft):
    validate(json.loads(render(draft, "json")))
    assert render(draft, "txt") == "😀 Cafe\u0301\r\n[Chorus]\r\n再見"
    word = draft["lines"][0]["words"][0]
    assert (word["text"], word["char_start"], word["char_end"]) == ("Cafe\u0301", 2, 7)


def test_strict_lrc_rejects_incomplete_and_partial_lrc_retains_text(draft):
    with pytest.raises(LyricSyncError, match="untimed"):
        render(draft, "lrc")
    line = draft["lines"][0]
    line.update(start_ms=5, end_ms=100, state="uncertain", source="manual", reason=None)
    parsed = parse_lrc(render(draft, "lrc", partial=True))
    assert [row.text for row in parsed] == ["😀 Cafe\u0301", "[Chorus]", "再見"]
    assert [row.start_ms for row in parsed] == [10, None, None]


def test_bad_timing_and_nonfinite_scores_are_rejected(draft):
    line = draft["lines"][0]
    line.update(start_ms=10, end_ms=1001, state="aligned", source="manual", reason=None)
    with pytest.raises(LyricSyncError, match="span"):
        validate(draft)
    line["end_ms"] = 100
    line["confidence"] = math.nan
    with pytest.raises(LyricSyncError, match="finite"):
        validate(draft)


def test_atomic_file_write_refuses_overwrite_and_cancellation(tmp_path):
    destination = tmp_path / "out.txt"
    with pytest.raises(Cancelled):
        save_new_file(destination, "cancelled", cancel=lambda: True)
    assert not list(tmp_path.iterdir())
    save_new_file(destination, "first")
    with pytest.raises(FileExistsError):
        save_new_file(destination, "second")
    assert destination.read_text() == "first"


def test_text_edits_preserve_unchanged_line_ids_and_protect_locked_lines(draft):
    preserved = draft["lines"][0]
    preserved["locked"] = True
    updated = replace_lyrics(draft, "😀 Cafe\u0301\r\nOriginal text")
    assert updated["lines"][0] == preserved
    assert updated["lines"][1]["start_ms"] is None
    with pytest.raises(LyricSyncError, match="Unlock"):
        replace_lyrics(draft, "Changed lyric\r\nOriginal text")


def test_region_alignment_rejects_locks_before_loading_a_model(draft, tmp_path):
    draft["lines"][0]["words"][0]["locked"] = True
    with pytest.raises(LyricSyncError, match="locked"):
        realign_region(draft, tmp_path, first=1, last=1, start_ms=0, end_ms=500)


def test_manual_windows_distinguish_repeated_words_and_allow_unanchored_line_edges(draft, tmp_path):
    draft["raw_lyrics"] = "go go go\ngo now"
    draft["lines"] = lines = parse(draft["raw_lyrics"])
    first, anchor, third = lines[0]["words"]
    following, last = lines[1]["words"]
    anchor.update(start_ms=400, end_ms=501, state="aligned", source="manual", reason=None)
    lines[0].update(start_ms=400, end_ms=501, state="aligned", source="manual",
                    fixed_start=False, fixed_end=False, reason=None)
    lines[1].update(start_ms=800, end_ms=None, state="aligned", source="manual",
                    fixed_start=True, fixed_end=False, reason=None)
    draft["vocal_range"] = {"start_ms": 100, "end_ms": 950}
    validate(draft)
    windows = manual_windows(lines, 100, 950)
    assert windows == {first["id"]: (100, 400), third["id"]: (501, 800),
                       following["id"]: (800, 950), last["id"]: (800, 950)}
    draft["vocal_range"]["start_ms"] = 401
    with pytest.raises(LyricSyncError, match="outside the vocal range"):
        realign_project(draft, tmp_path, audio=tmp_path / "unused.wav")


@pytest.mark.parametrize("has_evidence", [False, True])
def test_realign_preserves_a_manually_fixed_end_when_the_start_can_move(draft, tmp_path, monkeypatch, has_evidence):
    draft = replace_lyrics(draft, "a")
    line = draft["lines"][0]
    line.update(start_ms=100, end_ms=700, state="aligned", source="manual", fixed_start=False, fixed_end=True)
    emissions = np.full((50, 3), -10, dtype=np.float32)
    emissions[:, 0] = 0
    if has_evidence:
        emissions[10:13, 0] = -10
        emissions[10:13, 2] = 0
    monkeypatch.setattr(backend.Wav2Vec2Backend, "prepare", lambda *_: (None, None, {"<pad>": 0, "|": 1, "A": 2}))
    monkeypatch.setattr(backend, "infer", lambda *_: emissions)

    result = realign_project(draft, tmp_path, audio=draft["audio"]["path"])

    aligned = result["lines"][0]
    assert aligned["end_ms"] == 700
    assert aligned["fixed_start"] is False
    assert aligned["fixed_end"] is True
    assert aligned["source"] == "manual"
    assert aligned["start_ms"] == (200 if has_evidence else 100)


def test_word_selection_keeps_outside_words_and_neighbor_line_limits():
    lines = parse("before\none two three\nafter")
    lines[0].update(start_ms=20, end_ms=150)
    lines[2].update(start_ms=900, end_ms=980)
    first, selected, last = lines[1]["words"]
    scope = {"first_line_id": lines[1]["id"], "last_line_id": lines[1]["id"],
             "first_word_id": selected["id"], "last_word_id": selected["id"]}
    section, start, end, locks = selected_lines(lines, scope, 0, 1000)
    assert section == [lines[1]]
    assert (start, end) == (150, 900)
    assert locks == [first, last]
    assert not selected["locked"]
