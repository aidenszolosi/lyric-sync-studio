"""Derive coarse reference windows from strong, monotonic acoustic phrase matches."""

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass

from .errors import LyricSyncError


@dataclass(frozen=True)
class ObservedWord:
    text: str
    first: int
    after: int


def fixed_line_span(line):
    if line["locked"] or line["source"] == "manual":
        start = line["start_ms"] if line["locked"] or line.get("fixed_start", True) else None
        end = line["end_ms"] if line["locked"] or line.get("fixed_end", True) else None
        return start, end
    return None, None


def fixed_word(word):
    return word["locked"] or word["source"] == "manual"


def manual_windows(lines, start_ms, end_ms):
    """Find the available audio interval for each editable word by lyric order."""
    lower = start_ms
    pending = []
    windows = {}

    def boundary(at):
        nonlocal lower
        if not lower <= at <= end_ms:
            raise LyricSyncError("anchor_outside_range", "A manual or locked timing is outside the vocal range. Adjust the timing or widen the vocal range.")
        for word in pending:
            windows[word] = (lower, at)
        pending.clear()
        lower = at

    for line in lines:
        start, end = fixed_line_span(line)
        if start is not None:
            if start == end_ms:
                raise LyricSyncError("anchor_outside_range", "A manual or locked start is at the vocal end. Adjust the timing or widen the vocal range.")
            boundary(start)
        for word in line["words"]:
            if fixed_word(word) or line["locked"]:
                if word["start_ms"] is not None:
                    boundary(word["start_ms"])
                    boundary(word["end_ms"])
            else:
                pending.append(word["id"])
        if end is not None:
            boundary(end)
    boundary(end_ms)
    return windows


def greedy_words(log_probs, vocab):
    characters = {index: text for text, index in vocab.items() if len(text) == 1}
    blank = vocab["<pad>"]
    divider = vocab["|"]
    previous = blank
    word = []
    first = after = 0
    for frame, index in enumerate(log_probs.argmax(axis=1)):
        if index == previous:
            if word and index in characters and index != divider:
                after = frame + 1
            continue
        previous = index
        if index == blank:
            continue
        if index not in characters or index == divider:
            if word:
                yield ObservedWord("".join(word), first, after)
                word.clear()
            continue
        if not word:
            first = frame
        word.append(characters[index])
        after = frame + 1
    if word:
        yield ObservedWord("".join(word), first, after)


def occurrences(tokens, width):
    positions = defaultdict(list)
    for index in range(len(tokens) - width + 1):
        phrase = tuple(tokens[index:index + width])
        if sum(map(len, phrase)) >= 8:
            positions[phrase].append(index)
    return positions


def reference_windows(reference, observed):
    """Return optional frame windows. Unique phrases supply evidence, never timings."""
    heard = [word.text for word in observed]
    pairs = set()
    for width in (2, 3, 4):
        actual = occurrences(heard, width)
        for phrase, refs in occurrences(reference, width).items():
            hits = actual.get(phrase, ())
            if len(refs) == len(hits) == 1:
                pairs.update((refs[0] + index, hits[0] + index) for index in range(width))

    # Longest increasing chain across reference and acoustic occurrences.
    ordered = sorted(pairs, key=lambda pair: (pair[0], -pair[1]))
    if len(ordered) < 4:
        return None, 0
    ends = []
    end_indices = []
    parents = [-1] * len(ordered)
    for idx, (_, hyp) in enumerate(ordered):
        length = bisect_left(ends, hyp)
        if length:
            parents[idx] = end_indices[length - 1]
        if length == len(ends):
            ends.append(hyp)
            end_indices.append(idx)
        else:
            ends[length] = hyp
            end_indices[length] = idx
    if len(ends) < 4:
        return None, 0
    cursor = end_indices[-1]
    chain = []
    while cursor != -1:
        chain.append(ordered[cursor])
        cursor = parents[cursor]
    chain.reverse()

    margin = 38
    last_ref = -1
    lower = 0
    windows = [(0, None) for _ in reference]
    for ref, hyp in chain:
        word = observed[hyp]
        for missing in range(last_ref + 1, ref):
            windows[missing] = (lower, word.first + margin)
        windows[ref] = (max(0, word.first - margin), word.after + margin)
        lower = max(0, word.after - margin)
        last_ref = ref
    for missing in range(last_ref + 1, len(reference)):
        windows[missing] = (lower, None)
    return windows, len(chain)
