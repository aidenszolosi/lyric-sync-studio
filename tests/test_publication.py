import json
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

import pytest

from lyric_sync.project import replace_lyrics
from lyric_sync.text import parse
from lyricsync_lrclib.client import Client, ProviderError, Record, Signature
from lyricsync_lrclib.publish import AmbiguousPublication, HttpsTransport, check_publication, confirm, prepare, solve


def snapshot():
    lines = parse("Original test line")
    lines[0].update(start_ms=50, end_ms=800, state="aligned", source="manual", locked=True, reason=None)
    return {
        "schema_version": 1, "project_id": str(uuid4()), "revision": 7, "created_at": "2026-12-15T00:00:00Z",
        "raw_lyrics": lines[0]["text"], "lines": lines, "candidate": None,
        "metadata": {"title": "Original track", "artist": "Local fixture", "album": "Prototype", "language": "en"},
        "audio": {"path": "fixture.wav", "sha256": "0" * 64, "duration_ms": 120_000, "sample_rate": 16000, "channels": 1},
    }


class MockTransport:
    def __init__(self, ambiguous=False, visible=True):
        self.ambiguous = ambiguous
        self.visible = visible
        self.posted = []
        self.existing = None
        self.challenges = 0

    def exact(self, signature):
        if not self.posted or not self.visible:
            return self.existing
        payload = json.loads(self.posted[-1][0])
        return Record(12, signature.title, signature.artist, signature.album, payload["duration"],
                      False, payload["plainLyrics"], payload["syncedLyrics"], False)

    def by_id(self, record_id):
        if self.existing is None or self.existing.id != record_id:
            return None
        row = self.existing
        return self.exact(Signature(row.title, row.artist, row.album, round(row.duration_seconds * 1000)))

    def challenge(self):
        self.challenges += 1
        return "FixturePrefix", "F" * 64

    def publish_once(self, payload, token):
        self.posted.append((payload, token))
        if self.ambiguous:
            raise AmbiguousPublication()
        return 201


def locked_confirm(prepared, transport, **kwargs):
    params = {"project_id": prepared.project_id, "revision": prepared.revision,
              "confirmation_hash": prepared.confirmation_hash, "acknowledge_existing": False}
    return confirm(prepared, transport=transport, **(params | kwargs))


def test_prepare_requires_rights_and_complete_approved_timing():
    transport = MockTransport()
    project = snapshot()
    with pytest.raises(ProviderError, match="right to publish"):
        prepare(project, rights_attested=False, transport=transport)
    project["lines"][0]["locked"] = False
    with pytest.raises(ProviderError, match="lock complete"):
        prepare(project, rights_attested=True, transport=transport)
    assert transport.challenges == 0
    assert transport.posted == []


def test_confirmation_binding_and_verified_receipt():
    transport = MockTransport()
    prepared = prepare(snapshot(), rights_attested=True, transport=transport)
    with pytest.raises(ProviderError, match="revision"):
        locked_confirm(prepared, transport, revision=prepared.revision + 1)
    with pytest.raises(ProviderError, match="revision"):
        locked_confirm(prepared, transport, confirmation_hash="0" * 64)
    assert transport.challenges == 0
    receipt = locked_confirm(prepared, transport)
    assert receipt.state == "verified"
    assert receipt.record_id == 12
    assert receipt.payload_hash == prepared.payload_hash
    assert transport.posted == [(prepared.payload, "FixturePrefix:0")]


@pytest.mark.parametrize(("visible", "expected"), [(True, "verified"), (False, "unknown")])
def test_timeout_checks_exact_lookup_without_repeating_a_publish(visible, expected):
    transport = MockTransport(ambiguous=True, visible=visible)
    prepared = prepare(snapshot(), rights_attested=True, transport=transport)
    assert locked_confirm(prepared, transport).state == expected
    assert transport.challenges == len(transport.posted) == 1


def test_existing_content_requires_acknowledgment_and_duplicate_is_rejected():
    transport = MockTransport()
    project = snapshot()
    transport.existing = Record(
        42, "Original track", "Local fixture", "Prototype", 120, False,
        "Another version", "[00:01.00]Another version", False,
    )
    prepared = prepare(project, rights_attested=True, transport=transport)
    with pytest.raises(ProviderError, match="existing"):
        locked_confirm(prepared, transport)
    locked_confirm(prepared, transport, acknowledge_existing=True)
    with pytest.raises(ProviderError, match="already has"):
        prepare(project, rights_attested=True, transport=transport)
    assert len(transport.posted) == 1


def test_publish_back_uses_the_selected_plain_record_and_its_duration():
    transport = MockTransport()
    project = snapshot()
    project["lrclib_record_id"] = 12
    project["metadata"]["album"] = ""
    project["lines"][0]["state"] = "uncertain"
    plain = Record(12, "Original track", "Local fixture", "", 121.25, False, "Original test line", None, False)
    transport.existing = plain
    prepared = prepare(project, rights_attested=True, transport=transport)
    payload = json.loads(prepared.payload)
    assert payload["albumName"] == ""
    assert payload["duration"] == 121.25
    assert payload["syncedLyrics"].splitlines()[-1] == "[00:00.05]Original test line"
    transport.existing = Record(30, plain.title, plain.artist, plain.album, plain.duration_seconds,
                                plain.instrumental, plain.plain, plain.synced, plain.has_word_sync)
    with pytest.raises(ProviderError, match="no longer match"):
        prepare(project, rights_attested=True, transport=transport)
    with pytest.raises(ProviderError, match="changed"):
        locked_confirm(prepared, transport, acknowledge_existing=True)
    assert transport.challenges == 0
    assert not transport.posted
    transport.existing = plain
    assert locked_confirm(prepared, transport, acknowledge_existing=True).state == "verified"


def test_challenge_rejects_malformed_inputs_bounds_work_and_honors_cancellation():
    with pytest.raises(ProviderError, match="invalid challenge"):
        solve("invalid:prefix", "F" * 64)
    with pytest.raises(ProviderError, match="work limit"):
        solve("FixturePrefix", "0" * 64, limit=4)
    with pytest.raises(ProviderError, match="cancelled"):
        solve("FixturePrefix", "F" * 64, cancel=lambda: True)


@pytest.fixture
def lrclib_service():
    record = {"id": 12, "trackName": "Original track", "artistName": "Local fixture",
              "albumName": "Prototype", "duration": 120, "instrumental": False,
              "plainLyrics": "Original tset line", "syncedLyrics": None}
    state = {"record": record, "submissions": 0, "mode": "normal", "album_query": None}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, status, body):
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            route = urlsplit(self.path)
            if route.path == "/api/search":
                state["album_query"] = parse_qs(route.query).get("album_name")
                self.reply(200, [state["record"]])
            elif route.path == "/api/get":
                self.reply(200, state["record"])
            elif route.path == f"/api/get/{state['record']['id']}":
                self.reply(200, state["record"])
            else:
                self.reply(404, {})

        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            if self.path == "/api/request-challenge":
                self.reply(200, {"prefix": "FixturePrefix", "target": "f" * 64})
                return
            if self.path != "/api/publish" or self.headers["X-Publish-Token"] != "FixturePrefix:0":
                self.reply(400, {})
                return
            state["submissions"] += 1
            if state["mode"] == "rejected":
                self.reply(400, {})
                return
            state["saved"] = state["record"] | json.loads(raw)
            if state["mode"] == "disconnect":
                self.connection.shutdown(socket.SHUT_RDWR)
                return
            state["record"] = state["saved"]
            self.reply(201, {})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def send_to_fixture(request, *, timeout):
        route = urlsplit(request.full_url)
        url = f"http://127.0.0.1:{server.server_port}{route.path}"
        if route.query:
            url += f"?{route.query}"
        return urlopen(Request(url, data=request.data, headers=dict(request.header_items()),
                               method=request.get_method()), timeout=timeout)

    try:
        yield state, send_to_fixture
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_plain_record_roundtrip_and_existing_synced_revision(lrclib_service):
    service, opener = lrclib_service
    records = Client(opener).search("Original track", "Local fixture", "Prototype")
    assert service["album_query"] == ["Prototype"]
    record = records[0]
    project = snapshot()
    project["lines"][0]["locked"] = False
    project = replace_lyrics(project, record.reference_lyrics())
    project = replace_lyrics(project, project["raw_lyrics"].replace("tset", "test"))
    project["lrclib_record_id"] = record.id
    project["lines"][0].update(start_ms=50, source="manual", state="aligned", locked=True, reason=None)
    transport = HttpsTransport(opener)
    project["lrclib_record_id"] = 999
    with pytest.raises(ProviderError, match="no longer match"):
        prepare(project, rights_attested=True, transport=transport)
    assert service["submissions"] == 0
    project["lrclib_record_id"] = record.id
    prepared = prepare(project, rights_attested=True, transport=transport)
    assert locked_confirm(prepared, transport, acknowledge_existing=True).state == "verified"
    assert service["record"]["plainLyrics"] == "Original test line"
    assert service["record"]["syncedLyrics"].endswith("[00:00.05]Original test line")
    project["lines"][0]["start_ms"] = 90
    updated = prepare(project, rights_attested=True, transport=transport)
    with pytest.raises(ProviderError, match="existing"):
        locked_confirm(updated, transport)
    assert locked_confirm(updated, transport, acknowledge_existing=True).state == "verified"
    assert service["submissions"] == 2


@pytest.mark.parametrize("mode,state", [("disconnect", "unknown"), ("rejected", "rejected")])
def test_http_outcome_and_read_only_recovery(lrclib_service, mode, state):
    service, opener = lrclib_service
    service["mode"] = mode
    project = snapshot()
    project["lrclib_record_id"] = 12
    transport = HttpsTransport(opener)
    prepared = prepare(project, rights_attested=True, transport=transport)
    receipt = locked_confirm(prepared, transport, acknowledge_existing=True)
    assert receipt.state == state
    if mode == "disconnect":
        service["record"] = service["saved"]
        verified = check_publication(prepared, receipt.status, transport=transport)
        assert (verified.state, verified.record_id) == ("verified", 12)
    assert service["submissions"] == 1


def test_import_lrc_repeats_with_offset_and_keep_unmatched_rows(lrclib_service):
    from lyricsync_lrclib.import_timing import timed_snapshot

    service, _ = lrclib_service
    record = Record.from_json(service["record"] | {
        "syncedLyrics": "[offset:100]\n[00:01.00][00:04.00] Chorus\nVerse\n[00:02.00] Answer",
    })
    project = snapshot()
    project["lines"][0]["locked"] = False
    result = timed_snapshot(project, record)
    assert [(line["text"], line["start_ms"]) for line in result["lines"]] == [
        ("Chorus", 900), ("Verse", None), ("Answer", 1900), ("Chorus", 3900),
    ]
