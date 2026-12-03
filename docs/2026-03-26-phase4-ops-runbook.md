# Phase 4 ops runbook — incremental hybrid S3 index

**Goal:** Index new CloudWatch GZIP objects into immutable `.ehyb` segments without touching `raw/`, then publish a new manifest and advance the checkpoint.

## Consistency model

1. Write new segment dirs + `.ehyb` packages  
2. Validate packages exist / non-empty  
3. Write immutable `manifests/manifest-N.json`  
4. Flip `manifests/current.json` → `manifest-N`  
5. Advance `checkpoints/latest.json` (content hashes of source objects)

Queries pin `current.json` (or an explicit manifest) for the query lifetime. Never mutate published segments.

## Local commands

```bash
# Incremental CLI (local FS stands in for S3 prefixes)
python3 prototype/index/incremental.py \
  --raw-prefix /data/cloudwatch-archive/raw \
  --index-root /data/cloudwatch-archive/elastic-index \
  --dataset cloudwatch \
  --json

# Plan only
python3 prototype/index/incremental.py ... --dry-run --json

# Control plane for Elastic Workflows
python3 prototype/index/service.py \
  --raw-prefix /data/cloudwatch-archive/raw \
  --index-root /data/cloudwatch-archive/elastic-index \
  --port 8787
```

## Workflow wiring

Import `workflows/nightly-hybrid-index.yaml` into Kibana Workflows. Set `vars.indexer_base_url` to the indexer service.

HTTP surface:

| Method | Path | Role |
|--------|------|------|
| GET | `/health` | Liveness |
| GET | `/checkpoint?dataset=` | Read watermark |
| POST | `/runs` | Start incremental run (`auto_publish: false` for two-phase) |
| GET | `/runs/{id}` | Poll until `awaiting_publish` / `succeeded` / `noop` / `failed` |
| POST | `/runs/{id}/publish` | Validate `.ehyb`, publish manifest, advance checkpoint |

## Idempotency

Each source object is keyed by relative path under `raw/` and fingerprinted with **SHA-256 + size**. Re-running with unchanged objects is a **noop**. Replacing an object (new hash) creates **new** segments; old segments remain until an explicit GC policy (out of PoC scope).

## Failure modes

| Symptom | Likely cause | Action |
|---------|--------------|--------|
| Run stuck `running` | Worker crash | Inspect indexer logs; re-POST `/runs` (safe if unpublished) |
| `validation_failed` | Missing `.ehyb` | Re-index that object; do not flip `current.json` |
| Duplicate rows after replace | Object rewritten, old segments kept | Expected until GC; filter by latest manifest segment set only |
| Workflow HTTP 401/connection | Auth / network to indexer | Fix connector / `indexer_base_url` |

## Verification

```bash
python3 prototype/index/dry_run_incremental.py
# Expect ok=true, wave2 adds only day2, checkpoint rows_indexed=30000
```

## Storage note (corrected)

Federation storage for hybrid is **`.ehyb` packages + manifests/checkpoints only**. Exploded `segments/segment-*/` is indexer workspace and must not be double-counted. Latest PoC: hybrid+messages ≈ **0.95×** GZIP.
