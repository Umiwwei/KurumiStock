package com.xinwei.kurumistock.service;

import org.jooq.DSLContext;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.Duration;
import java.time.Instant;
import java.time.OffsetDateTime;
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
     * @param price      成交价，已按 {@link #PRICE_SCALE} 取整，一定大于 0
     * @param source     价格来自哪张表，记日志用
     * @param receivedAt 这条报价写进 {@code latest_quote} 的时间（{@code update_time}），判断新鲜度用。
     *                   不用行情自己的时间 {@code ts}：回放的行情带的是历史时间
     */
    public record Quote(String symbol, BigDecimal price, String source, Instant receivedAt) {
    }

    private final DSLContext dsl;
    private final Duration maxAge;

    /**
     * @param maxAge 报价最多能用多久（{@code app.trading.quote-max-age}）。0 表示不检查，这是默认值：
     *               没有持续的行情源时（只导入过一次演示行情），开了检查就什么都成交不了
     */
    public QuoteService(DSLContext dsl, @Value("${app.trading.quote-max-age:0s}") Duration maxAge) {
        if (maxAge.isNegative()) {
            throw new IllegalArgumentException("app.trading.quote-max-age 不能为负数：" + maxAge);
        }
        this.dsl = dsl;
        this.maxAge = maxAge;
    }

    /**
     * 这条报价还能不能用来成交。市价单和挂单撮合在结算前都要过这一关：
     * 行情源停了之后，不能再按停之前的最后一个价格成交。
     */
    public boolean isFresh(Quote quote) {
        return maxAge.isZero() || !quote.receivedAt().plus(maxAge).isBefore(Instant.now());
    }

    /** 最新价；没有行情（或价格不是正数）时为空，调用方不能当成 0 处理。 */
    public Optional<Quote> latest(String symbol) {
        return dsl.select(LATEST_QUOTE.PRICE, LATEST_QUOTE.UPDATE_TIME)
                .from(LATEST_QUOTE)
                .where(LATEST_QUOTE.SYMBOL.eq(symbol))
                .fetchOptional()
                .flatMap(r -> normalize(symbol, r.value1(), r.value2()));
    }

    /** 批量取价与逐只取价保持同一业务精度；缺价和取整后非正数的报价不放入结果。 */
    public Map<String, Quote> latestBatch(Collection<String> symbols) {
        if (symbols.isEmpty()) {
            return Map.of();
        }
        Map<String, Quote> quotes = new HashMap<>();
        for (var row : dsl.select(LATEST_QUOTE.SYMBOL, LATEST_QUOTE.PRICE, LATEST_QUOTE.UPDATE_TIME)
                .from(LATEST_QUOTE)
                .where(LATEST_QUOTE.SYMBOL.in(symbols))
                .fetch()) {
            normalize(row.value1(), row.value2(), row.value3()).ifPresent(quote -> quotes.put(quote.symbol(), quote));
        }
        return Map.copyOf(quotes);
    }

    private static Optional<Quote> normalize(String symbol, BigDecimal price, OffsetDateTime receivedAt) {
        if (price == null) {
            return Optional.empty();
        }
        BigDecimal rounded = price.setScale(PRICE_SCALE, RoundingMode.HALF_UP);
        return rounded.signum() > 0 ? Optional.of(new Quote(symbol, rounded, "latest_quote", receivedAt.toInstant())) : Optional.empty();
    }
}
