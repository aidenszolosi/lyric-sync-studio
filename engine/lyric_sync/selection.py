"""Bound the editable section of a saved alignment revision."""

from .errors import LyricSyncError


def selected_lines(lines, selection, lower, upper):
    if not isinstance(selection, dict) or set(selection) - {
        "first_line_id", "last_line_id", "first_word_id", "last_word_id",
    }:
        raise LyricSyncError("invalid_selection", "Choose a lyric line or a range from this project.")
    lookup = {line["id"]: index for index, line in enumerate(lines)}
    try:
        first = lookup[selection["first_line_id"]]
        last = lookup[selection["last_line_id"]]
    except (KeyError, TypeError) as exc:
        raise LyricSyncError("invalid_selection", "The selected lines are no longer in the project.") from exc
    if first > last:
        raise LyricSyncError("invalid_selection", "Select lyric lines in reading order.")
    previous = next((line for line in reversed(lines[:first]) if line["start_ms"] is not None), None)
    following = next((line for line in lines[last + 1:] if line["start_ms"] is not None), None)
    if previous:
        lower = max(lower, previous["end_ms"] if previous["end_ms"] is not None else previous["start_ms"])
    if following:
        upper = min(upper, following["start_ms"])
    section = lines[first:last + 1]
    words = [word for line in section for word in line["words"]]
    ids = {word["id"]: index for index, word in enumerate(words)}
    begin, end = selection.get("first_word_id"), selection.get("last_word_id")
    temporary = []
    if begin is not None or end is not None:
        try:
            left, right = ids[begin], ids[end]
        except (KeyError, TypeError) as exc:
            raise LyricSyncError("invalid_selection", "Both word edges must be inside the selected lines.") from exc
        if left > right:
            raise LyricSyncError("invalid_selection", "Select words in reading order.")
        for word in (*words[:left], *words[right + 1:]):
            if not word["locked"]:
                temporary.append(word)
                word["locked"] = True
    if upper - lower < 25:
        raise LyricSyncError("invalid_region", "There is less than 25 ms between the neighboring timing anchors.")
    return section, lower, upper, temporary
