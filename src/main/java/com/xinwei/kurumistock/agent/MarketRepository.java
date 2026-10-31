package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.jooq.tables.records.StockDataHistoryRecord;
import com.xinwei.kurumistock.jooq.tables.records.StockInfoRecord;
import org.jooq.DSLContext;
import org.springframework.stereotype.Repository;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.Optional;

import static com.xinwei.kurumistock.jooq.Tables.STOCK_DATA_HISTORY;
import static com.xinwei.kurumistock.jooq.Tables.STOCK_DATA_REALTIME;
import static com.xinwei.kurumistock.jooq.Tables.STOCK_INFO;
import static org.jooq.impl.DSL.when;

/** 股票基础信息与行情（stock_info、stock_data_realtime、stock_data_history）。 */
@Repository
public class MarketRepository {

    /** 一只股票最新的一笔实时行情。 */
    public record Tick(String stockNumber, BigDecimal price, LocalDateTime time, BigDecimal turnoverRate) {
    }

    private final DSLContext dsl;

    public MarketRepository(DSLContext dsl) {
        this.dsl = dsl;
    }

    public Optional<StockInfoRecord> findStock(String stockNumber) {
        return dsl.selectFrom(STOCK_INFO).where(STOCK_INFO.STOCK_NUMBER.eq(stockNumber)).fetchOptional();
    }

    public Map<String, String> stockNames(Collection<String> stockNumbers) {
        return dsl.select(STOCK_INFO.STOCK_NUMBER, STOCK_INFO.STOCK_NAME)
                .from(STOCK_INFO)
                .where(STOCK_INFO.STOCK_NUMBER.in(stockNumbers))
                .fetchMap(STOCK_INFO.STOCK_NUMBER, STOCK_INFO.STOCK_NAME);
    }

    /** 代码前缀或名称包含 q；代码完全相同的排最前，其次是代码前缀匹配。 */
    public List<StockInfoRecord> searchStocks(String q, int limit) {
        return dsl.selectFrom(STOCK_INFO)
                .where(STOCK_INFO.STOCK_NUMBER.startsWith(q).or(STOCK_INFO.STOCK_NAME.containsIgnoreCase(q)))
                .orderBy(when(STOCK_INFO.STOCK_NUMBER.eq(q), 0)
                                .when(STOCK_INFO.STOCK_NUMBER.startsWith(q), 1)
                                .otherwise(2),
                        STOCK_INFO.STOCK_NUMBER)
                .limit(limit)
                .fetch();
    }

    /** 每只股票最新的一笔行情；没有行情的股票不在结果里。 */
    public Map<String, Tick> latestTicks(Collection<String> stockNumbers) {
        var r = STOCK_DATA_REALTIME;
        return dsl.select(r.STOCK_NUMBER, r.NEW_PRICE, r.GET_TIME, r.TURNOVER_RATE)
                .distinctOn(r.STOCK_NUMBER)
                .from(r)
                .where(r.STOCK_NUMBER.in(stockNumbers)).and(r.NEW_PRICE.isNotNull())
                .orderBy(r.STOCK_NUMBER, r.GET_TIME.desc())
                .fetchMap(r.STOCK_NUMBER, rec -> new Tick(rec.value1(), rec.value2(), rec.value3(), rec.value4()));
    }

    public Optional<Tick> latestTick(String stockNumber) {
        return Optional.ofNullable(latestTicks(List.of(stockNumber)).get(stockNumber));
    }

    /** date 之前最近一个交易日的收盘价。 */
    public Optional<BigDecimal> closeBefore(String stockNumber, LocalDate date) {
        var h = STOCK_DATA_HISTORY;
        return dsl.select(h.CLOSE_PRICE)
                .from(h)
                .where(h.STOCK_NUMBER.eq(stockNumber))
                .and(h.GET_TIME.lt(date.atStartOfDay()))
                .and(h.CLOSE_PRICE.isNotNull())
                .orderBy(h.GET_TIME.desc())
                .limit(1)
                .fetchOptional(h.CLOSE_PRICE);
    }

    /** [from, to] 区间里最近的 limit 根日 K，按日期升序。from、to 为空表示不限。 */
    public List<StockDataHistoryRecord> dailyBars(String stockNumber, LocalDate from, LocalDate to, int limit) {
        var h = STOCK_DATA_HISTORY;
        var condition = h.STOCK_NUMBER.eq(stockNumber);
        if (from != null) {
            condition = condition.and(h.GET_TIME.ge(from.atStartOfDay()));
        }
        if (to != null) {
            condition = condition.and(h.GET_TIME.lt(to.plusDays(1).atStartOfDay()));
        }
        List<StockDataHistoryRecord> bars = dsl.selectFrom(h)
                .where(condition)
                .orderBy(h.GET_TIME.desc())
                .limit(limit)
                .fetch();
        return bars.reversed();
    }
}
