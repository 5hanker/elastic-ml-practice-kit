package org.elasticsearch.xpack.esql.datasource.hybrid;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.github.luben.zstd.ZstdInputStream;
import org.roaringbitmap.RoaringBitmap;

import java.io.ByteArrayInputStream;
import java.io.DataInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;

/**
 * Reads one {@code .ehyb} hybrid segment (ZIP) produced by the Phase 2/3 indexer.
 * Core used by the ES|QL Data Federation {@code FormatReader} scaffold.
 */
public final class HybridSegmentReader implements AutoCloseable {

    private static final byte[] MAGIC = "EIDX001\n".getBytes(StandardCharsets.US_ASCII);
    private static final Pattern TOKEN = Pattern.compile("[a-z0-9_./-]+", Pattern.CASE_INSENSITIVE);
    private static final ObjectMapper MAPPER = new ObjectMapper();

    private final Path ehybPath;
    private final ZipFile zip;
    private final JsonNode meta;

    public HybridSegmentReader(Path ehybPath) throws IOException {
        this.ehybPath = ehybPath;
        this.zip = new ZipFile(ehybPath.toFile());
        this.meta = MAPPER.readTree(readEntry("meta.json"));
    }

    public JsonNode meta() {
        return meta;
    }

    public Instant timeMin() {
        return Instant.parse(meta.get("time_min").asText());
    }

    public Instant timeMax() {
        return Instant.parse(meta.get("time_max").asText());
    }

    public boolean overlaps(Instant start, Instant endExclusive) {
        return timeMax().compareTo(start) >= 0 && timeMin().isBefore(endExclusive);
    }

    public Map<String, Long> matchAndCountByService(String phrase, Instant start, Instant endExclusive) throws IOException {
        List<String> terms = tokenize(phrase);
        RoaringBitmap candidates = intersectPostings(terms);
        if (candidates.isEmpty()) {
            return Map.of();
        }
        Columns cols = loadDims();
        Map<String, Long> counts = new LinkedHashMap<>();
        for (int docId : candidates) {
            Instant ts = Instant.parse(cols.timestamps.get(docId));
            if (ts.isBefore(start) || ts.compareTo(endExclusive) >= 0) {
                continue;
            }
            counts.merge(cols.services.get(docId), 1L, Long::sum);
        }
        return sortByValueDesc(counts);
    }

    private RoaringBitmap intersectPostings(List<String> terms) throws IOException {
        Map<String, RoaringBitmap> postings = loadWantedPostings(Set.copyOf(terms));
        if (terms.isEmpty()) {
            return new RoaringBitmap();
        }
        RoaringBitmap first = postings.get(terms.get(0));
        if (first == null) {
            return new RoaringBitmap();
        }
        RoaringBitmap out = first.clone();
        for (int i = 1; i < terms.size(); i++) {
            RoaringBitmap next = postings.get(terms.get(i));
            if (next == null) {
                return new RoaringBitmap();
            }
            out.and(next);
        }
        return out;
    }

    private Map<String, RoaringBitmap> loadWantedPostings(Set<String> wanted) throws IOException {
        byte[] blob = readEntry("message.idx");
        ByteBuffer buf = ByteBuffer.wrap(blob).order(ByteOrder.LITTLE_ENDIAN);
        byte[] magic = new byte[8];
        buf.get(magic);
        if (!java.util.Arrays.equals(magic, MAGIC)) {
            throw new IOException("bad message.idx magic in " + ehybPath);
        }
        int termCount = buf.getInt();
        Map<String, RoaringBitmap> found = new TreeMap<>();
        for (int i = 0; i < termCount; i++) {
            int tlen = Short.toUnsignedInt(buf.getShort());
            byte[] tb = new byte[tlen];
            buf.get(tb);
            String term = new String(tb, StandardCharsets.UTF_8);
            int rlen = buf.getInt();
            byte[] rb = new byte[rlen];
            buf.get(rb);
            if (wanted.contains(term)) {
                found.put(term, deserializeBitmap(rb));
                if (found.size() == wanted.size()) {
                    break;
                }
            }
        }
        return found;
    }

    private static RoaringBitmap deserializeBitmap(byte[] bytes) throws IOException {
        RoaringBitmap bm = new RoaringBitmap();
        try (DataInputStream in = new DataInputStream(new ByteArrayInputStream(bytes))) {
            bm.deserialize(in);
        }
        return bm;
    }

    private Columns loadDims() throws IOException {
        byte[] compressed = readEntry("dims.jsonl.zst");
        String text;
        try (InputStream in = new ZstdInputStream(new ByteArrayInputStream(compressed))) {
            text = new String(in.readAllBytes(), StandardCharsets.UTF_8);
        }
        List<String> timestamps = new ArrayList<>();
        List<String> services = new ArrayList<>();
        for (String line : text.split("\n")) {
            if (line.isBlank()) {
                continue;
            }
            JsonNode row = MAPPER.readTree(line);
            timestamps.add(row.get("@timestamp").asText());
            services.add(row.get("service.name").asText());
        }
        return new Columns(timestamps, services);
    }

    private byte[] readEntry(String name) throws IOException {
        ZipEntry entry = zip.getEntry(name);
        if (entry == null) {
            throw new IOException("missing " + name + " in " + ehybPath);
        }
        try (InputStream in = zip.getInputStream(entry)) {
            return in.readAllBytes();
        }
    }

    static List<String> tokenize(String text) {
        Matcher m = TOKEN.matcher(text.toLowerCase(Locale.ROOT));
        List<String> out = new ArrayList<>();
        while (m.find()) {
            out.add(m.group());
        }
        return out;
    }

    private static Map<String, Long> sortByValueDesc(Map<String, Long> in) {
        List<Map.Entry<String, Long>> entries = new ArrayList<>(in.entrySet());
        entries.sort((a, b) -> Long.compare(b.getValue(), a.getValue()));
        Map<String, Long> out = new LinkedHashMap<>();
        for (var e : entries) {
            out.put(e.getKey(), e.getValue());
        }
        return out;
    }

    @Override
    public void close() throws IOException {
        zip.close();
    }

    private record Columns(List<String> timestamps, List<String> services) {}

    public static Map<String, Long> queryDataset(Path datasetRoot, String phrase, Instant start, Instant endExclusive)
        throws IOException {
        Path segments = datasetRoot.resolve("segments");
        Map<String, Long> totals = new LinkedHashMap<>();
        try (var stream = Files.list(segments)) {
            List<Path> files = stream.filter(p -> p.getFileName().toString().endsWith(".ehyb")).sorted().toList();
            for (Path file : files) {
                try (HybridSegmentReader reader = new HybridSegmentReader(file)) {
                    if (reader.overlaps(start, endExclusive) == false) {
                        continue;
                    }
                    for (var e : reader.matchAndCountByService(phrase, start, endExclusive).entrySet()) {
                        totals.merge(e.getKey(), e.getValue(), Long::sum);
                    }
                }
            }
        }
        return sortByValueDesc(totals);
    }
}
