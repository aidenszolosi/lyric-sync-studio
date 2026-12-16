"""Local UTF-8 JSON Lines worker."""

import argparse
import json
import sys
import traceback
from importlib.metadata import version
from pathlib import Path
from threading import Event, Lock, Thread

from .errors import Cancelled, LyricSyncError

VERSION = 1
MAX_REQUEST_BYTES = 65_536


def error(request_id, code, message):
    return {"v": VERSION, "id": request_id, "error": {"code": code, "message": message}}


def run(incoming, outgoing, root=None, model_path=None):
    output_lock = Lock()
    job_lock = Lock()
    active = None

    def send(message):
        with output_lock:
            print(json.dumps(message, ensure_ascii=True, allow_nan=False), file=outgoing, flush=True)

    def event(event_name, job_id, request_id, **payload):
        send({"v": VERSION, "event": event_name, "job_id": job_id, "id": request_id, **payload})

    def perform(job_id, request_id, manifest, cancelled):
        nonlocal active
        from .jobs import align_job

        def progress(stage, fraction):
            event("progress", job_id, request_id, stage=stage, fraction=fraction)

        try:
            artifact = align_job(manifest, model_path, progress, cancelled.is_set)
            event("result", job_id, request_id, state="succeeded", artifact=artifact)
        except Cancelled:
            event("cancelled", job_id, request_id, state="cancelled")
        except (LyricSyncError, OSError, ValueError) as exc:
            event("failed", job_id, request_id, state="failed",
                  error={"code": getattr(exc, "code", "input_error"), "message": str(exc)})
        except Exception:
            traceback.print_exc(file=sys.stderr)
            event("failed", job_id, request_id, state="failed",
                  error={"code": "runtime_error", "message": "Alignment failed. Consult the worker diagnostics."})
        finally:
            with job_lock:
                active = None

    connected = False
    while raw := incoming.readline(MAX_REQUEST_BYTES + 1):
        if len(raw) > MAX_REQUEST_BYTES:
            send(error(None, "invalid_request", "Protocol message exceeds the size limit."))
            break
        try:
            request = json.loads(raw)
            if not isinstance(request, dict):
                raise ValueError()
            request_id = request.get("id")
            method = request.get("method")
            params = request.get("params")
            if (not isinstance(request_id, str) or not request_id or len(request_id) > 128
                    or not isinstance(method, str) or not isinstance(params, dict)):
                raise ValueError()
        except (UnicodeError, ValueError):
            send(error(None, "invalid_request", "Expected a request object with id, method and params."))
            continue

        if type(request.get("v")) is not int or request["v"] != VERSION:
            send(error(request_id, "unsupported_version", "Protocol version 1 is required."))
            continue
        if not connected and method != "hello":
            send(error(request_id, "handshake_required", "Call hello before sending other requests."))
            continue
        if method == "hello":
            connected = True
            result = {"protocol": VERSION, "engine_version": version("lyricsync-studio"),
                      "methods": ["hello", "ping"], "capabilities": []}
            if root is not None:
                result["methods"].extend(["align", "cancel"])
                result["capabilities"].append({"alignment_languages": ["en"], "max_concurrent_jobs": 1})
        elif method == "ping":
            result = {"alive": True}
        elif method == "align" and root is not None:
            from .jobs import locate_manifest

            try:
                job_id, manifest = locate_manifest(root, params)
            except LyricSyncError as exc:
                send(error(request_id, exc.code, str(exc)))
                continue
            with job_lock:
                if active is not None:
                    send(error(request_id, "busy", "The worker is already processing a job."))
                    continue
                cancelled = Event()
                thread = Thread(target=perform, args=(job_id, request_id, manifest, cancelled))
                active = (job_id, cancelled, thread)
                send({"v": VERSION, "id": request_id, "result": {"job_id": job_id, "state": "running"}})
                thread.start()
            continue
        elif method == "cancel" and root is not None:
            with job_lock:
                if active is None or active[0] != params.get("job_id"):
                    send(error(request_id, "unknown_job", "The worker is not processing this job."))
                    continue
                active[1].set()
                result = {"job_id": active[0], "state": "cancelling"}
        else:
            send(error(request_id, "unknown_method", f"Unknown worker method {method!r}."))
            continue
        send({"v": VERSION, "id": request_id, "result": result})
    with job_lock:
        unfinished = active
        if unfinished is not None:
            unfinished[1].set()
    if unfinished is not None:
        unfinished[2].join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-root", type=Path)
    parser.add_argument("--model-dir", type=Path)
    args = parser.parse_args()
    root = args.job_root.resolve(strict=True) if args.job_root is not None else None
    if root is not None and not root.is_dir():
        parser.error("--job-root must be an existing local directory")
    run(sys.stdin.buffer, sys.stdout, root=root, model_path=args.model_dir)


if __name__ == "__main__":
    main()
