package com.xinwei.kurumistock.service;

import org.jooq.DSLContext;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.Optional;

import static com.xinwei.kurumistock.jooq.Tables.LATEST_QUOTE;
import static com.xinwei.kurumistock.jooq.Tables.STOCK_DATA_REALTIME;

/**
 * 服务端取价：市价单、挂单撮合只用这里的价格，不信任客户端传来的价格（ADR 0009）。
 * <p>
 * 先读 {@code latest_quote}（每只股票一行，由 marketdata 写入）。这只股票在 {@code latest_quote} 里没有行、
 * 且打开了 {@code app.trading.legacy-quote-fallback} 时，再取 {@code stock_data_realtime} 里最新的一行：
 * dev 的演示行情只写在旧表里。生产环境默认关闭。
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
    private final boolean legacyFallback;

    public QuoteService(DSLContext dsl, @Value("${app.trading.legacy-quote-fallback:false}") boolean legacyFallback) {
        this.dsl = dsl;
        this.legacyFallback = legacyFallback;
    }

    /** 最新价；没有行情（或价格不是正数）时为空，调用方不能当成 0 处理。 */
    public Optional<Quote> latest(String symbol) {
        Optional<BigDecimal> price = dsl.select(LATEST_QUOTE.PRICE)
                .from(LATEST_QUOTE)
                .where(LATEST_QUOTE.SYMBOL.eq(symbol))
                .fetchOptional(LATEST_QUOTE.PRICE);
        String source = "latest_quote";
        if (price.isEmpty() && legacyFallback) {
            var r = STOCK_DATA_REALTIME;
            price = dsl.select(r.NEW_PRICE)
                    .from(r)
                    .where(r.STOCK_NUMBER.eq(symbol)).and(r.NEW_PRICE.gt(BigDecimal.ZERO))
                    .orderBy(r.GET_TIME.desc())
                    .limit(1)
                    .fetchOptional(r.NEW_PRICE);
            source = "stock_data_realtime";
        }
        String from = source;
        return price.map(p -> p.setScale(PRICE_SCALE, RoundingMode.HALF_UP))
                .filter(p -> p.signum() > 0)
                .map(p -> new Quote(symbol, p, from));
    }
}
