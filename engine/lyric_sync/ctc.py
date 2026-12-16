"""Monotonic known-text CTC with optional reference words and acoustic gaps."""

import numpy as np

from .errors import LyricSyncError, check_cancel

MAX_TRELLIS_CELLS = 160_000_000
FILLER_COST = 1.8


def align_tokens(log_probs, words, blank, delimiter, cancel=lambda: False, progress=lambda _: None, windows=None):
    """Return frame spans and emission scores per word, or None for a skipped word."""
    if not words:
        return []
    boundaries = np.r_[0, np.cumsum([2 * len(word) for word in words])]
    state_count = int(boundaries[-1] + 1)
    frames = len(log_probs)
    if frames * state_count > MAX_TRELLIS_CELLS:
        raise LyricSyncError("resource_limit", "Reference and recording are too large for a single pass. Split them into shorter sections.")

    labels = np.full(state_count, blank)
    labels[1::2] = [token for word in words for token in word]
    in_word = labels != blank
    if windows is not None:
        left = np.repeat([first for first, _ in windows], [len(word) for word in words])
        right = np.repeat([after if after is not None else frames for _, after in windows],
                          [len(word) for word in words])
    two_steps = np.flatnonzero(in_word & (np.arange(state_count) >= 3))
    two_steps = two_steps[
        (labels[two_steps] != labels[two_steps - 2]) & ~np.isin(two_steps - 1, boundaries)
    ]
    skip_prefix = np.r_[0., np.cumsum([4.0 + 1.35 * len(word) for word in words])]
    fillers = np.maximum.reduce((log_probs[:, blank], log_probs[:, delimiter], log_probs.max(axis=1) - FILLER_COST))
    history = np.empty((frames, state_count), dtype=np.int32)
    previous = np.full(state_count, -np.inf, dtype=np.float32)
    previous[0] = 0
    identity = np.arange(state_count, dtype=np.int32)

    for frame, emissions in enumerate(log_probs):
        if frame % 128 == 0:
            check_cancel(cancel)
            progress(frame / frames)

        # Optional word deletion is an epsilon closure at word boundaries. A
        # prefix maximum makes arbitrary runs of deletions linear in the reference.
        boundary_scores = previous[boundaries] + skip_prefix
        closed = np.maximum.accumulate(boundary_scores)
        origin_indices = np.maximum.accumulate(np.where(boundary_scores == closed, np.arange(len(boundaries)), 0))
        origins = identity.copy()
        origins[boundaries] = boundaries[origin_indices]
        previous[boundaries] = closed - skip_prefix

        stay = previous
        step = np.r_[-np.inf, previous[:-1]]
        previous_state = np.where(step > stay, identity - 1, identity)
        best = np.maximum(step, stay)
        advance = previous[two_steps - 2] > best[two_steps]
        chosen = two_steps[advance]
        best[chosen] = previous[chosen - 2]
        previous_state[chosen] = chosen - 2
        history[frame] = origins[previous_state]
        previous = best + emissions[labels]
        previous[boundaries] = best[boundaries] + fillers[frame]
        if windows is not None:
            previous[1::2][(frame < left) | (frame >= right)] = -np.inf

    check_cancel(cancel)
    state = int(boundaries[np.argmax(previous[boundaries] + skip_prefix)])
    path = np.empty(frames, dtype=np.int32)
    for frame in range(frames - 1, -1, -1):
        path[frame] = state
        state = history[frame, state]

    result = []
    for first, after in zip(boundaries[:-1], boundaries[1:]):
        indices = np.flatnonzero((path > first) & (path < after) & (path % 2 != 0))
        if not indices.size:
            result.append(None)
            continue
        # Keep the geometric mean of per-character peak evidence. A long vowel
        # contributes one character's evidence regardless of how long it lasts.
        token_states = path[indices]
        starts = np.r_[0, np.flatnonzero(np.diff(token_states)) + 1]
        token_scores = log_probs[indices, labels[token_states]]
        peaks = np.maximum.reduceat(token_scores, starts)
        result.append((int(indices[0]), int(indices[-1]) + 1, float(peaks.mean())))
    progress(1.0)
    return result
