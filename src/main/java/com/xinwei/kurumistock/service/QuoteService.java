package com.xinwei.kurumistock.service;

import org.jooq.DSLContext;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.Collection;
import java.util.HashMap;
import java.util.Map;
import java.util.Optional;

import static com.xinwei.kurumistock.jooq.Tables.LATEST_QUOTE;

/**
 * 服务端取价：市价单、挂单撮合只用这里的价格，不信任客户端传来的价格（ADR 0009）。
 * 价格只来自 {@code latest_quote}（每只股票一行，由 marketdata 写入）。
 */
@Service
public class QuoteService {

    /** 业务表（持仓、成交记录、订单）的价格列是 NUMERIC(12,3)，成交价按这个精度取整。 */
    static final int PRICE_SCALE = 3;

    /**
     * @param price  成交价，已按 {@link #PRICE_SCALE} 取整，一定大于 0
     * @param source 价格来自哪张表，记日志用
     */
    public record Quote(String symbol, BigDecimal price, String source) {
    }

    private final DSLContext dsl;

    public QuoteService(DSLContext dsl) {
        this.dsl = dsl;
    }

    /** 最新价；没有行情（或价格不是正数）时为空，调用方不能当成 0 处理。 */
    public Optional<Quote> latest(String symbol) {
        return dsl.select(LATEST_QUOTE.PRICE)
                .from(LATEST_QUOTE)
                .where(LATEST_QUOTE.SYMBOL.eq(symbol))
                .fetchOptional(LATEST_QUOTE.PRICE)
                .flatMap(p -> normalize(symbol, p));
    }

    /** 批量取价与逐只取价保持同一业务精度；缺价和取整后非正数的报价不放入结果。 */
    public Map<String, Quote> latestBatch(Collection<String> symbols) {
        if (symbols.isEmpty()) {
            return Map.of();
        }
        Map<String, Quote> quotes = new HashMap<>();
        for (var row : dsl.select(LATEST_QUOTE.SYMBOL, LATEST_QUOTE.PRICE)
                .from(LATEST_QUOTE)
                .where(LATEST_QUOTE.SYMBOL.in(symbols))
                .fetch()) {
            normalize(row.value1(), row.value2()).ifPresent(quote -> quotes.put(quote.symbol(), quote));
        }
        return Map.copyOf(quotes);
    }

    private static Optional<Quote> normalize(String symbol, BigDecimal price) {
        if (price == null) {
            return Optional.empty();
        }
        BigDecimal rounded = price.setScale(PRICE_SCALE, RoundingMode.HALF_UP);
        return rounded.signum() > 0 ? Optional.of(new Quote(symbol, rounded, "latest_quote")) : Optional.empty();
    }
}
