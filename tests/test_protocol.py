import json
import subprocess
import sys
from importlib.metadata import version


def test_worker_handshakes_heartbeats_and_reports_errors():
    messages = [
        {"v": 2, "id": "unsupported", "method": "hello", "params": {}},
        {"v": 1, "id": "before-hello", "method": "ping", "params": {}},
        {"v": 1, "id": "connection", "method": "hello", "params": {}},
        {"v": 1, "id": "heartbeat", "method": "ping", "params": {}},
        {"v": 1, "id": "unknown", "method": "fake", "params": {}},
    ]
    worker = subprocess.run(
        [sys.executable, "-m", "lyric_sync.worker"],
        input="garbage\n" + "".join(json.dumps(message) + "\n" for message in messages),
        timeout=20, check=True, capture_output=True, encoding="utf-8",
    )
    responses = [json.loads(line) for line in worker.stdout.splitlines()]
    assert responses[0]["error"]["code"] == "invalid_request"
    assert responses[1]["error"]["code"] == "unsupported_version"
    assert responses[2]["error"]["code"] == "handshake_required"
    assert responses[3]["id"] == "connection"
    assert responses[3]["result"]["protocol"] == 1
    assert responses[3]["result"]["engine_version"] == version("lyricsync-studio")
    assert responses[4]["result"] == {"alive": True}
    assert responses[5]["error"]["code"] == "unknown_method"
