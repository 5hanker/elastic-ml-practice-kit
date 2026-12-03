"""Checkpoint + manifest helpers for incremental hybrid indexing."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def object_id(path: Path, raw_root: Path | None = None) -> str:
    """Stable relative identity for a source object (POSIX-style)."""
    if raw_root is not None:
        try:
            return path.resolve().relative_to(raw_root.resolve()).as_posix()
        except ValueError:
            pass
    return path.name


def dataset_paths(index_root: Path, dataset: str) -> dict[str, Path]:
    base = index_root / f"dataset={dataset}"
    return {
        "base": base,
        "segments": base / "segments",
        "manifests": base / "manifests",
        "checkpoints": base / "checkpoints",
        "checkpoint": base / "checkpoints" / "latest.json",
        "current": base / "manifests" / "current.json",
    }


def empty_checkpoint() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "last_manifest": None,
        "indexed_objects": {},
        "next_segment_seq": 1,
        "next_manifest_seq": 1,
        "rows_indexed": 0,
        "segments": 0,
        "updated_at": None,
    }


def load_checkpoint(path: Path) -> dict[str, Any]:
    if not path.exists():
        return empty_checkpoint()
    data = json.loads(path.read_text(encoding="utf-8"))
    # Migrate Phase 2/3 checkpoint shape → Phase 4.
    if "indexed_objects" not in data:
        migrated = empty_checkpoint()
        migrated["last_manifest"] = data.get("last_manifest")
        migrated["rows_indexed"] = int(data.get("rows_indexed") or 0)
        migrated["segments"] = int(data.get("segments") or 0)
        migrated["next_segment_seq"] = migrated["segments"] + 1
        if data.get("last_manifest"):
            # manifest-000001.json → next = 2
            name = str(data["last_manifest"])
            digits = "".join(ch for ch in name if ch.isdigit())
            if digits:
                migrated["next_manifest_seq"] = int(digits) + 1
        for src in data.get("source_objects") or []:
            key = Path(src).name
            migrated["indexed_objects"][key] = {
                "path": src,
                "sha256": None,
                "size": None,
                "segment_ids": [],
                "legacy": True,
            }
        return migrated
    return data


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load_current_manifest(paths: dict[str, Path]) -> dict[str, Any] | None:
    current = paths["current"]
    if not current.exists():
        return None
    pointer = json.loads(current.read_text(encoding="utf-8"))
    name = pointer.get("manifest")
    if not name:
        return None
    manifest_path = paths["manifests"] / name
    if not manifest_path.exists():
        return None
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def list_source_objects(raw_prefix: Path) -> list[Path]:
    """Discover CloudWatch-like GZIP NDJSON objects under a local prefix."""
    if raw_prefix.is_file():
        return [raw_prefix]
    if not raw_prefix.exists():
        return []
    out: list[Path] = []
    for path in sorted(raw_prefix.rglob("*")):
        if not path.is_file():
            continue
        name = path.name.lower()
        if name.endswith(".json.gz") or name.endswith(".ndjson.gz") or name.endswith(".gz"):
            out.append(path)
    return out


def describe_object(path: Path, raw_root: Path | None = None) -> dict[str, Any]:
    return {
        "object_id": object_id(path, raw_root),
        "path": str(path.resolve()),
        "sha256": sha256_file(path),
        "size": path.stat().st_size,
        "mtime": path.stat().st_mtime,
    }
