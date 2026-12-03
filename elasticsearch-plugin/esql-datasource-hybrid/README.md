# esql-datasource-hybrid (Phase 3 scaffold)

Portable Elasticsearch plugin module for ES|QL Data Federation.

## Intent

Register format `elastic_hybrid` for `.ehyb` segment objects so datasets can be:

```
PUT _query/dataset/cloudwatch_hybrid
{
  "data_source": "cloudwatch_s3",
  "resource": "elastic-index/dataset=cloudwatch/segments/**/*.ehyb",
  "format": "elastic_hybrid"
}
```

Then:

```esql
FROM cloudwatch_hybrid
| WHERE @timestamp >= NOW() - 1 day
| WHERE MATCH(message, "database timeout", {"operator": "and"})
| STATS errors = COUNT(*) BY service.name
| SORT errors DESC
| LIMIT 100
```

## How to land in elastic/elasticsearch

1. Copy this directory to `x-pack/plugin/esql-datasource-hybrid`
2. Register the project in `settings.gradle` like other `esql-datasource-*` modules
3. Wire release/distribution the same way as `esql-datasource-ndjson`
4. Replace stub `HybridFormatReader` methods with production Page emission using `org.elasticsearch.compute.data`
5. Implement `FilterPushdownSupport` for time/term predicates using segment meta + roaring postings

## Current status

- Reader core lives in `prototype/java/hybrid-reader` (tested standalone)
- Plugin classes below are SPI-shaped stubs ready for upstream integration
- This environment cannot push to `elastic/elasticsearch`; keep changes here until an Elastic-internal branch is available
