#!/usr/bin/env python3
"""Baseline: scan GZIP NDJSON and answer text + aggregation query."""

from __future__ import annotations

import argparse
import gzip
import json
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import parse_ts, phrase_in_message


def run(path: Path, phrase: str, start: str, end: str) -> dict:
    t0 = time.perf_counter()
    bytes_read = path.stat().st_size
    start_ts = parse_ts(start)
    end_ts = parse_ts(end)
    counts: Counter[str] = Counter()
    hits = 0
    rows = 0
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            rows += 1
            row = json.loads(line)
            ts = parse_ts(row["@timestamp"])
            if ts < start_ts or ts > end_ts:
                continue
            msg = row.get("message", "")
            if not phrase_in_message(msg, phrase):
                continue
            hits += 1
            counts[row.get("service.name", "unknown")] += 1
    elapsed = time.perf_counter() - t0
    return {
        "engine": "gzip_ndjson",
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
