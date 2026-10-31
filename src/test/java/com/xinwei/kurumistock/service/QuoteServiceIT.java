package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;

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
}
