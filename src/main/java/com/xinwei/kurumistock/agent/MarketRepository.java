package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.jooq.tables.records.StockInfoRecord;
import com.xinwei.kurumistock.marketdata.MarketDataReader;
import org.jooq.Condition;
import org.jooq.DSLContext;
import org.jooq.Field;
import org.jooq.Record3;
import org.jooq.Record4;
import org.jooq.Select;
import org.jooq.impl.SQLDataType;
import org.springframework.stereotype.Repository;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;

import static com.xinwei.kurumistock.jooq.Tables.STOCK_INFO;
import static com.xinwei.kurumistock.jooq.Tables.STOCK_SEARCH_TERM;
import static org.jooq.impl.DSL.castNull;
import static org.jooq.impl.DSL.charLength;
import static org.jooq.impl.DSL.condition;
import static org.jooq.impl.DSL.field;
import static org.jooq.impl.DSL.inline;
import static org.jooq.impl.DSL.lower;
import static org.jooq.impl.DSL.name;
import static org.jooq.impl.DSL.select;
import static org.jooq.impl.DSL.val;
import static org.jooq.impl.DSL.when;

/** 股票基础信息（stock_info、stock_search_term）与行情（latest_quote、market_bar_1d，经 {@link MarketDataReader}）。 */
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

    /** 搜索命中的一只股票。matchedBy：code / name / alias / pinyin / fuzzy；matchedTerm 是命中的别名或拼音。 */
    public record StockHit(String stockNumber, String stockName, String exchange, String matchedBy, String matchedTerm) {
    }

    /**
     * 按代码、名称、别名、拼音搜索股票（docs/adr/0030-stock-search-terms-and-pg-trgm.md）。
     * 每只股票取最好的一档；档内按代码命中的按代码排，其余按名称长度、代码排序：
     * <ol start="0">
     *   <li>代码完全相等</li>
     *   <li>名称或别名完全相等</li>
     *   <li>代码前缀</li>
     *   <li>名称前缀；拼音全拼或首字母完全相等</li>
     *   <li>名称子串；别名子串；拼音或首字母前缀</li>
     *   <li>模糊（三元组相似度），只在前面几档不足 limit 条时才补</li>
     * </ol>
     */
    public List<StockHit> searchStocks(StockSearchQuery q, int limit) {
        List<StockHit> hits = new ArrayList<>(exactHits(q, limit));
        if (hits.size() < limit && q.text().length() >= 2) {
            hits.addAll(fuzzyHits(q, hits.stream().map(StockHit::stockNumber).toList(), limit - hits.size()));
        }
        return hits;
    }

    private List<StockHit> exactHits(StockSearchQuery q, int limit) {
        var s = STOCK_INFO;
        var t = STOCK_SEARCH_TERM;
        String text = q.text();
        Field<String> noTerm = castNull(SQLDataType.VARCHAR);

        Select<Record4<String, Integer, String, String>> candidates = select(
                s.STOCK_NUMBER,
                when(lower(s.STOCK_NAME).eq(text), 1).when(lower(s.STOCK_NAME).startsWith(text), 3).otherwise(4),
                inline("name"), noTerm)
                .from(s).where(s.STOCK_NAME.containsIgnoreCase(text));
        candidates = candidates.unionAll(select(
                t.STOCK_NUMBER, when(t.TERM.eq(text), 1).otherwise(4), inline("alias"), t.TERM)
                .from(t).where(t.KIND.eq("alias").and(t.TERM.contains(text))));
        if (q.code() != null) {
            candidates = candidates.unionAll(select(
                    s.STOCK_NUMBER, when(s.STOCK_NUMBER.eq(q.code()), 0).otherwise(2), inline("code"), noTerm)
                    .from(s).where(s.STOCK_NUMBER.startsWith(q.code())));
        }
        if (q.letters()) {
            candidates = candidates.unionAll(select(
                    t.STOCK_NUMBER, when(t.TERM.eq(text), 3).otherwise(4), inline("pinyin"), t.TERM)
                    .from(t).where(t.KIND.in("pinyin", "initials").and(t.TERM.startsWith(text))));
        }

        Field<String> number = field(name("stock_number"), String.class);
        Field<Integer> tier = field(name("tier"), Integer.class);
        Field<String> matchedBy = field(name("matched_by"), String.class);
        Field<String> matchedTerm = field(name("matched_term"), String.class);
        // 每只股票只留最好的一档；同档时名称、代码命中（matched_term 为空）优先于别名、拼音
        var best = select(number, tier, matchedBy, matchedTerm)
                .distinctOn(number)
                .from(candidates.asTable("c", "stock_number", "tier", "matched_by", "matched_term"))
                .orderBy(number, tier, matchedTerm.asc().nullsFirst())
                .asTable("b");
        return dsl.select(s.STOCK_NUMBER, s.STOCK_NAME, s.EXCHANGE_PLACE, best.field(matchedBy), best.field(matchedTerm))
                .from(best).join(s).on(s.STOCK_NUMBER.eq(best.field(number)))
                // 档内：按代码命中的直接按代码排；其余先按名称长度（查询词占名称的比例越大越靠前），再按代码
                .orderBy(best.field(tier),
                        when(best.field(matchedBy).eq("code"), 0).otherwise(charLength(s.STOCK_NAME)),
                        s.STOCK_NUMBER)
                .limit(limit)
                .fetch(r -> new StockHit(r.value1(), r.value2(), r.value3(), r.value4(), r.value5()));
    }

    /** 名称（以及查询是字母时的拼音全拼）和查询词的三元组相似度超过 pg_trgm 默认阈值（0.3）的股票，按相似度降序。 */
    private List<StockHit> fuzzyHits(StockSearchQuery q, List<String> exclude, int limit) {
        var s = STOCK_INFO;
        var t = STOCK_SEARCH_TERM;
        Field<String> text = val(q.text());

        Select<Record3<String, Float, String>> candidates = select(
                s.STOCK_NUMBER, similarity(lower(s.STOCK_NAME), text), castNull(SQLDataType.VARCHAR))
                // 写成 lower(stock_name) 才能用上 stock_info_name_trgm（表达式索引，见 V16）
                .from(s).where(similar(lower(s.STOCK_NAME), text));
        if (q.letters()) {
            candidates = candidates.unionAll(select(t.STOCK_NUMBER, similarity(t.TERM, text), t.TERM)
                    .from(t).where(t.KIND.eq("pinyin").and(similar(t.TERM, text))));
        }

        Field<String> number = field(name("stock_number"), String.class);
        Field<Float> score = field(name("score"), Float.class);
        Field<String> matchedTerm = field(name("matched_term"), String.class);
        var best = select(number, score, matchedTerm)
                .distinctOn(number)
                .from(candidates.asTable("c", "stock_number", "score", "matched_term"))
                .where(number.notIn(exclude))
                .orderBy(number, score.desc())
                .asTable("b");
        return dsl.select(s.STOCK_NUMBER, s.STOCK_NAME, s.EXCHANGE_PLACE, best.field(matchedTerm))
                .from(best).join(s).on(s.STOCK_NUMBER.eq(best.field(number)))
                .orderBy(best.field(score).desc(), s.STOCK_NUMBER)
                .limit(limit)
                .fetch(r -> new StockHit(r.value1(), r.value2(), r.value3(), "fuzzy", r.value4()));
    }

    // pg_trgm 装在 public（V16），运行时 search_path 只有 biz，所以函数和操作符都写全名
    private static Field<Float> similarity(Field<String> column, Field<String> text) {
        return field("public.similarity({0}, {1})", Float.class, column, text);
    }

    private static Condition similar(Field<String> column, Field<String> text) {
        return condition("{0} OPERATOR(public.%) {1}", column, text);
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
