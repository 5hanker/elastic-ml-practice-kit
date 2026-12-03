#!/usr/bin/env python3
"""Build hybrid S3-index segments from CloudWatch-like GZIP NDJSON."""

from __future__ import annotations

import argparse
import gzip
import io
import json
import re
import struct
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import pyarrow as pa
import pyarrow.ipc as ipc
import zstandard as zstd
from pyroaring import BitMap

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ehyb import pack_all_segments
from format import INDEX_FIELDS, MAGIC, TEXT_FIELDS

TOKEN_RE = re.compile(r"[a-z0-9_./-]+", re.IGNORECASE)


def tokenize(text: str) -> list[str]:
    return [t.lower() for t in TOKEN_RE.findall(text)]


def read_gzip_ndjson(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            raw = json.loads(line)
            rows.append({k: _nested_get(raw, k) for k in INDEX_FIELDS})
    return rows


def _nested_get(obj: dict[str, Any], dotted: str) -> Any:
    if dotted in obj:
        return obj[dotted]
    cur: Any = obj
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def write_columns_arrow_zst(path: Path, rows: list[dict[str, Any]]) -> int:
    """Dimension columns only — message lives in the inverted index + message store."""
    # Plain utf8 columns (no Arrow dictionary) so the Java FormatReader PoC stays simple.
    table = pa.table(
        {
            "@timestamp": pa.array([r["@timestamp"] for r in rows], type=pa.string()),
            "service.name": pa.array([r["service.name"] for r in rows], type=pa.string()),
            "log_group": pa.array([r["log_group"] for r in rows], type=pa.string()),
            "level": pa.array([r["level"] for r in rows], type=pa.string()),
        }
    )
    sink = io.BytesIO()
    with ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    compressed = zstd.ZstdCompressor(level=6).compress(sink.getvalue())
    path.write_bytes(compressed)
    return len(compressed)


def write_dims_jsonl_zst(path: Path, rows: list[dict[str, Any]]) -> int:
    """Java-friendly dimension store (avoids Arrow JVM module opens in the PoC)."""
    buf = io.BytesIO()
    for row in rows:
        payload = {
            "@timestamp": row["@timestamp"],
            "service.name": row["service.name"],
            "log_group": row["log_group"],
            "level": row["level"],
        }
        buf.write(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        buf.write(b"\n")
    compressed = zstd.ZstdCompressor(level=6).compress(buf.getvalue())
    path.write_bytes(compressed)
    return len(compressed)


def write_message_store(path: Path, rows: list[dict[str, Any]]) -> tuple[int, list[tuple[int, int]]]:
    """Chunked ZSTD message store with an offset table for candidate materialization."""
    offsets: list[tuple[int, int]] = []
    raw = io.BytesIO()
    for row in rows:
        start = raw.tell()
        payload = (row["message"] or "").encode("utf-8")
        raw.write(struct.pack("<I", len(payload)))
        raw.write(payload)
        offsets.append((start, len(payload)))
    # One zstd frame for PoC compactness; offset table still enables logical row access after decode.
    compressed = zstd.ZstdCompressor(level=6).compress(raw.getvalue())
    path.write_bytes(compressed)
    return len(compressed), offsets


def write_message_index(path: Path, rows: list[dict[str, Any]]) -> int:
    postings: dict[str, BitMap] = defaultdict(BitMap)
    for doc_id, row in enumerate(rows):
        for term in set(tokenize(row["message"] or "")):
            postings[term].add(doc_id)
    out = io.BytesIO()
    out.write(MAGIC)
    terms = sorted(postings)
    out.write(struct.pack("<I", len(terms)))
    for term in terms:
        tb = term.encode("utf-8")
        if len(tb) > 65535:
            continue
        rb = postings[term].serialize()
        out.write(struct.pack("<H", len(tb)))
        out.write(tb)
        out.write(struct.pack("<I", len(rb)))
        out.write(rb)
    blob = out.getvalue()
    path.write_bytes(blob)
    return len(blob)


def write_segment(
    segment_dir: Path,
    segment_id: str,
    rows: list[dict[str, Any]],
    source_objects: list[str],
) -> dict[str, Any]:
    segment_dir.mkdir(parents=True, exist_ok=True)
    # Single dimension store (dims.jsonl.zst) — avoids Arrow+JSON duplication.
    dims_bytes = write_dims_jsonl_zst(segment_dir / "dims.jsonl.zst", rows)
    idx_bytes = write_message_index(segment_dir / "message.idx", rows)
    msg_bytes, _offsets = write_message_store(segment_dir / "messages.bin.zst", rows)
    timestamps = [r["@timestamp"] for r in rows]
    meta = {
        "segment_id": segment_id,
        "row_count": len(rows),
        "time_min": min(timestamps),
        "time_max": max(timestamps),
        "fields": list(INDEX_FIELDS),
        "text_fields": list(TEXT_FIELDS),
        "source_objects": source_objects,
        "bytes": {
            "dims": dims_bytes,
            "index": idx_bytes,
            "messages": msg_bytes,
        },
    }
    meta_path = segment_dir / "meta.json"
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    meta["bytes"]["meta"] = meta_path.stat().st_size
    meta["bytes"]["total"] = sum(meta["bytes"][k] for k in ("dims", "index", "messages", "meta"))
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return meta


def chunked(rows: list[dict[str, Any]], size: int) -> Iterable[list[dict[str, Any]]]:
    for i in range(0, len(rows), size):
        yield rows[i : i + size]


def build_dataset(
    input_gz: Path,
    out_root: Path,
    dataset: str,
    rows_per_segment: int,
) -> dict[str, Any]:
    rows = read_gzip_ndjson(input_gz)
    base = out_root / f"dataset={dataset}"
    segments_dir = base / "segments"
    manifests_dir = base / "manifests"
    checkpoints_dir = base / "checkpoints"
    for d in (segments_dir, manifests_dir, checkpoints_dir):
        d.mkdir(parents=True, exist_ok=True)

    segment_metas: list[dict[str, Any]] = []
    for i, chunk in enumerate(chunked(rows, rows_per_segment), start=1):
        seg_id = f"segment-{i:06d}"
        meta = write_segment(
            segments_dir / seg_id,
            seg_id,
            chunk,
            source_objects=[str(input_gz.name)],
        )
        segment_metas.append(meta)

    manifest_name = "manifest-000001.json"
    manifest = {
        "dataset": dataset,
        "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "segments": [
            {
                "segment_id": m["segment_id"],
                "path": f"segments/{m['segment_id']}",
                "row_count": m["row_count"],
                "time_min": m["time_min"],
                "time_max": m["time_max"],
                "bytes_total": m["bytes"]["total"],
            }
            for m in segment_metas
        ],
    }
    (manifests_dir / manifest_name).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (manifests_dir / "current.json").write_text(
        json.dumps({"manifest": manifest_name}, indent=2) + "\n", encoding="utf-8"
    )
    # Federation-friendly single-object packages (one StorageObject per segment).
    ehyb_paths = pack_all_segments(base)
    for path, meta in zip(ehyb_paths, segment_metas):
        meta["ehyb_path"] = str(path.relative_to(base))
        meta["ehyb_bytes"] = path.stat().st_size
    # Refresh manifest with .ehyb paths for FormatReader discovery.
    for entry, meta in zip(manifest["segments"], segment_metas):
        entry["ehyb_path"] = meta["ehyb_path"]
        entry["ehyb_bytes"] = meta["ehyb_bytes"]
    (manifests_dir / manifest_name).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    # Phase 4 checkpoint shape (content-addressed source objects).
    from checkpoint import sha256_file, utc_now

    src_name = input_gz.name
    checkpoint = {
        "schema_version": 1,
        "last_manifest": manifest_name,
        "indexed_objects": {
            src_name: {
                "path": str(input_gz.resolve()),
                "sha256": sha256_file(input_gz),
                "size": input_gz.stat().st_size,
                "segment_ids": [m["segment_id"] for m in segment_metas],
                "indexed_at": utc_now(),
            }
        },
        "next_segment_seq": len(segment_metas) + 1,
        "next_manifest_seq": 2,
        "rows_indexed": len(rows),
        "segments": len(segment_metas),
        "updated_at": utc_now(),
        # retained for older tooling
        "source_objects": [str(input_gz)],
    }
    (checkpoints_dir / "latest.json").write_text(json.dumps(checkpoint, indent=2) + "\n", encoding="utf-8")
    return {"rows": len(rows), "segments": segment_metas, "manifest": manifest, "ehyb_files": len(ehyb_paths)}


def also_write_parquet(rows: list[dict[str, Any]], path: Path) -> int:
    import pyarrow.parquet as pq

    table = pa.table(
        {
            "@timestamp": [r["@timestamp"] for r in rows],
            "service.name": [r["service.name"] for r in rows],
            "log_group": [r["log_group"] for r in rows],
            "level": [r["level"] for r in rows],
            "message": [r["message"] for r in rows],
        }
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path, compression="zstd", compression_level=6)
    return path.stat().st_size


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--dataset", default="cloudwatch")
    parser.add_argument("--rows-per-segment", type=int, default=50_000)
    parser.add_argument("--also-parquet", type=Path, default=None)
    args = parser.parse_args()

    result = build_dataset(args.input, args.out, args.dataset, args.rows_per_segment)
    if args.also_parquet is not None:
        rows = read_gzip_ndjson(args.input)
        size = also_write_parquet(rows, args.also_parquet)
        print(f"parquet_zstd_bytes={size}")
    total = sum(m["bytes"]["total"] for m in result["segments"])
    print(f"indexed_rows={result['rows']} segments={len(result['segments'])} hybrid_bytes={total}")


if __name__ == "__main__":
    main()
