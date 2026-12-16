"""Parse source lyrics while preserving original Unicode code-point spans."""

import re
import unicodedata
from uuid import uuid4

import regex

LINE_BREAK = re.compile(r"\r\n?|\n")
WORD = regex.compile(r"[\p{L}\p{N}][\p{L}\p{N}\p{M}]*(?:['’][\p{L}\p{N}][\p{L}\p{N}\p{M}]*)*")
STANZA = re.compile(r"\s*\[(?:chorus|verse|intro|outro|bridge|pre[- ]?chorus|hook|refrain|instrumental)(?:[\s\d:–-].*)?\]\s*", re.IGNORECASE)


def normalize(text):
    decomposed = unicodedata.normalize("NFKD", text).replace("’", "'")
    return "".join(c for c in decomposed.upper() if not unicodedata.combining(c))


def parse(raw):
    lines = []
    for text in LINE_BREAK.split(raw):
        words = []
        if not STANZA.fullmatch(text):
            for match in WORD.finditer(text):
                words.append({
                    "id": str(uuid4()), "text": match[0],
                    "char_start": match.start(), "char_end": match.end(),
                    "start_ms": None, "end_ms": None, "state": "unmatched",
                    "source": None, "confidence": None, "locked": False, "reason": "not_aligned",
                })
        lines.append({
            "id": str(uuid4()), "text": text, "words": words,
            "start_ms": None, "end_ms": None, "state": "unmatched",
            "source": None, "confidence": None, "locked": False,
            "reason": "not_aligned" if words else "non_vocal_text",
        })
    return lines
