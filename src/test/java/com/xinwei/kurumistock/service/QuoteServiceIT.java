package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;

import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;

/** 价格只来自 latest_quote；没有价格或价格不为正数时为空。 */
class QuoteServiceIT extends IntegrationTest {

    @Autowired TestData data;
    @Autowired QuoteService quoteService;

    @Test
    void readsLatestQuoteRoundedToBusinessPrecision() {
        data.quote("AAPL", "187.123456");

        QuoteService.Quote quote = quoteService.latest("AAPL").orElseThrow();
        assertThat(quote.price()).isEqualByComparingTo("187.123");
        assertThat(quote.source()).isEqualTo("latest_quote");
        assertThat(quoteService.latest("MSFT")).isEmpty();
    }

    @Test
    void nonPositivePriceIsNoQuote() {
        data.quote("ZERO", "0");

        assertThat(quoteService.latest("ZERO")).isEmpty();
    }

    @Test
    void batchQuotesKeepSingleQuotePrecisionAndMissingPriceRules() {
        data.quote("BATCH_OK", "187.123456");
        data.quote("BATCH_ZERO", "0");
        data.quote("BATCH_TINY", "0.0004");

        var quotes = quoteService.latestBatch(List.of("BATCH_OK", "BATCH_OK", "BATCH_ZERO", "BATCH_TINY", "MISSING"));

        assertThat(quotes).containsOnlyKeys("BATCH_OK");
        assertThat(quotes.get("BATCH_OK")).isEqualTo(quoteService.latest("BATCH_OK").orElseThrow());
        assertThat(quoteService.latest("BATCH_TINY")).isEmpty();
        assertThat(quoteService.latestBatch(List.of())).isEmpty();
    }
}
