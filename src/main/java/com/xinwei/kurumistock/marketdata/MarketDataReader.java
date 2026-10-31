package com.xinwei.kurumistock.marketdata;

import org.jooq.Condition;
import org.jooq.DSLContext;
import org.springframework.stereotype.Repository;

import java.math.BigDecimal;
import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.Optional;

import static com.xinwei.kurumistock.jooq.Tables.LATEST_QUOTE;
import static com.xinwei.kurumistock.jooq.Tables.MARKET_BAR_1D;
import static com.xinwei.kurumistock.jooq.Tables.MARKET_BAR_1M;

/**
 * 行情的读取方：最新价（latest_quote）、1 分钟线、日线（ADR 0008、0010）。
 * <p>
 * 表里的时间都是 UTC。对外的接口沿用旧表的「本地时间」写法（不带时区），按 {@code app.marketdata.zone}
 * 换算，默认 Asia/Shanghai：演示数据是 A 股。
 */
@Repository
public class MarketDataReader {

    /** 一只股票的最新成交。 */
    public record Quote(String symbol, BigDecimal price, Instant ts) {
    }

    /**
     * 一根 K 线。1 分钟线的 start 是这一分钟的开始，日线的 start 是 UTC 日期的零点；
     * closeTs 是收盘那笔成交的时间。
     */
    public record Bar(String symbol, Instant start, LocalDate tradeDate, BigDecimal open, BigDecimal high,
                      BigDecimal low, BigDecimal close, BigDecimal volume, BigDecimal turnover, long tradeCount,
                      Instant closeTs) {
    }

    private final DSLContext dsl;
    private final ZoneId zone;

    public MarketDataReader(DSLContext dsl, MarketDataProperties properties) {
        this.dsl = dsl;
        this.zone = properties.zone();
    }

    /** 对外显示用的时区。 */
    public ZoneId zone() {
        return zone;
    }

    public LocalDateTime toLocal(Instant ts) {
        return LocalDateTime.ofInstant(ts, zone);
    }

    public Map<String, Quote> latestQuotes(Collection<String> symbols) {
        var q = LATEST_QUOTE;
        return dsl.select(q.SYMBOL, q.PRICE, q.TS)
                .from(q)
                .where(q.SYMBOL.in(symbols))
                .fetchMap(q.SYMBOL, r -> new Quote(r.value1(), r.value2(), r.value3().toInstant()));
    }

    /** 所有股票的最新成交，按代码排序。 */
    public List<Quote> allQuotes() {
        var q = LATEST_QUOTE;
        return dsl.select(q.SYMBOL, q.PRICE, q.TS)
                .from(q)
                .orderBy(q.SYMBOL)
                .fetch(r -> new Quote(r.value1(), r.value2(), r.value3().toInstant()));
    }

    public Optional<Quote> latestQuote(String symbol) {
        return Optional.ofNullable(latestQuotes(List.of(symbol)).get(symbol));
    }

    /** date（UTC 日期）之前最近一根日线的收盘价。 */
    public Optional<BigDecimal> closeBefore(String symbol, LocalDate date) {
        var d = MARKET_BAR_1D;
        return dsl.select(d.CLOSE)
                .from(d)
                .where(d.SYMBOL.eq(symbol)).and(d.TRADE_DATE.lt(date))
                .orderBy(d.TRADE_DATE.desc())
                .limit(1)
                .fetchOptional(d.CLOSE);
    }

    /** [from, to] 区间（UTC 日期，为空表示不限）里最近的 limit 根日线，按日期升序。 */
    public List<Bar> dailyBars(String symbol, LocalDate from, LocalDate to, int limit) {
        return dailyBars(dailyCondition(symbol, from, to), limit, 0).reversed();
    }

    /** 和 {@link #dailyBars(String, LocalDate, LocalDate, int)} 相同的条件，按日期降序分页。 */
    public List<Bar> dailyBarsDescending(String symbol, LocalDate from, LocalDate to, int limit, int offset) {
        return dailyBars(dailyCondition(symbol, from, to), limit, offset);
    }

    public int countDailyBars(String symbol, LocalDate from, LocalDate to) {
        return dsl.fetchCount(MARKET_BAR_1D, dailyCondition(symbol, from, to));
    }

    private static Condition dailyCondition(String symbol, LocalDate from, LocalDate to) {
        var d = MARKET_BAR_1D;
        Condition condition = d.SYMBOL.eq(symbol);
        if (from != null) {
            condition = condition.and(d.TRADE_DATE.ge(from));
        }
        if (to != null) {
            condition = condition.and(d.TRADE_DATE.le(to));
        }
        return condition;
    }

    private List<Bar> dailyBars(Condition condition, int limit, int offset) {
        var d = MARKET_BAR_1D;
        return dsl.selectFrom(d)
                .where(condition)
                .orderBy(d.TRADE_DATE.desc())
                .limit(limit)
                .offset(offset)
                .fetch(r -> new Bar(r.getSymbol(), r.getTradeDate().atStartOfDay(ZoneOffset.UTC).toInstant(),
                        r.getTradeDate(), r.getOpen(), r.getHigh(), r.getLow(), r.getClose(), r.getVolume(),
                        r.getTurnover(), r.getTradeCount(), r.getCloseTs().toInstant()));
    }

    /** [from, to) 之间的 1 分钟线，按时间降序，最多 limit 根。 */
    public List<Bar> minuteBarsDescending(String symbol, Instant from, Instant to, int limit) {
        var m = MARKET_BAR_1M;
        return dsl.selectFrom(m)
                .where(m.SYMBOL.eq(symbol))
                .and(m.BUCKET.ge(from.atOffset(ZoneOffset.UTC)))
                .and(m.BUCKET.lt(to.atOffset(ZoneOffset.UTC)))
                .orderBy(m.BUCKET.desc())
                .limit(limit)
                .fetch(r -> new Bar(r.getSymbol(), r.getBucket().toInstant(),
                        LocalDate.ofInstant(r.getBucket().toInstant(), ZoneOffset.UTC), r.getOpen(), r.getHigh(),
                        r.getLow(), r.getClose(), r.getVolume(), r.getTurnover(), r.getTradeCount(),
                        r.getCloseTs().toInstant()));
    }

    /** 这只股票最新一根 1 分钟线的开始时间。 */
    public Optional<Instant> lastMinuteBar(String symbol) {
        var m = MARKET_BAR_1M;
        return dsl.select(m.BUCKET)
                .from(m)
                .where(m.SYMBOL.eq(symbol))
                .orderBy(m.BUCKET.desc())
                .limit(1)
                .fetchOptional(m.BUCKET)
                .map(t -> t.toInstant());
    }
}
