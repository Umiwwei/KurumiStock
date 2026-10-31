package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.jooq.tables.records.StockInfoRecord;
import com.xinwei.kurumistock.marketdata.MarketDataReader;
import org.jooq.DSLContext;
import org.springframework.stereotype.Repository;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;

import static com.xinwei.kurumistock.jooq.Tables.STOCK_INFO;
import static org.jooq.impl.DSL.when;

/** 股票基础信息（stock_info）与行情（latest_quote、market_bar_1d，经 {@link MarketDataReader}）。 */
@Repository
public class MarketRepository {

    /**
     * 一只股票最新的一笔成交。time 是 {@code app.marketdata.zone} 下的本地时间；
     * 换手率要有流通股本才能算，新表里没有，固定为空。
     */
    public record Tick(String stockNumber, BigDecimal price, LocalDateTime time, BigDecimal turnoverRate) {
    }

    private final DSLContext dsl;
    private final MarketDataReader reader;

    public MarketRepository(DSLContext dsl, MarketDataReader reader) {
        this.dsl = dsl;
        this.reader = reader;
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

    /** 每只股票最新的一笔行情（latest_quote）；没有行情的股票不在结果里。 */
    public Map<String, Tick> latestTicks(Collection<String> stockNumbers) {
        Map<String, Tick> ticks = new LinkedHashMap<>();
        reader.latestQuotes(stockNumbers).forEach((symbol, q) ->
                ticks.put(symbol, new Tick(symbol, q.price(), reader.toLocal(q.ts()), null)));
        return ticks;
    }

    public Optional<Tick> latestTick(String stockNumber) {
        return Optional.ofNullable(latestTicks(List.of(stockNumber)).get(stockNumber));
    }

    /** date 之前最近一根日线的收盘价。 */
    public Optional<BigDecimal> closeBefore(String stockNumber, LocalDate date) {
        return reader.closeBefore(stockNumber, date);
    }

    /** [from, to] 区间里最近的 limit 根日 K（market_bar_1d），按日期升序。from、to 为空表示不限。 */
    public List<MarketDataReader.Bar> dailyBars(String stockNumber, LocalDate from, LocalDate to, int limit) {
        return reader.dailyBars(stockNumber, from, to, limit);
    }
}
