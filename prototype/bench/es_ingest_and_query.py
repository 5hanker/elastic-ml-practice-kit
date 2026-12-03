#!/usr/bin/env python3
"""Ingest the PoC GZIP sample into Elasticsearch and benchmark ES|QL."""

from __future__ import annotations

import argparse
import gzip
import json
import time
import urllib.error
import urllib.request
from pathlib import Path


def req(method: str, url: str, body: dict | list | str | bytes | None = None, timeout: float = 120.0):
    data = None
    headers = {"Content-Type": "application/json"}
    if body is not None:
        if isinstance(body, (dict, list)):
            data = json.dumps(body).encode("utf-8")
        elif isinstance(body, str):
            data = body.encode("utf-8")
        else:
            data = body
            headers = {"Content-Type": "application/x-ndjson"}
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {url} -> {e.code}: {raw}") from e


def wait_for_es(base: str, attempts: int = 60) -> dict:
    last = None
    for _ in range(attempts):
        try:
            _, info = req("GET", f"{base}/")
            return info
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2)
    raise RuntimeError(f"Elasticsearch not ready: {last}")


def recreate_index(base: str, index: str) -> None:
    try:
        req("DELETE", f"{base}/{index}")
    except RuntimeError:
        pass
    mapping = {
        "settings": {
            "number_of_shards": 1,
            "number_of_replicas": 0,
            "refresh_interval": -1,
        },
        "mappings": {
            "properties": {
                "@timestamp": {"type": "date"},
                "service.name": {"type": "keyword"},
                "log_group": {"type": "keyword"},
                "level": {"type": "keyword"},
                "message": {"type": "text", "fields": {"keyword": {"type": "keyword", "ignore_above": 1024}}},
                "aws.region": {"type": "keyword"},
                "event_id": {"type": "keyword"},
            }
        },
    }
    req("PUT", f"{base}/{index}", mapping)


def bulk_ingest(base: str, index: str, gz_path: Path, batch_size: int = 2000) -> dict:
    t0 = time.perf_counter()
    docs = 0
    batch: list[str] = []

    def flush() -> None:
        nonlocal batch
        if not batch:
            return
        payload = ("\n".join(batch) + "\n").encode("utf-8")
        status, result = req("POST", f"{base}/_bulk", payload)
        if result.get("errors"):
            first = next((i for i in result.get("items", []) if list(i.values())[0].get("error")), None)
            raise RuntimeError(f"bulk errors: {first}")
        batch = []

    with gzip.open(gz_path, "rt", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            batch.append(json.dumps({"index": {"_index": index}}))
            batch.append(line)
            docs += 1
            if len(batch) >= batch_size * 2:
                flush()
    flush()
    req("POST", f"{base}/{index}/_refresh")
    # Force merge to stabilize store size for fair storage comparison.
    req("POST", f"{base}/{index}/_forcemerge?max_num_segments=1")
    req("POST", f"{base}/{index}/_refresh")
    ingest_s = time.perf_counter() - t0
    _, stats = req("GET", f"{base}/{index}/_stats")
    primaries = stats["indices"][index]["primaries"]
    return {
        "docs": docs,
        "ingest_seconds": ingest_s,
        "store_bytes": primaries["store"]["size_in_bytes"],
        "segments_count": primaries["segments"]["count"],
    }


def run_esql(base: str, query: str, warm: bool = True) -> dict:
    body = {"query": query}
    if warm:
        req("POST", f"{base}/_query", body)
    t0 = time.perf_counter()
    _, result = req("POST", f"{base}/_query", body)
    elapsed = time.perf_counter() - t0
    columns = [c["name"] for c in result.get("columns", [])]
    values = result.get("values", [])
    groups = {}
    hits = 0
    if columns and values:
        svc_i = columns.index("service.name") if "service.name" in columns else None
        cnt_i = None
        for name in ("errors", "count", "COUNT(*)"):
            if name in columns:
                cnt_i = columns.index(name)
                break
        if cnt_i is None:
            cnt_i = 0 if svc_i != 0 else 1
        if svc_i is None:
            svc_i = 1 if cnt_i == 0 else 0
        for row in values:
            groups[str(row[svc_i])] = row[cnt_i]
            hits += int(row[cnt_i])
    return {
        "engine": "elasticsearch_esql_ingested",
        "hits": hits,
        "groups": groups,
        "seconds": elapsed,
        "took_ms": result.get("took"),
        "raw_columns": columns,
        "raw_row_count": len(values),
    }


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--es", default="http://127.0.0.1:9200")
    p.add_argument("--index", default="cloudwatch-bench")
    p.add_argument("--input", type=Path, required=True)
    p.add_argument("--start", default="2026-12-03T00:00:00Z")
    p.add_argument("--end", default="2026-12-04T00:00:00Z")
    p.add_argument("--phrase", default="database timeout")
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()

    info = wait_for_es(args.es)
    recreate_index(args.es, args.index)
    ingest = bulk_ingest(args.es, args.index, args.input)

    # Apples-to-apples with the hybrid PoC:
    # - MATCH AND ≈ hybrid token intersection
    # - MATCH_PHRASE / LIKE ≈ phrase / substring path (107 hits on this fixture)
    queries_spec = [
        (
            "elasticsearch_esql_match_and",
            f"""
FROM {args.index}
| WHERE @timestamp >= "{args.start}" AND @timestamp < "{args.end}"
| WHERE MATCH(message, "{args.phrase}", {{"operator": "and"}})
| STATS errors = COUNT(*) BY service.name
| SORT errors DESC
""".strip(),
        ),
        (
            "elasticsearch_esql_match_phrase",
            f"""
FROM {args.index}
| WHERE @timestamp >= "{args.start}" AND @timestamp < "{args.end}"
| WHERE MATCH_PHRASE(message, "{args.phrase}")
| STATS errors = COUNT(*) BY service.name
| SORT errors DESC
""".strip(),
        ),
        (
            "elasticsearch_esql_like",
            f"""
FROM {args.index}
| WHERE @timestamp >= "{args.start}" AND @timestamp < "{args.end}"
| WHERE message LIKE "*{args.phrase}*"
| STATS errors = COUNT(*) BY service.name
| SORT errors DESC
""".strip(),
        ),
    ]

    queries = []
    for engine, esql in queries_spec:
        try:
            q = run_esql(args.es, esql, warm=True)
            q["engine"] = engine
            q["esql"] = esql
            queries.append(q)
        except Exception as e:  # noqa: BLE001
            queries.append({"engine": engine, "error": str(e), "esql": esql})

    summary = {
        "elasticsearch": {
            "version": info.get("version", {}).get("number"),
            "cluster_name": info.get("cluster_name"),
            "index": args.index,
        },
        "ingest": ingest,
        "queries": queries,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
