"""Pack a hybrid segment directory into a single .ehyb ZIP object."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

SEGMENT_MEMBERS = (
    "meta.json",
    "dims.jsonl.zst",
    "message.idx",
    "messages.bin.zst",
)


def pack_segment_dir(segment_dir: Path, out_path: Path) -> int:
    """Write an .ehyb ZIP. Returns archive size in bytes."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_STORED) as zf:
        for name in SEGMENT_MEMBERS:
            src = segment_dir / name
            if src.exists():
                zf.write(src, arcname=name)
        # Convenience copy of meta at root for format sniffers.
        meta = json.loads((segment_dir / "meta.json").read_text(encoding="utf-8"))
        zf.writestr("format.json", json.dumps({"format": "elastic_hybrid", "version": 1, "segment_id": meta["segment_id"]}) + "\n")
    return out_path.stat().st_size


def pack_all_segments(dataset_root: Path) -> list[Path]:
    """Pack every segments/segment-* directory into segments/*.ehyb."""
    segments_dir = dataset_root / "segments"
    out: list[Path] = []
    for seg_dir in sorted(segments_dir.glob("segment-*")):
        if not seg_dir.is_dir():
            continue
        out_path = segments_dir / f"{seg_dir.name}.ehyb"
        pack_segment_dir(seg_dir, out_path)
        out.append(out_path)
    return out
