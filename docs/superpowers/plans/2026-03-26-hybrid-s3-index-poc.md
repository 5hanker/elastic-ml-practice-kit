# Hybrid S3 Persistent Index PoC — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use executing-plans to implement this plan task-by-task.

**Goal:** Prove a ChaosSearch-like “index once in S3, query many times” path for CloudWatch-style GZIP JSON that is **faster than rescanning raw files** while keeping **index storage close to (ideally ≤) raw GZIP size**.

**Architecture decision:** Approach **A** — hybrid immutable segments + manifest, consumed later by an ES|QL Data Federation `FormatReader`. Standalone indexer first (Phase 2); ES reader is Phase 3.

**Storage policy (non-negotiable for this PoC):**
- Index only query-useful fields (`@timestamp`, `service.name`, `log_group`, `level`, `message`).
- Tokenized inverted index on `message` only (no n-gram explosion unless benchmarks force it).
- Dictionary + ZSTD columnar blocks for dimensions; ZSTD doc blocks for retrieval.
- No full raw JSON `_source` blob duplication.
- Publish manifest only after segment validation.

**Tech:** Python 3 + PyArrow + Zstandard + PyRoaring for a fast PoC. Phase 3 ES plugin may swap text postings to Lucene codecs without changing manifest semantics.

---

## File map

| Path | Responsibility |
|------|----------------|
| `prototype/fixtures/generate_cloudwatch_logs.py` | Synthetic CloudWatch-like NDJSON.GZ |
| `prototype/index/writer.py` | Build hybrid segments + manifest |
| `prototype/index/format.py` | On-disk layout constants / schema |
| `prototype/query/scan_gzip.py` | Baseline: scan GZIP NDJSON |
| `prototype/query/scan_parquet.py` | Baseline: Parquet ZSTD |
| `prototype/query/scan_hybrid.py` | Query hybrid segments |
| `prototype/bench/run_bench.py` | Storage + query benchmarks |
| `prototype/README.md` | Reproduce instructions |
| `docs/format-spec.md` | Segment/manifest format |

---

## Tasks

### Task 1: Fixtures + format spec stub
Generate representative logs; document layout.

### Task 2: Hybrid writer
Write segments (columnar + inverted + docs) and manifest/checkpoint.

### Task 3: Three query paths
GZIP scan, Parquet scan, hybrid (prune + postings + columnar agg).

### Task 4: Benchmarks + decision notes
Compare size and latency; tune compression if index > raw GZIP.
