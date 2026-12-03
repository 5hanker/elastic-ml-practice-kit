# Architecture decision

**Date:** 2026-03-26  
**Choice:** Approach **A** — hybrid immutable S3 segments + ES|QL Data Federation `FormatReader`  
**Why:** Closest ChaosSearch model inside Elastic federation: index once in object storage, query via ES|QL without a separate engine, without mounting Lucene as ES shards.

## Optimization targets (user constraint)

1. **Query speed** over rescanning GZIP JSON  
2. **Do not increase storage cost** vs raw GZIP archive  

## PoC measured result (300k synthetic CloudWatch-like rows)

Federation storage counts **`.ehyb` + manifests/checkpoints** only (not exploded indexer workspace).

| Store | Bytes vs GZIP |
|-------|----------------|
| GZIP NDJSON | 1.00× (12.3 MB) |
| Hybrid core (dims + inverted index) | **0.81×** |
| Hybrid + message store | **0.95×** |
| Parquet ZSTD | 0.26× (analytics-only baseline) |

| Engine | 1-day window text+STATS | Seconds | Bytes read |
|--------|-------------------------|---------|------------|
| GZIP scan | yes | 0.91 | 12.3 MB |
| Parquet ZSTD | yes (no inverted index) | 0.26 | 3.2 MB |
| **Hybrid MATCH** | yes | **0.17** | **1.75 MB** |
| Hybrid LIKE verify | yes | 0.20 | 2.0 MB |

Hybrid pruned 10/12 segments via time metadata; postings reduced work to 254 candidates.

## Product implications

- Keep originals under `raw/`; publish index under `elastic-index/`.
- Prefer **MATCH-style token search** on the inverted index for speed (ChaosSearch-like).  
  `LIKE` substring can verify candidates via the message store without scanning all JSON.
- Parquet remains the best *compression* baseline for analytics-only; it does **not** replace inverted text search.
- Phase 3: implement `FormatReader` in Elasticsearch that reads this manifest/segment layout.
