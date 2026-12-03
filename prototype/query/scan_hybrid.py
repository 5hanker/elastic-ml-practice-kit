#!/usr/bin/env python3
"""Query hybrid segments: manifest prune + inverted index + slim columnar aggs."""

from __future__ import annotations

import argparse
import io
import json
import struct
import sys
import time
from collections import Counter
from pathlib import Path

import zstandard as zstd
from pyroaring import BitMap

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import parse_ts, phrase_in_message, tokenize

MAGIC = b"EIDX001\n"


def load_manifest(dataset_root: Path) -> tuple[dict, int]:
    current = json.loads((dataset_root / "manifests" / "current.json").read_text(encoding="utf-8"))
    manifest_path = dataset_root / "manifests" / current["manifest"]
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    return data, manifest_path.stat().st_size + (dataset_root / "manifests" / "current.json").stat().st_size


def load_message_index(path: Path, wanted_terms: list[str]) -> tuple[dict[str, BitMap], int]:
    blob = path.read_bytes()
    bio = io.BytesIO(blob)
    magic = bio.read(8)
    if magic != MAGIC:
        raise ValueError(f"bad index magic in {path}")
    (term_count,) = struct.unpack("<I", bio.read(4))
    wanted = set(wanted_terms)
    found: dict[str, BitMap] = {}
    for _ in range(term_count):
        (tlen,) = struct.unpack("<H", bio.read(2))
        term = bio.read(tlen).decode("utf-8")
        (rlen,) = struct.unpack("<I", bio.read(4))
        rb = bio.read(rlen)
        if term in wanted:
            found[term] = BitMap.deserialize(rb)
    return found, len(blob)


def intersect_terms(postings: dict[str, BitMap], terms: list[str]) -> BitMap:
    if not terms:
        return BitMap()
    if any(t not in postings for t in terms):
        return BitMap()
    result = postings[terms[0]].copy()
    for t in terms[1:]:
        result &= postings[t]
    return result


def load_columns(path: Path) -> tuple[dict[str, list], int]:
    """Load dims.jsonl.zst into column lists."""
    compressed = path.read_bytes()
    raw = zstd.ZstdDecompressor().decompress(compressed).decode("utf-8")
    timestamps: list[str] = []
    services: list[str] = []
    log_groups: list[str] = []
    levels: list[str] = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        timestamps.append(row["@timestamp"])
        services.append(row["service.name"])
        log_groups.append(row.get("log_group"))
        levels.append(row.get("level"))
    return {
        "@timestamp": timestamps,
        "service.name": services,
        "log_group": log_groups,
        "level": levels,
    }, len(compressed)


def load_messages(path: Path) -> tuple[list[str], int]:
    compressed = path.read_bytes()
    raw = zstd.ZstdDecompressor().decompress(compressed)
    bio = io.BytesIO(raw)
    messages: list[str] = []
    while bio.tell() < len(raw):
        (n,) = struct.unpack("<I", bio.read(4))
        messages.append(bio.read(n).decode("utf-8"))
    return messages, len(compressed)


def run(
    dataset_root: Path,
    phrase: str,
    start: str,
    end: str,
    mode: str = "match",
) -> dict:
    """
    mode=match: token intersection (ChaosSearch-like indexed search) + time + STATS
    mode=like: also phrase-verify candidates via message store (ES|QL LIKE parity)
    """
    t0 = time.perf_counter()
    start_ts = parse_ts(start)
    end_ts = parse_ts(end)
    terms = tokenize(phrase)
    bytes_read = 0

    manifest, m_bytes = load_manifest(dataset_root)
    bytes_read += m_bytes

    counts: Counter[str] = Counter()
    hits = 0
    rows_considered = 0
    segments_touched = 0
    segments_pruned = 0
    candidates_total = 0

    for seg in manifest["segments"]:
        seg_min = parse_ts(seg["time_min"])
        seg_max = parse_ts(seg["time_max"])
        if seg_max < start_ts or seg_min > end_ts:
            segments_pruned += 1
            continue
        segments_touched += 1
        seg_dir = dataset_root / seg["path"]
        meta_path = seg_dir / "meta.json"
        bytes_read += meta_path.stat().st_size
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        rows_considered += meta["row_count"]

        postings, idx_bytes = load_message_index(seg_dir / "message.idx", terms)
        bytes_read += idx_bytes
        candidates = intersect_terms(postings, terms)
        if len(candidates) == 0:
            continue
        candidates_total += len(candidates)

        cols, col_bytes = load_columns(seg_dir / "dims.jsonl.zst")
        bytes_read += col_bytes

        messages = None
        if mode == "like":
            messages, msg_bytes = load_messages(seg_dir / "messages.bin.zst")
            bytes_read += msg_bytes

        for doc_id in candidates:
            ts = parse_ts(cols["@timestamp"][doc_id])
            if ts < start_ts or ts > end_ts:
                continue
            if mode == "like":
                assert messages is not None
                if not phrase_in_message(messages[doc_id], phrase):
                    continue
            hits += 1
            counts[cols["service.name"][doc_id]] += 1

    elapsed = time.perf_counter() - t0
    return {
        "engine": f"hybrid_index_{mode}",
        "rows_scanned": rows_considered,
        "candidate_docs": candidates_total,
        "hits": hits,
        "groups": dict(counts.most_common()),
        "bytes_read": bytes_read,
        "seconds": elapsed,
        "segments_touched": segments_touched,
        "segments_pruned": segments_pruned,
    }


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--dataset-root", type=Path, required=True)
    p.add_argument("--phrase", default="database timeout")
    p.add_argument("--start", default="2026-12-01T00:00:00Z")
    p.add_argument("--end", default="2026-12-02T00:00:00Z")
    p.add_argument("--mode", choices=["match", "like"], default="match")
    args = p.parse_args()
    print(json.dumps(run(args.dataset_root, args.phrase, args.start, args.end, args.mode), indent=2))


if __name__ == "__main__":
    main()
