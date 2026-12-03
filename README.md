# ES|QL Data Federation — Persistent S3 Hybrid Index

ChaosSearch-like **index once / query many** prototype for CloudWatch GZIP JSON on S3, queried through ES|QL Data Federation (Approach A `FormatReader`).

| Phase | Status |
|-------|--------|
| 1 Architecture | Done — `docs/` |
| 2 Hybrid indexer + benches | Done — `prototype/` |
| 3 FormatReader / `.ehyb` | Done — `prototype/java/`, `elasticsearch-plugin/` |
| 4 Incremental workflow | Done — `prototype/index/incremental.py`, `workflows/` |
| 5 Broader / upstream JVM Pages | Next |

**Storage (corrected):** hybrid `.ehyb` federation objects ≈ **0.95×** raw GZIP.

## Quick start

```bash
pip install -r prototype/requirements.txt
python3 prototype/bench/run_bench.py
python3 prototype/index/dry_run_incremental.py
```

Ops: `docs/2026-03-26-phase4-ops-runbook.md`
