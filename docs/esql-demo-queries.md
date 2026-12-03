# ES|QL demonstration queries

Target dataset once the hybrid FormatReader is registered:

```esql
FROM cloudwatch_hybrid
| WHERE @timestamp >= "2026-12-03T00:00:00Z" AND @timestamp < "2026-12-04T00:00:00Z"
| WHERE MATCH(message, "database timeout", {"operator": "and"})
| STATS errors = COUNT(*) BY service.name
| SORT errors DESC
| LIMIT 100
```

Phrase / LIKE parity:

```esql
FROM cloudwatch_hybrid
| WHERE @timestamp >= "2026-12-03T00:00:00Z" AND @timestamp < "2026-12-04T00:00:00Z"
| WHERE message LIKE "*database timeout*"
| STATS errors = COUNT(*) BY service.name
| SORT errors DESC
```

## Run the Phase 3 Java demo now (no ES plugin required)

```bash
# rebuild fixtures + .ehyb packages
python3 prototype/bench/run_bench.py

cd prototype/java/hybrid-reader
mvn -q test
mvn -q exec:java -Dexec.args="../../out/elastic-index/dataset=cloudwatch"
```

Expected: `hits=107` aligned with ingested ES and Python hybrid benches.

## Dataset registration (after plugin lands in ES)

```json
PUT _query/dataset/cloudwatch_hybrid
{
  "data_source": "cloudwatch_archive",
  "resource": "elastic-index/dataset=cloudwatch/segments/**/*.ehyb",
  "format": "elastic_hybrid"
}
```
