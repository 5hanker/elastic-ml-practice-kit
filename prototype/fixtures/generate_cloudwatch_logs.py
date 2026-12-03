#!/usr/bin/env python3
"""Generate synthetic CloudWatch-like GZIP NDJSON logs for the PoC."""

from __future__ import annotations

import argparse
import gzip
import json
import random
import string
from datetime import datetime, timedelta, timezone
from pathlib import Path

SERVICES = [
    "checkout",
    "payments",
    "inventory",
    "auth",
    "search",
    "notifications",
    "billing",
    "catalog",
]
LEVELS = ["INFO", "INFO", "INFO", "WARN", "WARN", "ERROR"]
TEMPLATES = [
    "connection pool exhausted service={service} wait_ms={latency}",
    "request completed status={status} latency_ms={latency}",
    "retrying upstream call attempt={attempt} reason={reason}",
    "cache miss key={key} region={region}",
    "authentication failed user={user} reason=invalid_token",
    "processed batch size={size} lag_ms={lag}",
    "circuit breaker open for dependency={dep}",
    "slow query detected table={table} duration_ms={latency}",
]
REASONS = ["timeout", "throttle", "connection_reset", "dns_failure"]
REGIONS = ["us-east-1", "us-west-2", "eu-west-1"]


def _token(n: int = 8) -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=n))


def make_record(i: int, start: datetime, rows: int) -> dict:
    service = random.choice(SERVICES)
    level = random.choice(LEVELS)
    # Spread events across ~14 days so segment time pruning is meaningful.
    span_ms = 14 * 24 * 60 * 60 * 1000
    ts = start + timedelta(milliseconds=int(i * (span_ms / max(rows, 1))) + random.randint(0, 50))
    template = random.choice(TEMPLATES)
    message = template.format(
        service=service,
        status=random.choice([200, 200, 201, 400, 500, 503]),
        latency=random.randint(5, 4000),
        attempt=random.randint(1, 5),
        reason=random.choice(REASONS),
        key=_token(12),
        region=random.choice(REGIONS),
        user=f"user-{random.randint(1, 5000)}",
        size=random.randint(1, 500),
        lag=random.randint(0, 20000),
        dep=random.choice(SERVICES),
        table=random.choice(["orders", "payments", "sessions", "inventory"]),
    )
    # Rare searchable incident phrase (~0.5%) — ChaosSearch-like selective text.
    if random.random() < 0.005:
        message = f"database timeout while calling {service}: {message}"
    return {
        "@timestamp": ts.isoformat().replace("+00:00", "Z"),
        "service.name": service,
        "log_group": f"/aws/lambda/{service}",
        "level": level,
        "message": message,
        "aws.region": random.choice(REGIONS),
        "event_id": f"evt-{i:08d}",
        "extra": {
            "request_id": _token(16),
            "host": f"ip-10-{random.randint(0,255)}-{random.randint(0,255)}-{random.randint(0,255)}",
        },
    }


def write_gzip_ndjson(path: Path, rows: int, seed: int) -> None:
    random.seed(seed)
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=6) as fh:
        for i in range(rows):
            fh.write(json.dumps(make_record(i, start, rows), separators=(",", ":")))
            fh.write("\n")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--rows", type=int, default=200_000)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    write_gzip_ndjson(args.out, args.rows, args.seed)
    print(f"wrote {args.rows} rows -> {args.out} ({args.out.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
