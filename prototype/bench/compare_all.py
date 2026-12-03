#!/usr/bin/env python3
"""Merge federation PoC benches with ingested Elasticsearch ES|QL results."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "out"


def main() -> None:
    # Refresh federation benches (gzip / parquet / hybrid).
    subprocess.check_call([sys.executable, str(ROOT / "bench" / "run_bench.py")])
    fed = json.loads((OUT / "bench-results.json").read_text(encoding="utf-8"))

    subprocess.check_call(
        [
            sys.executable,
            str(ROOT / "bench" / "es_ingest_and_query.py"),
            "--input",
            str(ROOT / "data" / "cloudwatch-sample.json.gz"),
            "--out",
            str(OUT / "es-bench-results.json"),
        ]
    )
    es = json.loads((OUT / "es-bench-results.json").read_text(encoding="utf-8"))

    gzip_bytes = fed["storage_bytes"]["gzip_ndjson"]
    combined = {
        "workload": fed["workload"],
        "storage": {
            "gzip_ndjson_bytes": gzip_bytes,
            "parquet_zstd_bytes": fed["storage_bytes"]["parquet_zstd"],
            "hybrid_with_messages_bytes": fed["storage_bytes"]["hybrid_index_with_messages"],
            "hybrid_core_bytes": fed["storage_bytes"]["hybrid_index_core_no_messages"],
            "elasticsearch_index_bytes": es["ingest"]["store_bytes"],
            "ratios_vs_gzip": {
                "parquet": fed["storage_bytes"]["parquet_vs_gzip"],
                "hybrid_with_messages": fed["storage_bytes"]["hybrid_with_messages_vs_gzip"],
                "hybrid_core": fed["storage_bytes"]["hybrid_core_vs_gzip"],
                "elasticsearch_ingested": round(es["ingest"]["store_bytes"] / gzip_bytes, 3),
            },
            "notes": {
                "gzip": "raw archive in object storage",
                "hybrid": "S3-resident searchable segments (federation target)",
                "elasticsearch": "fully ingested Lucene index on local disk (includes _source + inverted index + doc values)",
            },
        },
        "ingest": {
            "elasticsearch_docs": es["ingest"]["docs"],
            "elasticsearch_ingest_seconds": es["ingest"]["ingest_seconds"],
            "hybrid_index_build": "see writer stdout in run_bench (index-once offline job)",
        },
        "query_latency_seconds": {
            **{q["engine"]: q.get("seconds") for q in fed["queries"]},
            **{q["engine"]: q.get("seconds") for q in es["queries"] if "seconds" in q},
        },
        "query_hits": {
            **{q["engine"]: q.get("hits") for q in fed["queries"]},
            **{q["engine"]: q.get("hits") for q in es["queries"] if "hits" in q},
        },
        "query_bytes_read": {
            **{q["engine"]: q.get("bytes_read") for q in fed["queries"]},
            "elasticsearch_ingested": "local Lucene (not S3 GET bytes); cluster holds full index",
        },
        "federation_queries": fed["queries"],
        "elasticsearch_queries": es["queries"],
        "interpretation": [
            "Ingested Elasticsearch is the hot-tier speed ceiling for this dataset on local disk.",
            "Hybrid S3 index aims for ChaosSearch-like behavior: keep history in object storage, avoid full cluster residency.",
            "Compare storage carefully: ES index was ~5x GZIP here; hybrid stayed ~1x GZIP.",
            "ES LIKE/MATCH_PHRASE hit counts should align with federation LIKE (phrase) path.",
        ],
    }
    out = OUT / "comparison-all.json"
    out.write_text(json.dumps(combined, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(combined, indent=2))
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
