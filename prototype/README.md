# Hybrid S3 index PoC (Phases 2–4)

ChaosSearch-like **index once / query many** prototype for CloudWatch-style GZIP JSON, designed for ES|QL Data Federation Approach A (`FormatReader`).

## Goals

- Faster selective text + aggregation queries than rescanning GZIP
- Storage ≈ raw GZIP (prefer ≤)
- Incremental nightly indexing via checkpoint + Elastic Workflows

## Reproduce

```bash
pip install -r prototype/requirements.txt
python3 prototype/bench/run_bench.py
cat prototype/out/bench-results.json

# Phase 3 Java FormatReader core + ES|QL-shaped demo
cd prototype/java/hybrid-reader
mvn -q test exec:java -Dexec.args="../../out/elastic-index/dataset=cloudwatch"

# Phase 4 incremental dry run
python3 prototype/index/dry_run_incremental.py
```

## Latest local results (300k rows)

Includes ingested Elasticsearch 9.2.1 baseline — see `docs/2026-03-26-benchmark-vs-ingested-es.md`.

| Engine | Storage vs GZIP | Query (s) | Notes |
|--------|----------------:|----------:|-------|
| gzip federation scan | 1.00× | 0.85 | today’s raw S3 path |
| parquet federation | 0.26× | 0.21 | analytics, no inverted text |
| hybrid S3 index MATCH | **0.95×** | 0.17 | `.ehyb` federation objects |
| **ES ingested MATCH_PHRASE** | **5.29×** | **0.011** | hot Lucene in cluster |

```bash
# Full comparison (needs local ES on :9200)
python3 prototype/bench/compare_all.py
```

## Layout

See `docs/format-spec.md`. Ops: `docs/2026-03-26-phase4-ops-runbook.md`.
