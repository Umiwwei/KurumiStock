package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.jooq.DSLContext;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;

import static org.assertj.core.api.Assertions.assertThat;

/** 价格来源：latest_quote 优先；旧表只在打开回退（dev）时用；没有价格或价格不为正数时为空。 */
class QuoteServiceIT extends IntegrationTest {

    @Autowired DSLContext dsl;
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
    void legacyFallbackOnlyWhenEnabled() {
        data.tick("600999", "2026-10-28 10:00:00", 10.50);
        data.tick("600999", "2026-10-28 10:00:10", 9.80);

        assertThat(quoteService.latest("600999")).as("test profile 和生产一样不回退").isEmpty();

        QuoteService withFallback = new QuoteService(dsl, true);
        QuoteService.Quote quote = withFallback.latest("600999").orElseThrow();
        assertThat(quote.price()).as("取最新一行").isEqualByComparingTo("9.80");
        assertThat(quote.source()).isEqualTo("stock_data_realtime");
    }

    @Test
    void latestQuoteWinsOverLegacyTable() {
        data.tick("600998", "2026-10-28 10:00:00", 1.00);
        data.quote("600998", "20.00");

        assertThat(new QuoteService(dsl, true).latest("600998").orElseThrow().price()).isEqualByComparingTo("20.00");
    }

    @Test
    void nonPositivePriceIsNoQuote() {
        data.quote("ZERO", "0");
        data.tick("600997", "2026-10-28 10:00:00", 0.0);

        assertThat(quoteService.latest("ZERO")).isEmpty();
        assertThat(new QuoteService(dsl, true).latest("600997")).isEmpty();
    }

    @Test
    void legacyBadRowDoesNotHideAnEarlierValidPrice() {
        data.tick("600996", "2026-10-28 10:00:00", 8.50);
        data.tick("600996", "2026-10-28 10:00:10", 0.0);

        assertThat(new QuoteService(dsl, true).latest("600996").orElseThrow().price()).isEqualByComparingTo("8.50");
    }
}
