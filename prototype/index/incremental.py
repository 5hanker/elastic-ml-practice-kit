#!/usr/bin/env python3
"""Incremental hybrid indexer: discover new raw objects → segments → manifest → checkpoint."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from checkpoint import (  # noqa: E402
    atomic_write_json,
    dataset_paths,
    describe_object,
    list_source_objects,
    load_checkpoint,
    load_current_manifest,
    utc_now,
)
from ehyb import pack_segment_dir  # noqa: E402
from writer import chunked, read_gzip_ndjson, write_segment  # noqa: E402


def _needs_index(checkpoint: dict[str, Any], desc: dict[str, Any]) -> bool:
    prior = checkpoint.get("indexed_objects", {}).get(desc["object_id"])
    if prior is None:
        return True
    # Legacy Phase 2/3 entries have no hash — treat as already indexed unless forced.
    if prior.get("legacy") and prior.get("sha256") is None:
        return False
    return prior.get("sha256") != desc["sha256"] or prior.get("size") != desc["size"]


def plan_incremental(
    raw_prefix: Path,
    index_root: Path,
    dataset: str,
    *,
    force_reindex: bool = False,
) -> dict[str, Any]:
    paths = dataset_paths(index_root, dataset)
    checkpoint = load_checkpoint(paths["checkpoint"])
    raw_root = raw_prefix if raw_prefix.is_dir() else raw_prefix.parent
    sources = list_source_objects(raw_prefix)
    pending: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for src in sources:
        desc = describe_object(src, raw_root=raw_root)
        if force_reindex or _needs_index(checkpoint, desc):
            pending.append(desc)
        else:
            skipped.append(desc)
    return {
        "dataset": dataset,
        "raw_prefix": str(raw_prefix),
        "index_root": str(index_root),
        "checkpoint": checkpoint,
        "pending": pending,
        "skipped": skipped,
        "paths": {k: str(v) for k, v in paths.items()},
    }


def _next_segment_id(seq: int) -> str:
    return f"segment-{seq:06d}"


def _manifest_name(seq: int) -> str:
    return f"manifest-{seq:06d}.json"


def run_incremental(
    raw_prefix: Path,
    index_root: Path,
    dataset: str,
    *,
    rows_per_segment: int = 25_000,
    dry_run: bool = False,
    force_reindex: bool = False,
    publish: bool = True,
) -> dict[str, Any]:
    """
    Index pending objects into new immutable segments, then optionally publish
    a new manifest and advance the checkpoint.

    Consistency: segments are written first; checkpoint advances only after
    current.json points at the new manifest.
    """
    plan = plan_incremental(raw_prefix, index_root, dataset, force_reindex=force_reindex)
    paths = dataset_paths(index_root, dataset)
    checkpoint = plan["checkpoint"]
    pending = plan["pending"]

    result: dict[str, Any] = {
        "dataset": dataset,
        "mode": "incremental",
        "dry_run": dry_run,
        "pending_objects": [p["object_id"] for p in pending],
        "skipped_objects": [p["object_id"] for p in plan["skipped"]],
        "new_segments": [],
        "rows_added": 0,
        "published_manifest": None,
        "status": "planned" if dry_run else "running",
    }

    if dry_run:
        result["status"] = "dry_run"
        return result

    for d in (paths["segments"], paths["manifests"], paths["checkpoints"]):
        d.mkdir(parents=True, exist_ok=True)

    if not pending:
        result["status"] = "noop"
        result["published_manifest"] = checkpoint.get("last_manifest")
        return result

    existing_manifest = load_current_manifest(paths)
    existing_segments = list(existing_manifest.get("segments", [])) if existing_manifest else []

    seg_seq = int(checkpoint.get("next_segment_seq") or (len(existing_segments) + 1))
    new_metas: list[dict[str, Any]] = []
    object_updates: dict[str, Any] = {}

    for desc in pending:
        src = Path(desc["path"])
        rows = read_gzip_ndjson(src)
        object_segment_ids: list[str] = []
        for chunk in chunked(rows, rows_per_segment):
            seg_id = _next_segment_id(seg_seq)
            seg_seq += 1
            meta = write_segment(
                paths["segments"] / seg_id,
                seg_id,
                chunk,
                source_objects=[desc["object_id"]],
            )
            ehyb_path = paths["segments"] / f"{seg_id}.ehyb"
            pack_segment_dir(paths["segments"] / seg_id, ehyb_path)
            meta["ehyb_path"] = f"segments/{ehyb_path.name}"
            meta["ehyb_bytes"] = ehyb_path.stat().st_size
            new_metas.append(meta)
            object_segment_ids.append(seg_id)
            result["new_segments"].append(
                {
                    "segment_id": seg_id,
                    "rows": meta["row_count"],
                    "ehyb_path": meta["ehyb_path"],
                    "ehyb_bytes": meta["ehyb_bytes"],
                    "source_object": desc["object_id"],
                }
            )
        result["rows_added"] += len(rows)
        object_updates[desc["object_id"]] = {
            "path": desc["path"],
            "sha256": desc["sha256"],
            "size": desc["size"],
            "segment_ids": object_segment_ids,
            "indexed_at": utc_now(),
        }

    if not publish:
        result["status"] = "indexed_unpublished"
        result["pending_publish"] = {
            "new_metas": new_metas,
            "object_updates": object_updates,
            "next_segment_seq": seg_seq,
        }
        return result

    published = publish_run(
        index_root=index_root,
        dataset=dataset,
        new_metas=new_metas,
        object_updates=object_updates,
        next_segment_seq=seg_seq,
        existing_segments=existing_segments,
        prior_checkpoint=checkpoint,
    )
    result.update(published)
    result["status"] = "succeeded"
    return result


def publish_run(
    *,
    index_root: Path,
    dataset: str,
    new_metas: list[dict[str, Any]],
    object_updates: dict[str, Any],
    next_segment_seq: int,
    existing_segments: list[dict[str, Any]],
    prior_checkpoint: dict[str, Any] | None = None,
) -> dict[str, Any]:
    paths = dataset_paths(index_root, dataset)
    checkpoint = prior_checkpoint or load_checkpoint(paths["checkpoint"])
    manifest_seq = int(checkpoint.get("next_manifest_seq") or 1)
    manifest_name = _manifest_name(manifest_seq)

    new_entries = [
        {
            "segment_id": m["segment_id"],
            "path": f"segments/{m['segment_id']}",
            "ehyb_path": m.get("ehyb_path", f"segments/{m['segment_id']}.ehyb"),
            "ehyb_bytes": m.get("ehyb_bytes"),
            "row_count": m["row_count"],
            "time_min": m["time_min"],
            "time_max": m["time_max"],
            "bytes_total": m["bytes"]["total"],
        }
        for m in new_metas
    ]
    manifest = {
        "dataset": dataset,
        "created_at": utc_now(),
        "segments": existing_segments + new_entries,
    }
    atomic_write_json(paths["manifests"] / manifest_name, manifest)
    # Point current only after the immutable manifest object exists.
    atomic_write_json(paths["current"], {"manifest": manifest_name})

    indexed = dict(checkpoint.get("indexed_objects") or {})
    indexed.update(object_updates)
    rows_added = sum(m["row_count"] for m in new_metas)
    new_checkpoint = {
        "schema_version": 1,
        "last_manifest": manifest_name,
        "indexed_objects": indexed,
        "next_segment_seq": next_segment_seq,
        "next_manifest_seq": manifest_seq + 1,
        "rows_indexed": int(checkpoint.get("rows_indexed") or 0) + rows_added,
        "segments": len(manifest["segments"]),
        "updated_at": utc_now(),
    }
    atomic_write_json(paths["checkpoint"], new_checkpoint)
    return {
        "published_manifest": manifest_name,
        "checkpoint": new_checkpoint,
        "total_segments": len(manifest["segments"]),
    }


def reset_dataset(index_root: Path, dataset: str) -> None:
    base = dataset_paths(index_root, dataset)["base"]
    if base.exists():
        shutil.rmtree(base)


def main() -> None:
    parser = argparse.ArgumentParser(description="Incremental hybrid S3 index run")
    parser.add_argument("--raw-prefix", type=Path, required=True, help="Local raw/ dir or single .json.gz")
    parser.add_argument("--index-root", type=Path, required=True, help="elastic-index root")
    parser.add_argument("--dataset", default="cloudwatch")
    parser.add_argument("--rows-per-segment", type=int, default=25_000)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force-reindex", action="store_true")
    parser.add_argument("--no-publish", action="store_true", help="Write segments but do not advance checkpoint")
    parser.add_argument("--json", action="store_true", help="Print machine-readable result")
    args = parser.parse_args()

    result = run_incremental(
        args.raw_prefix,
        args.index_root,
        args.dataset,
        rows_per_segment=args.rows_per_segment,
        dry_run=args.dry_run,
        force_reindex=args.force_reindex,
        publish=not args.no_publish,
    )
    if args.json:
        # Drop non-serializable leftovers
        print(json.dumps({k: v for k, v in result.items() if k != "pending_publish"}, indent=2))
    else:
        print(
            f"status={result['status']} pending={len(result['pending_objects'])} "
            f"skipped={len(result['skipped_objects'])} rows_added={result['rows_added']} "
            f"new_segments={len(result['new_segments'])} manifest={result.get('published_manifest')}"
        )


if __name__ == "__main__":
    main()
