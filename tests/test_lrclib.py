import io
import json
from email.message import Message
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from lyricsync_lrclib.client import Client, ProviderError, Record, Signature

SIGNATURE = Signature("夜 & Day", "Singer/Artist", "Album", 120_240)


def record(identifier=1, duration=120.0):
    return {
        "id": identifier, "trackName": "夜 & Day", "artistName": "Singer/Artist", "albumName": "Album",
        "duration": duration, "instrumental": False, "plainLyrics": "Local test reference",
        "syncedLyrics": "[00:01.25]Local test reference", "hasWordSync": False,
    }


def failure(status, delay=None):
    headers = Message()
    if delay is not None:
        headers["Retry-After"] = str(delay)
    return HTTPError("https://lrclib.net", status, "fixture", headers, io.BytesIO())


def transport(*responses):
    queue = iter(responses)
    requests = []

    def open_fixture(request, *, timeout):
        requests.append((request, timeout))
        result = next(queue)
        if isinstance(result, Exception):
            raise result
        return io.BytesIO(result if isinstance(result, bytes) else json.dumps(result).encode("utf-8"))

    return open_fixture, requests


def test_exact_url_encoding_and_legacy_timestamped_lyrics():
    opener, requests = transport(record())
    result = Client(opener=opener).lookup(SIGNATURE)
    assert result["state"] == "exact"
    assert result["records"][0]["synced"].startswith("[00:01.25]")
    request, timeout = requests[0]
    assert request.get_method() == "GET"
    assert request.get_header("User-agent") == "LyricSyncStudio/0.1.0"
    assert timeout == 10
    url = urlsplit(request.full_url)
    assert url.path == "/api/get"
    assert parse_qs(url.query) == {
        "track_name": ["夜 & Day"], "artist_name": ["Singer/Artist"],
        "album_name": ["Album"], "duration": ["120"],
    }


def test_search_fallback_for_not_found_and_duration_mismatch():
    for first in [failure(404), record(1, 124.5)]:
        opener, requests = transport(first, [record(2, 121.1), record(1, 124.5)])
        result = Client(opener=opener).lookup(SIGNATURE)
        assert result["state"] == "candidates"
        assert [entry["id"] for entry in result["records"]] == [2, 1]
        assert urlsplit(requests[1][0].full_url).path == "/api/search"


def test_search_all_versions_includes_plain_only_when_an_exact_record_may_exist():
    untimed = {**record(2), "syncedLyrics": None, "plainLyrics": "First line\r\nSecond line"}
    opener, requests = transport([record(), untimed])
    result = Client(opener=opener).lookup(SIGNATURE, include_versions=True)
    assert result["records"][1]["plain"] == "First line\r\nSecond line"
    assert result["records"][1]["synced"] is None
    assert [urlsplit(request.full_url).path for request, _ in requests] == ["/api/search"]


def test_reference_prefers_plain_and_can_extract_text_from_synced_only_records():
    assert Record.from_json(record()).reference_lyrics() == "Local test reference"
    synced = {**record(), "plainLyrics": None,
              "syncedLyrics": "[offset:120]\n[0:01.20][0:03.45] First line\n[0:07.14] Second line"}
    assert Record.from_json(synced).reference_lyrics() == "First line\nSecond line"
    with pytest.raises(ProviderError, match="instrumental"):
        Record.from_json({**record(), "instrumental": True}).reference_lyrics()


def test_bounded_rate_limit_handling():
    opener, _ = transport(failure(429, 3), record())
    delays = []
    assert Client(opener=opener, wait=delays.append).lookup(SIGNATURE)["state"] == "exact"
    assert delays == [3]
    opener, _ = transport(failure(429, 60))
    with pytest.raises(ProviderError, match="HTTP 429") as caught:
        Client(opener=opener, wait=delays.append).lookup(SIGNATURE)
    assert caught.value.retry_after == 60
    assert delays == [3]


def test_offline_and_malformed_provider_errors():
    opener, _ = transport(*[URLError("offline") for _ in range(3)])
    with pytest.raises(ProviderError) as caught:
        Client(opener=opener, wait=lambda _: None).lookup(SIGNATURE)
    assert caught.value.code == "offline"
    opener, _ = transport(b"a network edge HTML response")
    with pytest.raises(ProviderError) as caught:
        Client(opener=opener).lookup(SIGNATURE)
    assert caught.value.code == "invalid_response"
