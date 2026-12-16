"""Revision-bound publication workflow. Network transport is explicit."""

import hashlib
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from http.client import HTTPException
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from lyric_sync.exporters import render
from lyric_sync.project import validate

from .client import Client, ORIGIN, USER_AGENT, ProviderError, Record, SameOrigin, Signature, retry_seconds

CHALLENGE_SECONDS = 90
CHALLENGE_ATTEMPTS = 100_000_000
PREFIX = re.compile(r"[A-Za-z0-9]{1,128}", re.ASCII)
DIGEST = re.compile(r"[0-9a-fA-F]{64}", re.ASCII)
LYRIC_TAG = re.compile(r"^\[(ti|ar|al):[^\r\n]*\]$", re.IGNORECASE)


def encode(payload):
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


@dataclass(frozen=True)
class Prepared:
    project_id: str
    revision: int
    confirmation_hash: str
    payload_hash: str
    payload: bytes
    signature: Signature
    existing: Record | None
    target_record_id: int | None = None


@dataclass(frozen=True)
class Receipt:
    state: str
    payload_hash: str
    timestamp_utc: str
    status: int | None
    record_id: int | None
    message: str | None = None


class AmbiguousPublication(ProviderError):
    def __init__(self, status=None):
        super().__init__("ambiguous_publish", "The publish response did not establish whether LRCLIB received the lyrics.")
        self.status = status


class RejectedPublication(ProviderError):
    def __init__(self, status, retry_after=None):
        super().__init__("rejected", f"LRCLIB rejected the submission with HTTP {status}.", retry_after)
        self.status = status


class Transport(Protocol):
    def exact(self, signature: Signature) -> Record | None: ...
    def by_id(self, record_id: int) -> Record | None: ...
    def challenge(self) -> tuple[str, str]: ...
    def publish_once(self, payload: bytes, token: str) -> int: ...


def compare_lyrics(source, outgoing):
    def normalized(value):
        return [line.strip() for line in (value or "").splitlines() if line.strip() and not LYRIC_TAG.fullmatch(line.strip())]

    return normalized(source) == normalized(outgoing)


def same_version(record, payload, signature):
    return record is not None and record.matches(signature) and compare_lyrics(record.plain, payload["plainLyrics"]) \
        and compare_lyrics(record.synced, payload["syncedLyrics"])


def prepare(snapshot, *, rights_attested, transport: Transport):
    """Construct the exact payload for display and check existing records with one read."""
    if rights_attested is not True:
        raise ProviderError("rights_required", "Confirm your right to publish these lyrics.")
    validate(snapshot)
    metadata = snapshot["metadata"]
    signature = Signature(metadata["title"], metadata["artist"], metadata["album"], snapshot["audio"]["duration_ms"])
    target = snapshot.get("lrclib_record_id")
    if not signature.album.strip() and target is None:
        raise ProviderError("metadata", "Enter the release or album name before publishing.")
    meaningful = [line for line in snapshot["lines"] if line["text"].strip()]
    if not meaningful or any(line["start_ms"] is None or not line["locked"] for line in meaningful):
        raise ProviderError("approval_required", "Review and lock complete line timing before publication.")
    payload = {
        "trackName": signature.title.strip(), "artistName": signature.artist.strip(), "albumName": signature.album.strip(),
        "duration": signature.exact_params()["duration"], "plainLyrics": snapshot["raw_lyrics"],
        "syncedLyrics": render(snapshot, "lrc"),
    }
    existing = transport.exact(signature)
    if target is not None:
        if existing is None or existing.id != target or not existing.matches(signature):
            raise ProviderError("record_changed", "Track details no longer match the imported LRCLIB recording. Check the details or unlink the record.")
        payload["duration"] = existing.duration_seconds
    outgoing = encode(payload)
    payload_hash = hashlib.sha256(outgoing).hexdigest()
    binding = encode({"project_id": snapshot["project_id"], "revision": snapshot["revision"], "sha256": payload_hash})
    if same_version(existing, payload, signature):
        raise ProviderError("duplicate", "LRCLIB already has this lyric version for the track signature.")
    return Prepared(snapshot["project_id"], snapshot["revision"], hashlib.sha256(binding).hexdigest(),
                    payload_hash, outgoing, signature, existing, target)


def solve(prefix, target_hex, cancel=lambda: False, *, limit=CHALLENGE_ATTEMPTS, seconds=CHALLENGE_SECONDS):
    if not isinstance(prefix, str) or not PREFIX.fullmatch(prefix) or not isinstance(target_hex, str) or not DIGEST.fullmatch(target_hex):
        raise ProviderError("invalid_challenge", "LRCLIB returned an invalid challenge.")
    target = bytes.fromhex(target_hex)
    prefix_bytes = prefix.encode("ascii")
    deadline = time.monotonic() + min(CHALLENGE_SECONDS, seconds)
    for index in range(min(CHALLENGE_ATTEMPTS, limit)):
        if index % 1024 == 0:
            if cancel():
                raise ProviderError("cancelled", "Publishing was cancelled.")
            if time.monotonic() >= deadline:
                break
        nonce = str(index)
        if hashlib.sha256(prefix_bytes + nonce.encode("ascii")).digest() <= target:
            return f"{prefix}:{nonce}"
    raise ProviderError("challenge_limit", "No challenge solution was found within the local work limit.")


def confirm(prepared, *, project_id, revision, confirmation_hash, acknowledge_existing, transport: Transport,
            cancel=lambda: False):
    binding = encode({"project_id": project_id, "revision": revision, "sha256": prepared.payload_hash})
    if (project_id != prepared.project_id or revision != prepared.revision
            or hashlib.sha256(prepared.payload).hexdigest() != prepared.payload_hash
            or hashlib.sha256(binding).hexdigest() != prepared.confirmation_hash
            or confirmation_hash != prepared.confirmation_hash):
        raise ProviderError("stale_confirmation", "Prepare and review the outgoing lyrics again for this revision.")
    if prepared.existing is not None and acknowledge_existing is not True:
        raise ProviderError("existing_record", "Review the existing LRCLIB record before adding another version.")
    if cancel():
        raise ProviderError("cancelled", "Publishing was cancelled.")
    current = transport.exact(prepared.signature)
    if current != prepared.existing:
        raise ProviderError("record_changed", "The LRCLIB record changed. Prepare and review publication again.")
    prefix, target = transport.challenge()
    token = solve(prefix, target, cancel)
    if cancel():
        raise ProviderError("cancelled", "Publishing was cancelled.")
    ambiguous = False
    try:
        status = transport.publish_once(prepared.payload, token)
    except RejectedPublication as exc:
        return Receipt("rejected", prepared.payload_hash, datetime.now(timezone.utc).isoformat(),
                       exc.status, None, str(exc))
    except AmbiguousPublication as exc:
        ambiguous = True
        status = exc.status

    return check_publication(prepared, status, transport=transport, accepted=not ambiguous)


def check_publication(prepared, status, *, transport: Transport, accepted=False):
    """Look for an approved payload by recording without requesting a token or submitting."""
    payload_hash = hashlib.sha256(prepared.payload).hexdigest()
    if payload_hash != prepared.payload_hash:
        raise ProviderError("stale_confirmation", "The saved publication payload failed verification.")
    timestamp = datetime.now(timezone.utc).isoformat()
    try:
        found = (transport.by_id(prepared.target_record_id) if prepared.target_record_id is not None
                 else transport.exact(prepared.signature))
    except ProviderError:
        found = None
    if (same_version(found, json.loads(prepared.payload), prepared.signature)
            and (prepared.target_record_id is None or found.id == prepared.target_record_id)):
        return Receipt("verified", prepared.payload_hash, timestamp, status, found.id)
    return Receipt("accepted" if accepted else "unknown", prepared.payload_hash, timestamp, status, None)


class HttpsTransport:
    """Official REST transport. The editor can wire this after the confirmation UI is ready."""

    def __init__(self, opener=None):
        self._open = opener or build_opener(SameOrigin()).open
        self._client = Client(self._open)

    def exact(self, signature):
        return self._client.exact(signature)

    def by_id(self, record_id):
        return self._client.by_id(record_id)

    def challenge(self):
        _, data = self._post("/api/request-challenge", b"", {}, publication=False)
        try:
            decoded = json.loads(data)
            return decoded["prefix"], decoded["target"]
        except (KeyError, TypeError, UnicodeError, ValueError) as exc:
            raise ProviderError("invalid_challenge", "LRCLIB returned an invalid challenge.") from exc

    def publish_once(self, payload, token):
        status, _ = self._post("/api/publish", payload, {"X-Publish-Token": token}, publication=True)
        if status != 201:
            raise AmbiguousPublication(status)
        return status

    def _post(self, path, payload, headers, *, publication):
        request = Request(ORIGIN + path, data=payload, headers={
            "User-Agent": USER_AGENT, "Content-Type": "application/json", **headers,
        }, method="POST")
        try:
            with self._open(request, timeout=15) as response:
                return response.status, response.read(16_384)
        except HTTPError as exc:
            try:
                if publication and 500 <= exc.code < 600:
                    raise AmbiguousPublication(exc.code) from exc
                if publication and 400 <= exc.code < 500:
                    raise RejectedPublication(exc.code, retry_seconds(exc.headers)) from exc
                raise ProviderError("remote_error", f"LRCLIB returned HTTP {exc.code}.", retry_seconds(exc.headers)) from exc
            finally:
                exc.close()
        except (URLError, TimeoutError, OSError, HTTPException) as exc:
            if publication:
                raise AmbiguousPublication() from exc
            raise ProviderError("offline", "LRCLIB could not be reached.") from exc
