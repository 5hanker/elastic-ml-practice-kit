# Elastic Hybrid S3 Segment Format (PoC)

**Goals:** ChaosSearch-like index-once semantics; query speed via pruning + inverted text + columnar aggs; storage ≈ raw GZIP (prefer ≤).

## Layout

```
elastic-index/dataset=<name>/
  segments/segment-<id>/           # exploded form (indexer workspace)
    meta.json
    dims.jsonl.zst                 # dimensions (@timestamp, service.name, ...)
    message.idx                    # roaring postings
    messages.bin.zst               # optional message store
  segments/segment-<id>.ehyb       # Federation FormatReader object (ZIP)
  manifests/
    manifest-<n>.json
    current.json
  checkpoints/
    latest.json
```

### `.ehyb` package (Phase 3)

A ZIP (stored/no recompress) containing the segment members plus `format.json`:

```json
{"format":"elastic_hybrid","version":1,"segment_id":"segment-000001"}
```

Dataset resource for Data Federation:

```
s3://bucket/elastic-index/dataset=cloudwatch/segments/**/*.ehyb
```

Format name: `elastic_hybrid`. Partition pruning can still use Hive paths or segment `meta.json` time bounds after footer/meta read.

## `meta.json`

```json
{
  "segment_id": "segment-000001",
  "row_count": 100000,
  "time_min": "2026-12-01T00:00:00.000Z",
  "time_max": "2026-12-01T01:00:00.000Z",
  "fields": ["@timestamp", "service.name", "log_group", "level", "message"],
  "text_fields": ["message"],
  "source_objects": ["raw/.../logs-001.json.gz"],
  "bytes": { "columns": 0, "index": 0, "docs": 0 }
}
```

## `message.idx`

Binary envelope:

1. `magic` = `EIDX001\n` (8 bytes)
2. `u32` term_count
3. For each term (sorted UTF-8):
   - `u16` term_len + term bytes
   - `u32` roaring_len + roaring bitmap bytes (doc IDs in-segment)

Doc IDs are `0..row_count-1` within the segment.

## Query use

1. Load `current.json` → manifest (pin for query).
2. Prune segments by `time_min`/`time_max` (and later partition keys).
3. Text: open `message.idx`, intersect postings.
4. Filters/aggs: read only needed Arrow columns.
5. Hits: materialize fields from columnar blocks for surviving doc IDs.

## Non-goals (PoC)

- Lucene codec files mounted as ES shards
- N-gram indexes (storage-heavy)
- Full `_source` duplication / separate docs blob that copies columnar fields
