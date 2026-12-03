# Phase 4: Incremental checkpoint + Elastic Workflows

> **For agentic workers:** Implement task-by-task; keep ES core untouched.

**Goal:** Orchestrate incremental hybrid indexing so new `raw/` objects become queryable `.ehyb` segments without full rebuilds.

## Tasks

1. Content-addressed checkpoint + incremental CLI (`prototype/index/checkpoint.py`, `incremental.py`)
2. HTTP control plane matching workflow steps (`prototype/index/service.py`)
3. Nightly workflow YAML (`workflows/nightly-hybrid-index.yaml`)
4. Dry-run harness (`prototype/index/dry_run_incremental.py`)
5. Ops runbook (`docs/2026-03-26-phase4-ops-runbook.md`)
