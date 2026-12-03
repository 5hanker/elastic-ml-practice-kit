# Phase 3: Hybrid FormatReader for ES|QL Data Federation

> **For agentic workers:** Implement task-by-task; keep Elasticsearch core untouched.

**Goal:** Make hybrid S3 segments queryable through Data Federation’s `FormatReader` SPI (Approach A).

**Architecture:** Pack each segment into one `.ehyb` object (ZIP) so `FileSourceFactory` can discover/read splits like Parquet. Java `HybridFormatReader` implements federation SPI contracts; plugin scaffold mirrors `esql-datasource-ndjson`.

**Tech Stack:** Java 21, Maven (standalone reader), ZIP segment container, existing Python indexer (+ `.ehyb` emitter), Elasticsearch DataSourcePlugin SPI (scaffold).

## Global Constraints

- Do not mutate `raw/` originals
- Elastic License 2.0 for plugin sources intended for `x-pack`
- No Enterprise license bypass
- Prefer additive plugin module; avoid core ES edits
- Storage: keep ~≤ GZIP footprint (no docs duplication)

---

### Task 1: Emit `.ehyb` segment packages from the indexer

**Files:**
- Modify: `prototype/index/writer.py`
- Create: `prototype/index/ehyb.py`
- Test: regenerate fixtures; open ZIP listing

### Task 2: Java hybrid reader core + unit tests

**Files:**
- Create: `prototype/java/hybrid-reader/**`
- Test: read PoC `.ehyb`, MATCH+STATS equivalent

### Task 3: Elasticsearch plugin scaffold

**Files:**
- Create: `elasticsearch-plugin/esql-datasource-hybrid/**` (portable into `x-pack/plugin/`)
- Docs: how to register format `elastic_hybrid` / `.ehyb`

### Task 4: ES|QL demo queries + comparison harness update

**Files:**
- Create: `docs/esql-demo-queries.md`
- Modify: `prototype/bench/compare_all.py` notes / README
