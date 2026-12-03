# Benchmark: Federation-style S3 paths vs ingested Elasticsearch

**Cluster:** Elasticsearch 9.2.1 single-node local (`hybrid-bench`)  
**Dataset:** 300,000 synthetic CloudWatch-like events (same file for all engines)  
**Query window:** 2026-12-03 → 2026-12-04  
**Query intent:** find `database timeout`, `STATS COUNT BY service.name`  
**Hit count:** **107** on every fair engine (aligned)

## Storage

| Representation | Bytes | vs GZIP |
|----------------|------:|--------:|
| GZIP NDJSON (raw / federation source) | 12.3 MB | 1.00× |
| Parquet ZSTD | 3.2 MB | 0.26× |
| Hybrid S3 index + messages (`.ehyb` only) | 11.7 MB | 0.95× |
| Hybrid core (no message store) | 10.0 MB | 0.81× |
| **Ingested Elasticsearch index** | **65.0 MB** | **5.29×** |

Ingested ES includes Lucene inverted index + doc values + `_source` on local disk. That is the storage cost of “put it all in Elastic.”

## Query latency (warm)

| Engine | Seconds | Notes |
|--------|--------:|-------|
| GZIP scan (federation raw) | 0.85 | Decompress+parse all rows |
| Parquet ZSTD (federation columnar) | 0.21 | No inverted text index |
| Hybrid MATCH (S3 index PoC) | 0.17 | Segment prune + postings; Python PoC |
| Hybrid LIKE verify | 0.18 | + candidate phrase check |
| **ES\|QL MATCH AND (ingested)** | **0.018** | Hot Lucene |
| **ES\|QL MATCH_PHRASE (ingested)** | **0.011** | Hot Lucene |
| ES\|QL LIKE (ingested) | 0.059 | Still local, wildcard path |

## How to read this for ChaosSearch-like federation

1. **Ingested Elasticsearch is the speed ceiling** for data you are willing to keep hot in the cluster.
2. **It is not free storage:** ~5.3× GZIP here.
3. **Hybrid S3 index** is the ChaosSearch-like middle path: ~1× GZIP storage, much less work than raw GZIP federation, without keeping all history as an ES index.
4. **Current ES\|QL Data Federation on raw GZIP** sits at the slow end (0.85s here) and re-reads object bytes every query.
5. This hybrid number is still a **standalone Python PoC**, not yet the JVM `FormatReader` inside Elasticsearch. Phase 3 should close more of the gap to Lucene performance while keeping S3 residency.

## Reproduce

```bash
# Requires local ES on http://127.0.0.1:9200
pip install -r prototype/requirements.txt
python3 prototype/bench/compare_all.py
cat prototype/out/comparison-all.json
```
