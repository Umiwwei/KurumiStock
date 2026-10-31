package com.xinwei.kurumistock.service;

import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.xinwei.kurumistock.mapper.StockInfoMapper;
import com.xinwei.kurumistock.marketdata.MarketDataReader;
import com.xinwei.kurumistock.marketdata.MarketDataReader.Bar;
import com.xinwei.kurumistock.model.RealStock;
import com.xinwei.kurumistock.model.StockDataHistory;
import com.xinwei.kurumistock.model.StockDetailQuery;
import com.xinwei.kurumistock.model.StockInfo;
import org.jooq.Condition;
import org.jooq.DSLContext;
import org.json.JSONObject;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.List;
import java.util.Optional;

import static com.xinwei.kurumistock.jooq.Tables.LATEST_QUOTE;
import static com.xinwei.kurumistock.jooq.Tables.MARKET_BAR_1D;
import static com.xinwei.kurumistock.jooq.Tables.STOCK_INFO;
import static org.jooq.impl.DSL.noCondition;

/**
 * 行情页的旧接口（{@code /stock_data/*}）。数据来自 latest_quote、market_bar_1m、market_bar_1d（ADR 0010），
 * 返回结构沿用旧表的字段，前端不用改：
 * <ul>
 *   <li>时间是 {@code app.marketdata.zone} 下的本地时间，格式 {@code yyyy-MM-dd HH:mm:ss}；</li>
 *   <li>日线的 getTime 是收盘那笔成交的时间；涨跌额、涨跌幅、振幅相对前一根日线的收盘价；</li>
 *   <li>换手率要流通股本，新表没有；分时的买卖量新表也没有。这几个字段固定为 0。</li>
 * </ul>
 */
@Service
public class StockDataBaseService {

    /**
     * {@code /stock_data/{code}} 和 {@code POST /stock_data/{code}} 一次最多返回多少根日线（约 8 年，取最近的）。
     * 旧接口返回全部历史；新表不分区、保留期不限，不设上限的话一次请求可能扫出几十年的数据。
     */
    static final int MAX_DAILY_BARS = 2000;
    /** 分时最多返回多少根 1 分钟线（一整天）。 */
    static final int MAX_MINUTE_BARS = 1440;
    private static final DateTimeFormatter TIME = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");

    private final StockInfoMapper stockInfoMapper;
    private final QuoteService quoteService;
    private final MarketDataReader reader;
    private final DSLContext dsl;

    public StockDataBaseService(StockInfoMapper stockInfoMapper, QuoteService quoteService, MarketDataReader reader,
                                DSLContext dsl) {
        this.stockInfoMapper = stockInfoMapper;
        this.quoteService = quoteService;
        this.reader = reader;
        this.dsl = dsl;
    }

    /** 一只股票的日线，按日期升序。 */
    public List<StockDataHistory> getRecordByStockNumber(String stockNumber) {
        return history(stockNumber, reader.dailyBars(stockNumber, null, null, MAX_DAILY_BARS));
    }

    /** 一只股票 beginTime（含）以来的日线，按日期降序。beginTime 只取日期部分。 */
    public List<StockDataHistory> getRecordByStockNumberQuery(String stockNumber, JSONObject json) {
        LocalDate from = json.has("beginTime") ? parseDate(json.optString("beginTime")) : null;
        return history(stockNumber, reader.dailyBars(stockNumber, from, null, MAX_DAILY_BARS)).reversed();
    }

    public List<StockInfo> getInfoByStockNumber(String stockNumber) {
        return stockInfoMapper.findStockInfo(stockNumber);
    }

    /** 最新一根 1 分钟线往前 23 小时内的分时，按时间降序。 */
    public List<RealStock> getRecentRealStockByStockNumber(String stockNumber) {
        return reader.lastMinuteBar(stockNumber)
                .map(last -> realtime(stockNumber, last.minus(Duration.ofHours(23)), last.plusSeconds(1)))
                .orElseGet(List::of);
    }

    /** 今天（{@code app.marketdata.zone} 的日期）的分时，按时间升序。 */
    public List<RealStock> getRealInfoByStockNumber(String stockNumber) {
        LocalDate today = LocalDate.now(reader.zone());
        // 按时区算明天零点，不用固定 24 小时：有夏令时的时区一天可能是 23 或 25 小时
        Instant from = today.atStartOfDay(reader.zone()).toInstant();
        Instant to = today.plusDays(1).atStartOfDay(reader.zone()).toInstant();
        return realtime(stockNumber, from, to).reversed();
    }

    private List<RealStock> realtime(String stockNumber, Instant from, Instant to) {
        return reader.minuteBarsDescending(stockNumber, from, to, MAX_MINUTE_BARS).stream().map(b -> {
            RealStock r = new RealStock();
            r.setStockNumber(b.symbol());
            r.setGetTime(format(b.start()));
            r.setNewPrice(b.close().doubleValue());
            return r;
        }).toList();
    }

    /** 高级搜索：日线按代码、名称、交易所、时间筛选，按时间降序分页；realPrice 是最新价。 */
    public Page<StockDetailQuery> getDetailQueryHistory(int page, int size, String stockNumber, String stockName,
                                                        String exchangePlace, String beginTime, String endTime) {
        int pageNo = Math.max(page, 1);
        int pageSize = Math.clamp(size, 1, 100);
        var d = MARKET_BAR_1D;
        var i = STOCK_INFO;
        Condition condition = noCondition();
        if (StringUtils.hasText(stockNumber)) {
            condition = condition.and(d.SYMBOL.contains(stockNumber));
        }
        if (StringUtils.hasText(stockName)) {
            condition = condition.and(i.STOCK_NAME.contains(stockName));
        }
        String exchange = switch (exchangePlace == null ? "" : exchangePlace) {
            case "sz" -> "深圳";
            case "sh" -> "上海";
            case "bj" -> "北京";
            default -> null;
        };
        if (exchange != null) {
            condition = condition.and(i.EXCHANGE_PLACE.contains(exchange));
        }
        LocalDate from = parseDate(beginTime);
        LocalDate to = parseDate(endTime);
        if (from != null) {
            condition = condition.and(d.TRADE_DATE.ge(from));
        }
        if (to != null) {
            condition = condition.and(d.TRADE_DATE.le(to));
        }

        int total = dsl.fetchCount(dsl.select(d.SYMBOL).from(d).leftJoin(i).on(i.STOCK_NUMBER.eq(d.SYMBOL)).where(condition));
        List<StockDetailQuery> records = dsl.select(d.SYMBOL, i.STOCK_NAME, i.EXCHANGE_PLACE, d.OPEN, d.CLOSE, d.CLOSE_TS,
                        LATEST_QUOTE.PRICE)
                .from(d)
                .leftJoin(i).on(i.STOCK_NUMBER.eq(d.SYMBOL))
                .leftJoin(LATEST_QUOTE).on(LATEST_QUOTE.SYMBOL.eq(d.SYMBOL))
                .where(condition)
                .orderBy(d.TRADE_DATE.desc(), d.SYMBOL)
                .limit(pageSize)
                .offset((long) (pageNo - 1) * pageSize)
                .fetch(r -> {
                    StockDetailQuery q = new StockDetailQuery();
                    q.setStockNumber(r.value1());
                    q.setStockName(r.value2());
                    q.setExchangePlace(r.value3());
                    q.setOpenPrice(r.value4().doubleValue());
                    q.setClosePrice(r.value5().doubleValue());
                    q.setGetTime(format(r.value6().toInstant()));
                    q.setRealPrice(r.value7() == null ? 0 : r.value7().doubleValue());
                    return q;
                });
        Page<StockDetailQuery> result = new Page<>(pageNo, pageSize, total);
        result.setRecords(records);
        return result;
    }

    // 判断是否满足挂单条件，价格来源和撮合一致（QuoteService）；没有行情时不可执行
    public boolean isOrderExecutable(String stockNumber, double expectedPrice, String orderType) {
        Optional<BigDecimal> latest = quoteService.latest(stockNumber).map(QuoteService.Quote::price);
        if (latest.isEmpty()) {
            return false;
        }
        int cmp = latest.get().compareTo(BigDecimal.valueOf(expectedPrice));
        if (orderType.equals("buy_limit")) {
            return cmp <= 0; // 买入条件：当前价格 <= 期望价格
        } else if (orderType.equals("sell_limit")) {
            return cmp >= 0; // 卖出条件：当前价格 >= 期望价格
        }
        return false;
    }

    /** bars 按日期升序；第一根的前收盘再往前查一根。 */
    private List<StockDataHistory> history(String stockNumber, List<Bar> bars) {
        List<StockDataHistory> result = new ArrayList<>(bars.size());
        BigDecimal prevClose = bars.isEmpty() ? null
                : reader.closeBefore(stockNumber, bars.getFirst().tradeDate()).orElse(null);
        for (Bar b : bars) {
            BigDecimal base = prevClose == null ? b.open() : prevClose;
            BigDecimal change = b.close().subtract(base);
            StockDataHistory h = new StockDataHistory();
            h.setStockNumber(b.symbol());
            h.setGetTime(format(b.closeTs()));
            h.setOpenPrice(b.open().doubleValue());
            h.setClosePrice(b.close().doubleValue());
            h.setHighestPrice(b.high().doubleValue());
            h.setLowestPrice(b.low().doubleValue());
            h.setTurnover(b.volume().min(BigDecimal.valueOf(Integer.MAX_VALUE)).intValue());
            h.setTurnoverPrice(b.turnover().setScale(2, RoundingMode.HALF_UP).doubleValue());
            h.setPriceAmplitude(change.setScale(3, RoundingMode.HALF_UP).doubleValue());
            h.setPriceChange(percent(change, base));
            h.setAmplitude(percent(b.high().subtract(b.low()), base));
            result.add(h);
            prevClose = b.close();
        }
        return result;
    }

    private static double percent(BigDecimal part, BigDecimal base) {
        return base.signum() == 0 ? 0 : part.multiply(BigDecimal.valueOf(100)).divide(base, 3, RoundingMode.HALF_UP).doubleValue();
    }

    private String format(Instant ts) {
        return reader.toLocal(ts).format(TIME);
    }

    /** 取开头的 yyyy-MM-dd；空串或格式不对时返回 null（不加这个条件）。 */
    private static LocalDate parseDate(String text) {
        if (!StringUtils.hasText(text) || text.strip().length() < 10) {
            return null;
        }
        try {
            return LocalDate.parse(text.strip().substring(0, 10));
        } catch (DateTimeParseException e) {
            return null;
        }
    }
}
