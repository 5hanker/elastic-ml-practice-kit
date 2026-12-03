/*
 * Copyright Elasticsearch B.V. and/or licensed to Elasticsearch B.V. under one
 * or more contributor license agreements. Licensed under the Elastic License
 * 2.0; you may not use this file except in compliance with the Elastic License
 * 2.0.
 */

package org.elasticsearch.xpack.esql.datasource.hybrid;

import org.elasticsearch.common.settings.Settings;
import org.elasticsearch.compute.data.BlockFactory;
import org.elasticsearch.compute.data.Page;
import org.elasticsearch.compute.operator.CloseableIterator;
import org.elasticsearch.xpack.esql.datasources.spi.Configured;
import org.elasticsearch.xpack.esql.datasources.spi.FormatReadContext;
import org.elasticsearch.xpack.esql.datasources.spi.FormatReader;
import org.elasticsearch.xpack.esql.datasources.spi.PassThroughRowPositionStrategy;
import org.elasticsearch.xpack.esql.datasources.spi.RowPositionStrategy;
import org.elasticsearch.xpack.esql.datasources.spi.SourceMetadata;
import org.elasticsearch.xpack.esql.datasources.spi.StorageObject;

import java.io.IOException;
import java.util.List;
import java.util.Map;

/**
 * Federation {@link FormatReader} for {@code .ehyb} hybrid segments.
 *
 * <p>Upstream implementation should:
 * <ol>
 *   <li>Buffer the {@link StorageObject} to a temp/local channel (ZIP needs random entry access)</li>
 *   <li>Reuse {@code HybridSegmentReader} core from the Phase 3 prototype for postings + columns</li>
 *   <li>Emit {@link Page}s through {@link BlockFactory}</li>
 *   <li>Honor projection / pushed filters / limits from {@link FormatReadContext}</li>
 * </ol>
 *
 * <p>This scaffold compiles only inside the Elasticsearch build. The standalone tested core is
 * {@code prototype/java/hybrid-reader}.
 */
public class HybridFormatReader implements FormatReader {

    private final Settings settings;
    private final BlockFactory blockFactory;

    public HybridFormatReader(Settings settings, BlockFactory blockFactory) {
        this.settings = settings;
        this.blockFactory = blockFactory;
    }

    @Override
    public String formatName() {
        return HybridDataSourcePlugin.FORMAT;
    }

    @Override
    public List<String> fileExtensions() {
        return List.of(".ehyb");
    }

    @Override
    public SourceMetadata metadata(StorageObject object) throws IOException {
        throw new UnsupportedOperationException("wire HybridSegmentReader.meta() -> SourceMetadata in upstream PR");
    }

    @Override
    public CloseableIterator<Page> read(StorageObject object, FormatReadContext context) throws IOException {
        throw new UnsupportedOperationException("wire HybridSegmentReader -> Page emission in upstream PR");
    }

    @Override
    public Configured<FormatReader> withConfigTrackingConsumedKeys(Map<String, Object> config) {
        return Configured.empty(this);
    }

    @Override
    public RowPositionStrategy rowPositionStrategy() {
        return PassThroughRowPositionStrategy.INSTANCE;
    }

    @Override
    public void close() {}
}
