/*
 * Copyright Elasticsearch B.V. and/or licensed to Elasticsearch B.V. under one
 * or more contributor license agreements. Licensed under the Elastic License
 * 2.0; you may not use this file except in compliance with the Elastic License
 * 2.0.
 */

package org.elasticsearch.xpack.esql.datasource.hybrid;

import org.elasticsearch.common.settings.Settings;
import org.elasticsearch.plugins.Plugin;
import org.elasticsearch.xpack.esql.datasources.spi.DataSourcePlugin;
import org.elasticsearch.xpack.esql.datasources.spi.FormatReaderFactory;
import org.elasticsearch.xpack.esql.datasources.spi.FormatSpec;

import java.util.Map;
import java.util.Set;

/**
 * Data Federation plugin registering the {@code elastic_hybrid} format for {@code .ehyb} segments.
 *
 * <p>This is a scaffold for upstreaming into {@code x-pack/plugin/esql-datasource-hybrid}.
 * It mirrors {@code NdJsonDataSourcePlugin} / {@code ParquetDataSourcePlugin}.
 */
public class HybridDataSourcePlugin extends Plugin implements DataSourcePlugin {

    public static final String FORMAT = "elastic_hybrid";

    @Override
    public Set<FormatSpec> formatSpecs() {
        return Set.of(new FormatSpec(FORMAT, Set.of(".ehyb"), Set.of(), config -> {}));
    }

    @Override
    public Map<String, FormatReaderFactory> formatReaders(Settings settings) {
        return Map.of(FORMAT, HybridFormatReader::new);
    }
}
