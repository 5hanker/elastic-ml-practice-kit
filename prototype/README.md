# Hybrid S3 index PoC (Phase 2)

ChaosSearch-like **index once / query many** prototype for CloudWatch-style GZIP JSON, designed for ES|QL Data Federation Approach A (`FormatReader`).

## Goals

- Faster selective text + aggregation queries than rescanning GZIP
- Storage ≈ raw GZIP (prefer ≤)

## Reproduce

```bash
pip install -r prototype/requirements.txt
python3 prototype/bench/run_bench.py
cat prototype/out/bench-results.json
```

## Latest local results (300k rows)

Storage vs GZIP:

- hybrid core (columns + inverted index): **0.85×**
- hybrid + messages: **0.99×**
- parquet zstd: 0.26×

1-day window query for `database timeout` + counts by `service.name`:

| Engine | Seconds | Bytes read |
|--------|---------|------------|
| gzip_ndjson | 0.91 | 12.3 MB |
| parquet_zstd | 0.26 | 3.2 MB |
| **hybrid_match** | **0.17** | **1.75 MB** |
| hybrid_like | 0.20 | 2.0 MB |

## Layout

See `docs/format-spec.md`.
