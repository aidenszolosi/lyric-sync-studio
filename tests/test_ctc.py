import numpy as np

from lyric_sync.backend import constrain_windows
from lyric_sync.ctc import align_tokens


def test_skips_unheard_lyrics_and_preserves_repeat_occurrences():
    # Blank=0, separator=1; repeated /a/ occurs on each side of an insertion.
    heard = [0, 2, 2, 0, 5, 1, 0, 2, 0, 3, 0]
    emissions = np.full((len(heard), 6), -22.0)
    emissions[np.arange(len(heard)), heard] = 0.0
    spans = align_tokens(emissions, [[2], [4, 4], [2], [3]], 0, 1)
    assert [(span[:2] if span else None) for span in spans] == [
        (1, 3), None, (7, 8), (9, 10),
    ]


def test_identical_adjacent_letters_need_a_blank_frame():
    emissions = np.full((5, 3), -30.0)
    emissions[np.arange(5), [0, 2, 0, 2, 0]] = 0.0
    assert align_tokens(emissions, [[2, 2]], 0, 1) == [(1, 4, 0.0)]


def test_manual_bounds_win_over_acoustic_hints_and_round_inwards():
    emissions = np.full((9, 3), -22.)
    emissions[np.arange(9), [0, 2, 0, 2, 0, 0, 2, 0, 0]] = 0
    indexed = [({"id": key}, "A", [2]) for key in ("before", "after")]
    bounds = {"before": (100, 149), "after": (187, 269)}
    windows = constrain_windows(indexed, bounds, 100, [(3, 4), (1, 2)])
    assert windows == [(0, 2), (5, 8)]
    assert [span[:2] for span in align_tokens(emissions, [[2], [2]], 0, 1, windows=windows)] == [(1, 2), (6, 7)]
