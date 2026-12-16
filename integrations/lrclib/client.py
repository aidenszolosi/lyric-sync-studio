"""Read-only LRCLIB v1 client. Only public track signatures cross the boundary."""

import json
import math
import time
import unicodedata
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from lyric_sync.exporters import LRC_METADATA, LRC_TIME

ORIGIN = "https://lrclib.net"
USER_AGENT = "LyricSyncStudio/0.1.0"
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_RETRY_WAIT = 12
DURATION_TOLERANCE_SECONDS = 2
TRANSIENT_STATUSES = {429, 500, 502, 503, 504}


class ProviderError(Exception):
    def __init__(self, code, message, retry_after=None):
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after


class SameOrigin(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if req.get_method() != "GET" or target.scheme != "https" or target.netloc != "lrclib.net":
            raise ProviderError("redirect", "LRCLIB redirected outside its HTTPS origin.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def clean_text(value):
    return unicodedata.normalize("NFKC", value).strip().casefold()


def search_params(title, artist="", album=""):
    parts = (title, artist, album)
    if any(not isinstance(text, str) or len(text) > 300 or any(ord(c) < 32 for c in text) for text in parts):
        raise ProviderError("metadata", "Track metadata must fit within 300 characters per field.")
    if not title.strip():
        raise ProviderError("metadata", "Enter a track title to search LRCLIB.")
    return {key: value.strip() for key, value in zip(("track_name", "artist_name", "album_name"), parts) if value.strip()}


@dataclass(frozen=True)
class Signature:
    title: str
    artist: str
    album: str
    duration_ms: int

    def __post_init__(self):
        parts = (self.title, self.artist, self.album)
        if any(not isinstance(text, str) or len(text) > 300 or any(ord(c) < 32 for c in text) for text in parts):
            raise ProviderError("metadata", "Track metadata must fit within 300 characters per field.")
        if not self.title.strip() or not self.artist.strip():
            raise ProviderError("metadata", "Enter the track title and artist before looking up lyrics.")
        if type(self.duration_ms) is not int or not 1000 <= self.duration_ms <= 3_600_000:
            raise ProviderError("metadata", "LRCLIB requires a duration from 1 to 3,600 seconds.")

    def exact_params(self):
        return {
            "track_name": self.title.strip(), "artist_name": self.artist.strip(),
            "album_name": self.album.strip(), "duration": (self.duration_ms + 500) // 1000,
        }


@dataclass(frozen=True)
class Record:
    id: int
    title: str
    artist: str
    album: str
    duration_seconds: float
    instrumental: bool
    plain: str | None
    synced: str | None
    has_word_sync: bool

    def matches(self, signature):
        return (
            all(clean_text(got) == clean_text(want)
                for got, want in ((self.title, signature.title), (self.artist, signature.artist),
                                  (self.album, signature.album)))
            and abs(self.duration_seconds - signature.duration_ms / 1000) <= DURATION_TOLERANCE_SECONDS
        )

    def reference_lyrics(self):
        if self.instrumental:
            raise ProviderError("no_lyrics", "This LRCLIB recording is marked instrumental.")
        if self.plain and self.plain.strip():
            return self.plain
        if self.synced:
            lines = []
            for text in self.synced.splitlines():
                if LRC_METADATA.fullmatch(text.strip()):
                    continue
                if LRC_TIME.match(text):
                    while match := LRC_TIME.match(text):
                        text = text[match.end():]
                    text = text.removeprefix(" ")
                lines.append(text)
            lyrics = "\n".join(lines)
            if lyrics.strip():
                return lyrics
        raise ProviderError("no_lyrics", "This LRCLIB recording has no editable lyric text.")

    @classmethod
    def from_json(cls, data):
        if not isinstance(data, dict):
            raise ProviderError("invalid_response", "LRCLIB returned an invalid record.")
        identifier = data.get("id")
        duration = data.get("duration")
        title = data.get("trackName", data.get("name"))
        metadata = [title, data.get("artistName"), data.get("albumName")]
        lyrics = [data.get("plainLyrics"), data.get("syncedLyrics")]
        instrumental, word_sync = data.get("instrumental"), data.get("hasWordSync", False)
        if (type(identifier) is not int or not 0 < identifier <= 9_007_199_254_740_991 or type(duration) not in (int, float)
                or not 0 < duration <= 3600 or not math.isfinite(duration)
                or any(not isinstance(item, str) for item in metadata)
                or any(item is not None and not isinstance(item, str) for item in lyrics)
                or type(instrumental) is not bool or type(word_sync) is not bool):
            raise ProviderError("invalid_response", "LRCLIB returned an invalid record.")
        return cls(identifier, *metadata, float(duration), instrumental, *lyrics, word_sync)


def retry_seconds(headers):
    value = headers.get("Retry-After")
    if value is None:
        return None
    if value.isdecimal() and len(value) < 10:
        return int(value)
    try:
        deadline = parsedate_to_datetime(value)
        return max(0, math.ceil((deadline - datetime.now(timezone.utc)).total_seconds()))
    except (TypeError, ValueError, OverflowError):
        return None


class Client:
    def __init__(self, opener=None, wait=time.sleep):
        self._open = opener or build_opener(SameOrigin()).open
        self._wait = wait

    def _get(self, path, params=()):
        url = f"{ORIGIN}{path}"
        if params:
            url += f"?{urlencode(params)}"
        request = Request(url, headers={
            "User-Agent": USER_AGENT, "Accept": "application/json",
        })
        for attempt in range(3):
            delay = None
            try:
                with self._open(request, timeout=10) as response:
                    payload = response.read(MAX_RESPONSE_BYTES + 1)
                if len(payload) > MAX_RESPONSE_BYTES:
                    raise ProviderError("invalid_response", "LRCLIB returned an oversized response.")
                try:
                    return json.loads(payload)
                except (UnicodeError, ValueError) as exc:
                    raise ProviderError("invalid_response", "LRCLIB returned invalid JSON.") from exc
            except HTTPError as exc:
                try:
                    code = exc.code
                    delay = retry_seconds(exc.headers)
                finally:
                    exc.close()
                if code == 404:
                    raise ProviderError("not_found", "LRCLIB has no matching record.") from exc
                if code not in TRANSIENT_STATUSES:
                    raise ProviderError("remote_error", f"LRCLIB returned HTTP {code}.") from exc
                error = ProviderError("rate_limit" if code == 429 else "remote_error", f"LRCLIB returned HTTP {code}.", delay)
            except (URLError, TimeoutError, OSError, HTTPException):
                error = ProviderError("offline", "LRCLIB could not be reached.")
            if attempt >= 2 or (delay is not None and delay > MAX_RETRY_WAIT):
                raise error
            self._wait(max(2 ** attempt, delay or 0))
        raise AssertionError("Retry loop must return or raise.")

    def exact(self, signature):
        try:
            return Record.from_json(self._get("/api/get", signature.exact_params()))
        except ProviderError as exc:
            if exc.code != "not_found":
                raise
            return None

    def by_id(self, record_id):
        if type(record_id) is not int or not 0 < record_id <= 9_007_199_254_740_991:
            raise ProviderError("metadata", "Enter a valid LRCLIB record ID.")
        try:
            result = Record.from_json(self._get(f"/api/get/{record_id}"))
        except ProviderError as exc:
            if exc.code != "not_found":
                raise
            return None
        if result.id != record_id:
            raise ProviderError("invalid_response", "LRCLIB returned a different recording.")
        return result

    def search(self, title, artist="", album=""):
        search = self._get("/api/search", search_params(title, artist, album))
        if not isinstance(search, list):
            raise ProviderError("invalid_response", "LRCLIB returned an invalid search response.")
        return list({record.id: record for record in map(Record.from_json, search[:20])}.values())

    def lookup(self, signature, *, include_versions=False):
        exact = None if include_versions else self.exact(signature)
        if exact is not None and exact.matches(signature):
            return {"state": "exact", "records": [asdict(exact)]}
        records = {}
        if exact is not None:
            records[exact.id] = exact
        for record in self.search(signature.title, signature.artist, signature.album):
            records[record.id] = record
        ordered = sorted(records.values(), key=lambda record: abs(record.duration_seconds - signature.duration_ms / 1000))
        return {"state": "candidates" if ordered else "empty", "records": [asdict(record) for record in ordered]}
