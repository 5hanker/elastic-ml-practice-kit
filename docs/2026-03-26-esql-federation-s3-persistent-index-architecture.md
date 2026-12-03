# ES|QL Data Federation: Persistent S3 Search Index — Phase 1 Architecture

**Status:** Approach A approved via product goals (speed + no storage regression). Phase 2 PoC measured — see `2026-03-26-architecture-decision.md`.  
**Investigated tree:** `elastic/elasticsearch` @ `6bc697622fffb56d1a3e94665f68032c7547be31` (`main`)  
**Audience:** Design review before Phase 2 prototype / Phase 3 reader integration

---

## 1. Verdict

Elasticsearch already has a clean **DataSourcePlugin SPI** for adding storage providers, file formats, catalogs, and codecs. The smallest viable path for a ChaosSearch-like optimized index is:

1. **Do not** invent a separate query engine.
2. **Reuse** S3 storage (`esql-datasource-s3`) and the existing external-source planning/execution pipeline.
3. **Add** a new format (or catalog) plugin that reads an immutable segment+manifest layout written beside the raw CloudWatch objects.
4. Keep indexing **out of band** (workflow-orchestrated job). Elasticsearch only **reads** published manifests.

Today, federated datasets have **no inverted index**. Docs state that `MATCH` on datasets is runtime row scan. That gap is exactly what a persistent S3 search index should close for repeated historical queries.

---

## 2. Current Data Federation architecture map

### 2.1 Product model (cluster state)

| Object | Role |
|--------|------|
| **Data source** | Connection + auth to object storage (`type: s3`, region, credentials / federated identity) |
| **Dataset** | Named queryable abstraction: resource glob, format, partition settings, optional declared schema |

Datasets share the ES|QL index namespace. `FROM cloudwatch_logs` resolves through dataset rewrite, not Lucene index resolution.

**Gate:** `esql.federation.enabled` + Enterprise license (`Federation`, `FederationLicense`). Feature is Elastic License 2.0 / x-pack; do not bypass license checks.

### 2.2 Module layout (where the code actually lives)

Core federation lives in **`x-pack/plugin/esql`**, package `org.elasticsearch.xpack.esql.datasources.*`.

Format/storage implementations are **separate plugins** discovered via `DataSourcePlugin`:

| Plugin module | Capability |
|---------------|------------|
| `esql-datasource-s3` | `StorageProvider` for `s3://`, `s3a://`, `s3n://` |
| `esql-datasource-ndjson` | NDJSON / JSONL / JSON text reader |
| `esql-datasource-csv` | CSV / TSV |
| `esql-datasource-parquet` | Columnar Parquet + filter/agg pushdown |
| `esql-datasource-orc` | ORC (similar columnar path) |
| `esql-datasource-gzip` / `zstd` / … | Whole-file decompression codecs |
| `esql-datasource-iceberg` | `TableCatalog` (snapshot/feature-flagged; manifest-style planning precedent) |

`docs/reference/query-languages/esql/esql-data-federation*.md` document the user-facing surface (preview on stack 9.6+ / serverless).

### 2.3 Query path (end-to-end)

```
ES|QL text
  → parser / analyzer
  → DatasetResolver + DatasetRewriter
       (FROM <dataset> → UnresolvedExternalRelation / ExternalRelation
        with merged dataset + datasource config)
  → EsqlSession.preAnalyzeExternalSources
       → ExternalSourceResolver.resolve
            • StorageProvider (S3) lists objects (GlobExpander + partition pruning)
            • FormatReader.metadata / schema inference or footer stats
            • caches: listing, schema, footer, text column stats
  → logical / physical planning
  → ExternalSourceExec
  → LocalExecutionPlanner.planExternalSource
       → AsyncExternalSourceOperatorFactory
            • FileSplitProvider discovers splits
            • FormatReader.read / readAsync → Pages
  → existing ES|QL operators (Filter, Stats, Sort, Limit, …)
```

### 2.4 Where each concern happens

| Concern | Primary classes / modules |
|---------|---------------------------|
| **S3 object discovery** | `S3StorageProvider` / `S3StorageObject`; `glob/*` (`GlobExpander`, `PartitionPruningWalk`, `FolderRangePredicate`); listing cache in `ExternalSourceCacheService` |
| **Read + decompress** | `StorageObject` byte/range APIs; `CompressionDelegatingFormatReader` + `DecompressingStorageObject`; codecs from gzip/zstd/… plugins |
| **JSON / Parquet parse** | `NdJsonFormatReader` (+ page decoder/splitter); `ParquetFormatReader` (+ column extractors, page indexes); CSV/ORC analogs |
| **Partition / time pruning** | Hive-style path keys; `partition_spec`; `PartitionPruningRule` / listing-time folder ranges — **before** file bytes are read |
| **Filter pushdown** | `FilterPushdownSupport` SPI; `PushFiltersToSource`; Parquet/ORC implement row-group/stripe skipping. **NDJSON: filters do not push into the reader** — every row is parsed, then discarded |
| **Agg pushdown** | `AggregatePushdownSupport`; `PushStatsToExternalSource` using footer / harvested stats for ungrouped COUNT/MIN/MAX when applicable |
| **Column projection** | `FormatReadContext` projected columns; Parquet skips unread column chunks; text formats still read full rows |
| **ES\|QL pipeline integration** | Pages into compute operators; `ExternalSourceExec` is the unified physical leaf for all external sources |

### 2.5 Extension SPI (the real plugin API)

There is **no public “arbitrary format” REST plugin API for customers**, but internally the extension point is explicit:

`DataSourcePlugin` can register:

- `storageProviders` — URI schemes
- `formatSpecs` / `formatReaders` — file formats
- `tableCatalogs` / `sourceFactories` — catalog / custom sources (Iceberg pattern)
- `decompressionCodecs` — `.gz`, `.zst`, …
- validators, named writeables, profile schemas

`FileSourceFactory` (framework-internal, key `"file"`) bridges storage + format registries into `ExternalSourceFactory`. New formats that look like files plug in here with **minimal core changes**.

Pushdown contracts to implement for a serious reader:

- `FilterPushdownSupport`
- `AggregatePushdownSupport`
- `SourceStatistics` / split stats for planning and COUNT/MIN/MAX fold
- optional `SegmentableFormatReader` only for line-oriented formats

### 2.6 Important behavioral facts for this project

1. **Repeated scans are expected today.** Row data is not cached; only metadata/listings/footers/stats are. Dashboards re-read S3 bytes.
2. **GZIP NDJSON is the expensive path.** Whole-file decompress + parse every query; no predicate pushdown into the reader; partition pruning is the main I/O saver.
3. **Parquet is already the “analytics acceleration” format** in federation (column projection, row-group stats, late materialization).
4. **Full-text on datasets is not index-backed.** Product docs: runtime scan, no BM25 / inverted index. A persistent search index is a new capability, not a thin wrapper.
5. **Iceberg is the closest existing “manifest + immutable files” precedent**, but it still points at Parquet/ORC data files — not Lucene-like inverted structures.
6. **Do not mount raw Lucene segment files as an Elasticsearch index.** Federation never opens Lucene directories for external datasets; any Lucene reuse must be **explicitly mediated** by a FormatReader/catalog that understands segment lifecycle, manifests, and Page production.

---

## 3. Gap vs ChaosSearch-like goal

| ChaosSearch-like need | Federation today |
|----------------------|------------------|
| Index once, query many times from object storage | Query raw/Parquet files each time (metadata cache only) |
| Inverted index for log message search | Runtime `MATCH` scan on text |
| Columnar analytics | Strong for Parquet/ORC; weak for GZIP JSON |
| Incremental index intervals / segments | Dataset is a live glob over source objects |
| Manifest publish for consistent reads | Iceberg catalog exists (experimental); file datasets use listing TTL |
| Orchestrated indexing workers | Out of scope of ES query path (Elastic Workflows can orchestrate externally) |

---

## 4. Recommended target design (high level)

### 4.1 Storage layout (beside originals)

```
s3://cloudwatch-archive/raw/...                    # untouched originals
s3://cloudwatch-archive/elastic-index/
  dataset=cloudwatch/
    segments/
      segment-000001/
        meta.json                 # schema, time range, source object IDs, stats
        columns/                  # columnar / doc-values-like structures
        text/                     # inverted index artifacts (Lucene-inspired or Lucene-based)
        docs/                     # compressed stored fields / record blocks
      segment-000002/
        ...
    manifests/
      manifest-000042.json        # immutable snapshot of segment set
    checkpoints/
      latest.json                 # last successful publish + watermark
```

**Consistency rule:** write all segment objects → validate → publish new manifest → advance checkpoint. Queries pin one manifest version for the query lifetime.

### 4.2 Hybrid segment contents

| Structure | Purpose |
|-----------|---------|
| Inverted index (terms + postings) | `MATCH`, `LIKE` / wildcard where feasible, exact term |
| Columnar blocks + min/max / null counts | Filter, GROUP BY, STATS, SORT pruning |
| Compressed record store | Retrieve selected fields for surviving rows |
| Segment meta | `@timestamp` range, partition keys, source object hashes (idempotent indexing) |

**Lucene reuse:** evaluate packaging Lucene codec pieces **inside the indexing job and reader plugin** for text, without registering segments as ES shard indexes. Columnar side may be Arrow/Parquet-inspired or a thin custom format aligned with `Page` / block factories — decide in Phase 2 benchmarks.

### 4.3 Elasticsearch integration point

**Preferred PoC integration:** new module  
`x-pack/plugin/esql-datasource-elastic-segments` (name TBD) implementing `DataSourcePlugin`:

- Register format name e.g. `elastic_segments` (or catalog type if manifest-first proves cleaner).
- Dataset resource points at `.../elastic-index/dataset=cloudwatch/manifests/latest` or a stable “current” pointer object.
- Reader: load manifest → prune segments by time/stats → open needed structures → emit `Page`s.
- Implement `FilterPushdownSupport` + segment-stat `AggregatePushdownSupport` where possible.
- Reuse existing S3 provider; no changes to raw prefix.

**Optional later:** `TableCatalog` (Iceberg-style) if manifest planning / multi-format data files outgrow a single FormatReader.

### 4.4 Indexing pipeline (Phase 4)

Elastic Workflows (scheduled trigger) orchestrates; heavy work runs in ECS/Batch/Glue-style workers:

1. Read `checkpoints/latest.json`
2. List new/failed/late S3 objects under `raw/`
3. Index into new immutable segments (idempotent by source etag/version)
4. Validate segment checksums
5. Publish `manifests/manifest-N.json` + update current pointer
6. Advance checkpoint only after publish

Workers must not be the ES JVM query path.

---

## 5. Approaches considered

### Approach A — New `FormatReader` plugin (recommended for PoC)

- **Pros:** Matches how Parquet/NDJSON ship; reuses listing, splits, operators, datasets UI/API; smallest ES surface.
- **Cons:** Manifest “current” pointer and segment pruning logic live inside the reader/factory; catalog semantics are thinner than Iceberg.

### Approach B — New `TableCatalog` / `ExternalSourceFactory` (Iceberg-like)

- **Pros:** Natural home for manifest planning, predicate-aware file sets, multi-segment plans.
- **Cons:** Heavier SPI; Iceberg itself is still feature-flagged / not in release ship set; more moving parts for a first PoC.

### Approach C — “Just convert to Parquet ZSTD” as the product

- **Pros:** Immediate analytics wins with **zero** new reader; already supported.
- **Cons:** Does **not** solve inverted full-text; still not ChaosSearch-like for `MATCH` / message search. Keep as **benchmark baseline**, not the end state.

**Recommendation:** **A for Phase 2–3 PoC**, with **C as benchmark baseline**, and design the on-disk layout so a later promotion to **B** remains possible if manifest planning needs first-class catalog APIs.

---

## 6. Smallest viable proof of concept (proposed)

Gate after this review. **No Elasticsearch core invasive changes** until approved.

### PoC scope

1. **Standalone indexer** (Java preferred for Lucene affinity; Python acceptable for columnar-only spike) that:
   - Reads sample CloudWatch-like GZIP NDJSON (local fixture first, S3 optional)
   - Writes hybrid segments + manifest to a local dir or S3 prefix
2. **Format reader spike** in a new `esql-datasource-*` module that:
   - Reads manifest + one segment
   - Supports projection + time-range prune + simple term/filter path
   - Emits Pages through existing tests harness / internal cluster test pattern used by Parquet/NDJSON
3. **Benchmarks (minimal):**
   - Storage: raw GZIP vs Parquet ZSTD vs hybrid segments
   - Query: `WHERE message LIKE …` / term filter + `STATS COUNT BY service` — bytes read + latency

### Explicitly out of PoC

- Nightly Workflow YAML (Phase 4)
- Production Lucene↔ES shard mounting
- License/feature-flag productization details beyond noting Enterprise federation gate
- Mutating original `raw/` objects

### Success criteria for PoC

- Correctness on fixture queries vs NDJSON baseline
- Measurable reduction in **S3 bytes read** and/or CPU for repeated text+agg queries vs raw GZIP NDJSON
- Written format spec + extension-point list accurate to the classes above

---

## 7. Minimum Elasticsearch touch list (when approved)

| Change | Location | Invasiveness |
|--------|----------|--------------|
| New datasource plugin module | `x-pack/plugin/esql-datasource-<name>/` | Additive |
| `DataSourcePlugin` registration | `META-INF/services/...DataSourcePlugin` | Additive |
| Format name in docs / settings coverage tests | docs + `*DocCoverageTests` pattern | Additive |
| Possibly dataset setting keys for manifest pointer | validator via plugin | Additive |
| Core `esql` changes | Prefer **none** for PoC; only if SPI gaps appear | Avoid |

Reuse unchanged: S3 provider, Dataset CRUD, `ExternalSourceResolver` file path, `ExternalSourceExec`, pushdown optimizer rules, ES|QL compute pipeline.

---

## 8. Risks and open questions

1. **Hybrid format complexity vs Parquet+sidecar** — Lucene text + columnar in one segment vs Parquet files + separate inverted sidecars coordinated by manifest.
2. **MATCH semantics** — dataset runtime scoring ≠ BM25; indexed path may introduce different scores; product must document divergence or limit to filter-style full text first.
3. **Segment size / parallelism** — align with `FileSplit` / row-group mental model for `AsyncExternalSourceOperator`.
4. **Schema evolution** across segments — reuse `SchemaResolution` (`first_file_wins` / `union_by_name` / `strict`) or enforce indexer-normalized schema.
5. **Late-arriving CloudWatch objects** — checkpoint design must track per-object state, not only high-water timestamps.
6. **Licensing** — new module under Elastic License 2.0 like sibling `esql-datasource-*` plugins; federation remains Enterprise-gated.
7. **Contribution path** — this agent cannot push to `elastic/elasticsearch`; implementation needs an Elastic-internal branch/fork or a separate prototype repo until upstream PR ownership is clear.

---

## 9. Phase plan (unchanged intent, ordered)

| Phase | Deliverable | Depends on review? |
|-------|-------------|--------------------|
| **1** | This architecture map + PoC proposal | ← you are here |
| **2** | Index writer + sample segments + format doc + benches | Yes |
| **3** | Federation reader plugin + ES\|QL demos | Yes |
| **4** | Workflow + incremental checkpoint pipeline | After 2–3 |
| **5** | Full GZIP vs Parquet vs hybrid benchmarks | After 3 |

---

## 10. Review ask

Please confirm or redirect:

1. **Integration style:** Approach **A** (FormatReader) for PoC vs start with **B** (catalog)?
2. **Text indexing:** Allow Lucene libraries inside the indexer/reader plugin, or prefer a custom posting format?
3. **PoC hosting:** Separate prototype repo vs Elastic-internal elasticsearch branch (this environment cannot push to `elastic/elasticsearch`)?

No further implementation will proceed until architecture review approval.
