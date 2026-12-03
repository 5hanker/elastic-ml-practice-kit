package org.elasticsearch.xpack.esql.datasource.hybrid;

import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.Test;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

class HybridSegmentReaderTest {

    private static Path datasetRoot() {
        // prototype/java/hybrid-reader -> prototype/out/elastic-index/dataset=cloudwatch
        return Path.of("").toAbsolutePath().getParent().getParent().resolve("out/elastic-index/dataset=cloudwatch");
    }

    @Test
    void matchAndStatsAlignWithKnownFixture() throws Exception {
        Path root = datasetRoot();
        Assumptions.assumeTrue(Files.isDirectory(root.resolve("segments")), "run python bench first to build fixtures");
        Assumptions.assumeTrue(
            Files.list(root.resolve("segments")).anyMatch(p -> p.getFileName().toString().endsWith(".ehyb")),
            "missing .ehyb packages"
        );

        Map<String, Long> result = HybridSegmentReader.queryDataset(
            root,
            "database timeout",
            Instant.parse("2026-12-03T00:00:00Z"),
            Instant.parse("2026-12-04T00:00:00Z")
        );
        long hits = result.values().stream().mapToLong(Long::longValue).sum();
        assertEquals(107L, hits, "should match Python/ES baseline hit count");
        assertTrue(result.containsKey("search") || result.containsKey("auth"));
    }
}
