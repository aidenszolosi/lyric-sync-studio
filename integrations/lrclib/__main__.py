"""One local host request over stdin and a JSON response on stdout."""

import argparse
import json
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from lyric_sync.errors import LyricSyncError
from lyric_sync.project import replace_lyrics

from .client import Client, ProviderError, Record, Signature
from .import_timing import timed_snapshot
from .publish import HttpsTransport, Prepared, Receipt, check_publication, confirm, prepare


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("command", choices=["lookup", "search", "reference", "import", "timings", "prepare", "confirm", "check"],
                      nargs="?", default="lookup")
    args.add_argument("--cancel-file", type=Path)
    options = args.parse_args()
    try:
        limit = 16_384 if options.command == "lookup" else 16 * 1024 * 1024
        raw = sys.stdin.buffer.read(limit + 1)
        if len(raw) > limit:
            raise ProviderError("metadata", "The provider request exceeds its size limit.")
        try:
            data = json.loads(raw)
            if options.command == "lookup":
                include_versions = data.pop("include_versions", False)
                if type(include_versions) is not bool:
                    raise ValueError()
                result = Client().lookup(Signature(**data), include_versions=include_versions)
            elif options.command == "search":
                records = Client().search(**data)
                result = {"state": "candidates" if records else "empty", "records": [asdict(record) for record in records]}
            elif options.command == "reference":
                result = Record(**data["record"]).reference_lyrics()
            elif options.command == "import":
                lyrics = Record(**data["record"]).reference_lyrics()
                if len(lyrics.encode("utf-8")) > 2 * 1024 * 1024:
                    raise ProviderError("metadata", "The LRCLIB lyrics exceed the 2 MiB project limit.")
                result = replace_lyrics(data["snapshot"], lyrics)
            elif options.command == "timings":
                result = timed_snapshot(data["snapshot"], Record(**data["record"]))
            elif options.command == "prepare":
                prepared = prepare(
                    data["snapshot"], rights_attested=data["rights_attested"], transport=HttpsTransport(),
                )
                result = asdict(prepared)
                result["payload"] = prepared.payload.decode("utf-8")
            else:
                details = data["prepared"]
                prepared = Prepared(
                    **{**details, "payload": details["payload"].encode("utf-8"),
                       "signature": Signature(**details["signature"]),
                       "existing": Record(**details["existing"]) if details["existing"] is not None else None},
                )
                if options.command == "check":
                    result = asdict(check_publication(prepared, data.get("status"), transport=HttpsTransport(),
                                                       accepted=data.get("accepted") is True))
                else:
                    cancelled = options.cancel_file.is_file if options.cancel_file is not None else lambda: False
                    try:
                        receipt = confirm(
                            prepared, project_id=data["project_id"], revision=data["revision"],
                            confirmation_hash=data["confirmation_hash"], acknowledge_existing=data["acknowledge_existing"],
                            transport=HttpsTransport(), cancel=cancelled,
                        )
                    except ProviderError as exc:
                        # After a POST, confirm turns transport uncertainty into a receipt.
                        state = "cancelled" if exc.code == "cancelled" else "rejected"
                        receipt = Receipt(state, prepared.payload_hash, datetime.now(timezone.utc).isoformat(),
                                          None, None, str(exc))
                    result = asdict(receipt)
        except (KeyError, TypeError, UnicodeError, ValueError) as exc:
            raise ProviderError("metadata", "The LRCLIB request data is invalid.") from exc
        document = {"result": result}
    except ProviderError as exc:
        document = {"error": {"code": exc.code, "message": str(exc), "retry_after": exc.retry_after}}
    except LyricSyncError as exc:
        document = {"error": {"code": exc.code, "message": str(exc)}}
    print(json.dumps(document, ensure_ascii=True))
    return 1 if "error" in document else 0


if __name__ == "__main__":
    raise SystemExit(main())
