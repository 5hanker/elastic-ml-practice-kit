#!/usr/bin/env python3
"""End-to-end dry run of Phase 4 incremental checkpoint pipeline (local FS)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(cmd: list[str]) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.check_call(cmd)


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="hybrid-incr-"))
    raw = work / "raw"
    index_root = work / "elastic-index"
    raw.mkdir(parents=True)

    day1 = raw / "day1.json.gz"
    day2 = raw / "day2.json.gz"

    try:
        run(
            [
                sys.executable,
                str(ROOT / "fixtures" / "generate_cloudwatch_logs.py"),
                "--out",
                str(day1),
                "--rows",
                "20000",
                "--seed",
                "1",
            ]
        )
        run(
            [
                sys.executable,
                str(ROOT / "fixtures" / "generate_cloudwatch_logs.py"),
                "--out",
                str(day2),
                "--rows",
                "10000",
                "--seed",
                "2",
            ]
        )

        # Wave 1: only day1 present
        raw_wave1 = work / "raw_wave1"
        raw_wave1.mkdir()
        shutil.copy(day1, raw_wave1 / "day1.json.gz")

        out1 = subprocess.check_output(
            [
                sys.executable,
                str(ROOT / "index" / "incremental.py"),
                "--raw-prefix",
                str(raw_wave1),
                "--index-root",
                str(index_root),
                "--dataset",
                "cloudwatch",
                "--rows-per-segment",
                "10000",
                "--json",
            ],
            text=True,
        )
        r1 = json.loads(out1)
        assert r1["status"] == "succeeded", r1
        assert r1["rows_added"] == 20000, r1
        assert len(r1["new_segments"]) == 2, r1

        # Idempotent re-run: noop
        out_noop = subprocess.check_output(
            [
                sys.executable,
                str(ROOT / "index" / "incremental.py"),
                "--raw-prefix",
                str(raw_wave1),
                "--index-root",
                str(index_root),
                "--dataset",
                "cloudwatch",
                "--json",
            ],
            text=True,
        )
        r_noop = json.loads(out_noop)
        assert r_noop["status"] == "noop", r_noop
        assert r_noop["rows_added"] == 0, r_noop

        # Wave 2: add day2
        shutil.copy(day2, raw_wave1 / "day2.json.gz")
        out2 = subprocess.check_output(
            [
                sys.executable,
                str(ROOT / "index" / "incremental.py"),
                "--raw-prefix",
                str(raw_wave1),
                "--index-root",
                str(index_root),
                "--dataset",
                "cloudwatch",
                "--rows-per-segment",
                "10000",
                "--json",
            ],
            text=True,
        )
        r2 = json.loads(out2)
        assert r2["status"] == "succeeded", r2
        assert r2["rows_added"] == 10000, r2
        assert r2["pending_objects"] == ["day2.json.gz"], r2
        assert "day1.json.gz" in r2["skipped_objects"], r2

        cp = json.loads((index_root / "dataset=cloudwatch/checkpoints/latest.json").read_text())
        assert cp["rows_indexed"] == 30000, cp
        assert cp["segments"] == 3, cp
        assert set(cp["indexed_objects"]) == {"day1.json.gz", "day2.json.gz"}, cp
        assert cp["last_manifest"] == "manifest-000002.json", cp

        current = json.loads((index_root / "dataset=cloudwatch/manifests/current.json").read_text())
        assert current["manifest"] == "manifest-000002.json", current
        manifest = json.loads(
            (index_root / "dataset=cloudwatch/manifests" / current["manifest"]).read_text()
        )
        assert len(manifest["segments"]) == 3, manifest

        # Dry-run reports pending empty
        out_dry = subprocess.check_output(
            [
                sys.executable,
                str(ROOT / "index" / "incremental.py"),
                "--raw-prefix",
                str(raw_wave1),
                "--index-root",
                str(index_root),
                "--dry-run",
                "--json",
            ],
            text=True,
        )
        r_dry = json.loads(out_dry)
        assert r_dry["status"] == "dry_run", r_dry
        assert r_dry["pending_objects"] == [], r_dry

        summary = {
            "ok": True,
            "work_dir": str(work),
            "wave1": r1,
            "noop": r_noop,
            "wave2": r2,
            "checkpoint": cp,
            "manifest_segments": len(manifest["segments"]),
        }
        print(json.dumps(summary, indent=2))
        shutil.rmtree(work, ignore_errors=True)
        return 0
    except Exception:
        print(f"FAILED — leaving work dir at {work}", file=sys.stderr)
        raise


if __name__ == "__main__":
    raise SystemExit(main())
