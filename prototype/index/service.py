#!/usr/bin/env python3
"""HTTP control plane for Elastic Workflows → hybrid indexer orchestration.

Endpoints match workflows/nightly-hybrid-index.yaml:
  GET  /checkpoint?dataset=...
  POST /runs
  GET  /runs/{run_id}
  POST /runs/{run_id}/publish
  GET  /health
"""

from __future__ import annotations

import argparse
import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from checkpoint import dataset_paths, load_checkpoint, load_current_manifest, utc_now
from incremental import publish_run, run_incremental

RUNS: dict[str, dict[str, Any]] = {}
LOCK = threading.Lock()


def _json_body(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length") or 0)
    if length <= 0:
        return {}
    raw = handler.rfile.read(length)
    if not raw:
        return {}
    return json.loads(raw.decode("utf-8"))


def _send(handler: BaseHTTPRequestHandler, code: int, payload: dict[str, Any]) -> None:
    body = json.dumps(payload).encode("utf-8")
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


class Handler(BaseHTTPRequestHandler):
    server_version = "hybrid-indexer/0.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[indexer] {self.address_string()} {fmt % args}", flush=True)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        if parsed.path == "/health":
            _send(self, 200, {"status": "ok", "time": utc_now()})
            return
        if parsed.path == "/checkpoint":
            dataset = (qs.get("dataset") or ["cloudwatch"])[0]
            index_root = Path(self.server.index_root)  # type: ignore[attr-defined]
            paths = dataset_paths(index_root, dataset)
            cp = load_checkpoint(paths["checkpoint"])
            _send(self, 200, cp)
            return
        if parsed.path.startswith("/runs/"):
            run_id = parsed.path.split("/", 2)[2]
            with LOCK:
                run = RUNS.get(run_id)
            if run is None:
                _send(self, 404, {"error": "run_not_found", "run_id": run_id})
                return
            _send(self, 200, run)
            return
        _send(self, 404, {"error": "not_found", "path": parsed.path})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        body = _json_body(self)
        if parsed.path == "/runs":
            run_id = uuid.uuid4().hex[:12]
            dataset = body.get("dataset") or "cloudwatch"
            raw_prefix = Path(body.get("raw_prefix") or self.server.raw_prefix)  # type: ignore[attr-defined]
            index_root = Path(body.get("index_prefix") or body.get("index_root") or self.server.index_root)  # type: ignore[attr-defined]
            # Accept s3:// placeholders by mapping to local roots configured on the server.
            if str(raw_prefix).startswith("s3://"):
                raw_prefix = Path(self.server.raw_prefix)  # type: ignore[attr-defined]
            if str(index_root).startswith("s3://"):
                index_root = Path(self.server.index_root)  # type: ignore[attr-defined]
            mode = body.get("mode") or "incremental"
            dry_run = bool(body.get("dry_run") or mode == "dry_run")
            force = bool(body.get("force_reindex"))
            rows_per_segment = int(body.get("rows_per_segment") or 25_000)
            auto_publish = body.get("auto_publish")
            if auto_publish is None:
                auto_publish = True

            run: dict[str, Any] = {
                "run_id": run_id,
                "status": "running",
                "dataset": dataset,
                "raw_prefix": str(raw_prefix),
                "index_root": str(index_root),
                "mode": mode,
                "started_at": utc_now(),
            }
            with LOCK:
                RUNS[run_id] = run

            def worker() -> None:
                try:
                    result = run_incremental(
                        raw_prefix,
                        index_root,
                        dataset,
                        rows_per_segment=rows_per_segment,
                        dry_run=dry_run,
                        force_reindex=force,
                        publish=bool(auto_publish) and not dry_run,
                    )
                    with LOCK:
                        RUNS[run_id].update(result)
                        RUNS[run_id]["finished_at"] = utc_now()
                        st = result.get("status") or "succeeded"
                        if st == "indexed_unpublished":
                            RUNS[run_id]["status"] = "awaiting_publish"
                        else:
                            # Preserve noop / dry_run / succeeded / failed for the workflow.
                            RUNS[run_id]["status"] = st
                except Exception as exc:  # noqa: BLE001 — surface to workflow
                    with LOCK:
                        RUNS[run_id]["status"] = "failed"
                        RUNS[run_id]["error"] = str(exc)
                        RUNS[run_id]["finished_at"] = utc_now()

            threading.Thread(target=worker, daemon=True).start()
            _send(self, 202, {"run_id": run_id, "status": "running"})
            return

        if parsed.path.startswith("/runs/") and parsed.path.endswith("/publish"):
            run_id = parsed.path.split("/")[2]
            with LOCK:
                run = RUNS.get(run_id)
            if run is None:
                _send(self, 404, {"error": "run_not_found", "run_id": run_id})
                return
            if run.get("status") == "succeeded" and run.get("published_manifest"):
                _send(self, 200, {"run_id": run_id, "status": "succeeded", "already_published": True})
                return
            pending = run.get("pending_publish")
            if not pending:
                _send(
                    self,
                    400,
                    {
                        "error": "nothing_to_publish",
                        "status": run.get("status"),
                        "hint": "start run with auto_publish=false to stage segments first",
                    },
                )
                return
            require_validation = bool((body or {}).get("require_validation", True))
            if require_validation:
                for seg in run.get("new_segments") or []:
                    ehyb = Path(run["index_root"]) / f"dataset={run['dataset']}" / seg["ehyb_path"]
                    if not ehyb.exists() or ehyb.stat().st_size <= 0:
                        _send(self, 400, {"error": "validation_failed", "missing": str(ehyb)})
                        return
            paths = dataset_paths(Path(run["index_root"]), run["dataset"])
            existing = load_current_manifest(paths)
            existing_segments = list(existing.get("segments", [])) if existing else []
            published = publish_run(
                index_root=Path(run["index_root"]),
                dataset=run["dataset"],
                new_metas=pending["new_metas"],
                object_updates=pending["object_updates"],
                next_segment_seq=pending["next_segment_seq"],
                existing_segments=existing_segments,
            )
            with LOCK:
                RUNS[run_id].update(published)
                RUNS[run_id]["status"] = "succeeded"
                RUNS[run_id]["published_at"] = utc_now()
                RUNS[run_id].pop("pending_publish", None)
            _send(self, 200, {"run_id": run_id, "status": "succeeded", **published})
            return

        _send(self, 404, {"error": "not_found", "path": parsed.path})


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--raw-prefix", type=Path, required=True)
    parser.add_argument("--index-root", type=Path, required=True)
    args = parser.parse_args()

    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    httpd.raw_prefix = str(args.raw_prefix.resolve())  # type: ignore[attr-defined]
    httpd.index_root = str(args.index_root.resolve())  # type: ignore[attr-defined]
    print(
        f"hybrid indexer listening on http://{args.host}:{args.port} "
        f"raw={httpd.raw_prefix} index={httpd.index_root}",
        flush=True,
    )
    httpd.serve_forever()


if __name__ == "__main__":
    main()
