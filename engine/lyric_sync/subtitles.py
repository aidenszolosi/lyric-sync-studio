"""Strict subtitle and word-timed karaoke exports."""

from html import escape
from xml.etree.ElementTree import Element, SubElement, tostring

from .errors import LyricSyncError

FORMATS = ("srt", "vtt", "enhanced-lrc", "ass", "ttml")
TTML_NS = "http://www.w3.org/ns/ttml"
TTML_PARAMETER_NS = "http://www.w3.org/ns/ttml#parameter"
TTML_PRESENTATION = "http://www.w3.org/ns/ttml/profile/dfxp-presentation"

ASS_HEADER = """[Script Info]
Title: LyricSync Studio
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Lyrics,Arial,55,&H00FFFFFF,&H009CD5ED,&H00000000,&H64000000,0,0,0,0,100,100,0,0,1,3,1,2,52,52,60,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def cues(project, needs_words):
    lines = []
    for index, line in enumerate(project["lines"], 1):
        if not line["text"].strip():
            continue
        if line["start_ms"] is None or line["end_ms"] is None:
            raise LyricSyncError("incomplete_export", f"Line {index} needs both start and end timing.")
        if needs_words and (not line["words"] or any(word["start_ms"] is None for word in line["words"])):
            raise LyricSyncError("incomplete_export", f"Line {index} needs timing for every word.")
        lines.append(line)
    if not lines:
        raise LyricSyncError("incomplete_export", "No timed lyric lines are available for export.")
    return lines


def timestamp(ms, separator=".", digits=3):
    hours, remainder = divmod(ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, fraction = divmod(remainder, 1000)
    if digits == 2:
        return f"{hours}:{minutes:02}:{seconds:02}{separator}{fraction // 10:02}"
    return f"{hours:02}:{minutes:02}:{seconds:02}{separator}{fraction:03}"


def centiseconds(ms):
    return (ms + 5) // 10


def lrc_clock(tick):
    minutes, remainder = divmod(tick, 6000)
    seconds, fraction = divmod(remainder, 100)
    return f"{minutes:02}:{seconds:02}.{fraction:02}"


def rounded(line):
    start = centiseconds(line["start_ms"])
    end = centiseconds(line["end_ms"])
    if end <= start:
        raise LyricSyncError("incomplete_export", "A line is shorter than the available centisecond resolution.")
    words = []
    last = start
    for word in line["words"]:
        first, after = centiseconds(word["start_ms"]), centiseconds(word["end_ms"])
        if first < last or after <= first or after > end:
            raise LyricSyncError("incomplete_export", "Word spans collide or collapse at centisecond resolution.")
        words.append((word, first, after))
        last = after
    return start, end, words


def render_subrip(lines, vtt=False):
    cues = []
    separator = "." if vtt else ","
    for index, line in enumerate(lines, 1):
        stamp = f"{timestamp(line['start_ms'], separator)} --> {timestamp(line['end_ms'], separator)}"
        content = escape(line["text"], quote=False)
        cues.append(f"{index}\n{stamp}\n{content}")
    return ("WEBVTT\n\n" if vtt else "") + "\n\n".join(cues) + "\n"


def render_enhanced(lines):
    cues = []
    previous = -1
    for line in lines:
        start, end, words = rounded(line)
        if start <= previous:
            raise LyricSyncError("incomplete_export", "Line starts collide at centisecond resolution.")
        previous = start
        cursor = 0
        text = line["text"]
        segments = [f"[{lrc_clock(start)}]"]
        for word, first, _ in words:
            at = word["char_start"]
            segments.extend((escape(text[cursor:at], quote=False), f"<{lrc_clock(first)}>"))
            cursor = at
        segments.extend((escape(text[cursor:], quote=False), f"<{lrc_clock(end)}>"))
        cues.append("".join(segments))
    return "\n".join(cues) + "\n"


def ass_text(text):
    return text.replace("\\", "\\\u200b").replace("{", r"\{").replace("}", r"\}")


def render_ass(lines):
    events = []
    for line in lines:
        start, end, words = rounded(line)
        events.append(
            f"Dialogue: 0,{timestamp(start * 10, digits=2)},{timestamp(end * 10, digits=2)},Lyrics,,0,0,0,,"
            + karaoke_text(line["text"], start, words)
        )
    return ASS_HEADER + "\n".join(events) + "\n"


def karaoke_text(text, start, words):
    clock = start
    cursor = 0
    segments = []
    for word, first, after in words:
        start_char, end_char = word["char_start"], word["char_end"]
        punctuation = text[cursor:start_char]
        if first > clock:
            segments.append(r"{\k" + str(first - clock) + "}" + ass_text(punctuation or "\u2060"))
        else:
            segments.append(ass_text(punctuation))
        segments.append(r"{\k" + str(after - first) + "}" + ass_text(text[start_char:end_char]))
        clock, cursor = after, end_char
    segments.append(ass_text(text[cursor:]))
    return "".join(segments)


def render_ttml(lines, language):
    root = Element("tt", {
        "xmlns": TTML_NS, "xmlns:ttp": TTML_PARAMETER_NS, "ttp:timeBase": "media",
        "xml:lang": language or "und", "xml:space": "preserve",
    })
    SubElement(SubElement(root, "head"), "ttp:profile", {"use": TTML_PRESENTATION})
    division = SubElement(SubElement(root, "body"), "div")
    for line in lines:
        if any(ord(char) < 32 and char != "\t" or 0xD800 <= ord(char) <= 0xDFFF or ord(char) in (0xFFFE, 0xFFFF)
               for char in line["text"]):
            raise LyricSyncError("invalid_text", "TTML requires valid XML 1.0 lyric characters.")
        start = line["start_ms"]
        paragraph = SubElement(division, "p", {"begin": f"{start}ms", "end": f"{line['end_ms']}ms"})
        node = paragraph
        cursor = 0
        for word in line["words"]:
            if word["start_ms"] is None:
                continue
            prefix = line["text"][cursor:word["char_start"]]
            if node is paragraph:
                node.text = prefix
            else:
                node.tail = prefix
            node = SubElement(paragraph, "span", {
                "begin": f"{word['start_ms'] - start}ms", "end": f"{word['end_ms'] - start}ms",
            })
            node.text = word["text"]
            cursor = word["char_end"]
        if node is paragraph:
            node.text = line["text"]
        else:
            node.tail = line["text"][cursor:]
    return tostring(root, encoding="utf-8", xml_declaration=True).decode("utf-8") + "\n"


def render(project, format):
    lines = cues(project, format in {"enhanced-lrc", "ass"})
    if format in {"srt", "vtt"}:
        return render_subrip(lines, vtt=format == "vtt")
    if format == "enhanced-lrc":
        return render_enhanced(lines)
    if format == "ass":
        return render_ass(lines)
    return render_ttml(lines, project["metadata"]["language"])
