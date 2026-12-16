import json
from uuid import uuid4

import pytest

from lyric_sync.text import parse
from lyricsync_lrclib.client import ProviderError, Record
from lyricsync_lrclib.publish import AmbiguousPublication, confirm, prepare, solve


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
