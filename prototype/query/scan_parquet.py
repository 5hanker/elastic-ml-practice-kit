#!/usr/bin/env python3
"""Baseline: query Parquet ZSTD with column projection."""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import parse_ts, phrase_in_message


def run(path: Path, phrase: str, start: str, end: str) -> dict:
    t0 = time.perf_counter()
    bytes_read = path.stat().st_size  # whole-file open; notes S3 GET volume upper bound for single object
    start_ts = parse_ts(start)
    end_ts = parse_ts(end)
    table = pq.read_table(path, columns=["@timestamp", "service.name", "message"])
    counts: Counter[str] = Counter()
    hits = 0
    rows = table.num_rows
    ts_col = table.column("@timestamp").to_pylist()
    svc_col = table.column("service.name").to_pylist()
    msg_col = table.column("message").to_pylist()
    for ts_s, svc, msg in zip(ts_col, svc_col, msg_col):
        ts = parse_ts(ts_s)
        if ts < start_ts or ts > end_ts:
            continue
        if not phrase_in_message(msg, phrase):
            continue
        hits += 1
        counts[svc] += 1
    elapsed = time.perf_counter() - t0
    return {
        "engine": "parquet_zstd",
        "rows_scanned": rows,
        "hits": hits,
        "groups": dict(counts.most_common()),
        "bytes_read": bytes_read,
        "seconds": elapsed,
    }


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--input", type=Path, required=True)
    p.add_argument("--phrase", default="database timeout")
    p.add_argument("--start", default="2026-12-01T00:00:00Z")
    p.add_argument("--end", default="2026-12-02T00:00:00Z")
    args = p.parse_args()
    print(json.dumps(run(args.input, args.phrase, args.start, args.end), indent=2))


if __name__ == "__main__":
    main()
