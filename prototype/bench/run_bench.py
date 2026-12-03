#!/usr/bin/env python3
"""Generate data, build indexes, and compare GZIP / Parquet / hybrid."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = ROOT / "out"


def run(cmd: list[str]) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.check_call(cmd)


def measure(cmd: list[str]) -> dict:
    subprocess.check_output(cmd)  # warm
    return json.loads(subprocess.check_output(cmd, text=True))


def main() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)

    gz = DATA / "cloudwatch-sample.json.gz"
    parquet = OUT / "cloudwatch-sample.parquet"
    hybrid_root = OUT / "elastic-index"
    dataset_root = hybrid_root / "dataset=cloudwatch"

    rows = "300000"
    run(
        [
            sys.executable,
            str(ROOT / "fixtures" / "generate_cloudwatch_logs.py"),
            "--out",
            str(gz),
            "--rows",
            rows,
            "--seed",
            "42",
        ]
    )
    run(
        [
            sys.executable,
            str(ROOT / "index" / "writer.py"),
            "--input",
            str(gz),
            "--out",
            str(hybrid_root),
            "--dataset",
            "cloudwatch",
            "--rows-per-segment",
            "25000",
            "--also-parquet",
            str(parquet),
        ]
    )

    phrase = "database timeout"
    # One-day window over a 14-day corpus → hybrid can prune most segments.
    start = "2026-12-03T00:00:00Z"
    end = "2026-12-04T00:00:00Z"

    results = [
        measure(
            [
                sys.executable,
                str(ROOT / "query" / "scan_gzip.py"),
                "--input",
                str(gz),
                "--phrase",
                phrase,
                "--start",
                start,
                "--end",
                end,
            ]
        ),
        measure(
            [
                sys.executable,
                str(ROOT / "query" / "scan_parquet.py"),
                "--input",
                str(parquet),
                "--phrase",
                phrase,
                "--start",
                start,
                "--end",
                end,
            ]
        ),
        measure(
            [
                sys.executable,
                str(ROOT / "query" / "scan_hybrid.py"),
                "--dataset-root",
                str(dataset_root),
                "--phrase",
                phrase,
                "--start",
                start,
                "--end",
                end,
                "--mode",
                "match",
            ]
        ),
        measure(
            [
                sys.executable,
                str(ROOT / "query" / "scan_hybrid.py"),
                "--dataset-root",
                str(dataset_root),
                "--phrase",
                phrase,
                "--start",
                start,
                "--end",
                end,
                "--mode",
                "like",
            ]
        ),
    ]

    gz_size = gz.stat().st_size
    pq_size = parquet.stat().st_size

    def is_exploded_workspace(path: Path) -> bool:
        # segments/segment-000001/meta.json  -> workspace (skip)
        # segments/segment-000001.ehyb       -> federation object (keep)
        parts = path.relative_to(dataset_root).parts
        return len(parts) >= 3 and parts[0] == "segments" and parts[1].startswith("segment-")

    hybrid_files = [
        p for p in dataset_root.rglob("*") if p.is_file() and is_exploded_workspace(p) is False
    ]
    hybrid_size = sum(p.stat().st_size for p in hybrid_files)
    # Core size: exclude message payloads from exploded workspace if present; for .ehyb,
    # approximate by summing meta/index/dims from workspace (authoritative component sizes).
    hybrid_core = 0
    for p in dataset_root.rglob("*"):
        if p.is_file() is False:
            continue
        if p.name in {"meta.json", "dims.jsonl.zst", "message.idx"} and is_exploded_workspace(p):
            hybrid_core += p.stat().st_size
        elif p.name in {"current.json", "latest.json"} or p.name.startswith("manifest-"):
            hybrid_core += p.stat().st_size

    summary = {
        "workload": {
            "rows": int(rows),
            "phrase": phrase,
            "window": {"start": start, "end": end},
            "note": "14-day corpus, 1-day query window, ~0.5% phrase rate",
        },
        "storage_bytes": {
            "gzip_ndjson": gz_size,
            "parquet_zstd": pq_size,
            "hybrid_index_with_messages": hybrid_size,
            "hybrid_index_core_no_messages": hybrid_core,
            "hybrid_with_messages_vs_gzip": round(hybrid_size / gz_size, 3),
            "hybrid_core_vs_gzip": round(hybrid_core / gz_size, 3),
            "parquet_vs_gzip": round(pq_size / gz_size, 3),
        },
        "queries": results,
    }
    out_path = OUT / "bench-results.json"
    out_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"wrote {out_path}")


if __name__ == "__main__":
    main()
