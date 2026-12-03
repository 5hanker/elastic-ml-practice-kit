package org.elasticsearch.xpack.esql.datasource.hybrid;

import java.nio.file.Path;
import java.time.Instant;
import java.util.Map;

/**
 * Demonstrates the ES|QL-shaped query against hybrid .ehyb segments:
 *
 * <pre>
 * FROM cloudwatch_logs
 * | WHERE @timestamp &gt;= "2026-12-03T00:00:00Z" AND @timestamp &lt; "2026-12-04T00:00:00Z"
 * | WHERE MATCH(message, "database timeout", {"operator": "and"})
 * | STATS errors = COUNT(*) BY service.name
 * | SORT errors DESC
 * </pre>
 */
public final class HybridEsqlDemo {
    private HybridEsqlDemo() {}

    public static void main(String[] args) throws Exception {
        if (args.length < 1) {
            System.err.println("usage: HybridEsqlDemo <datasetRoot> [phrase] [start] [endExclusive]");
            System.exit(2);
        }
        Path datasetRoot = Path.of(args[0]);
        String phrase = args.length > 1 ? args[1] : "database timeout";
        Instant start = Instant.parse(args.length > 2 ? args[2] : "2026-12-03T00:00:00Z");
        Instant end = Instant.parse(args.length > 3 ? args[3] : "2026-12-04T00:00:00Z");

        System.out.println("ES|QL equivalent:");
        System.out.println("FROM cloudwatch_logs");
        System.out.println("| WHERE @timestamp >= \"" + start + "\" AND @timestamp < \"" + end + "\"");
        System.out.println("| WHERE MATCH(message, \"" + phrase + "\", {\"operator\": \"and\"})");
        System.out.println("| STATS errors = COUNT(*) BY service.name");
        System.out.println("| SORT errors DESC");
        System.out.println();

        long t0 = System.nanoTime();
        Map<String, Long> result = HybridSegmentReader.queryDataset(datasetRoot, phrase, start, end);
        long ms = (System.nanoTime() - t0) / 1_000_000L;
        long hits = result.values().stream().mapToLong(Long::longValue).sum();
        System.out.println("hits=" + hits + " latency_ms=" + ms);
        result.forEach((k, v) -> System.out.println(v + "\t" + k));
    }
}
