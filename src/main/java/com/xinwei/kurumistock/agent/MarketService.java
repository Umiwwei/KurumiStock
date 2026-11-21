package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.agent.AgentModels.BarSummary;
import com.xinwei.kurumistock.agent.AgentModels.DailyBar;
import com.xinwei.kurumistock.agent.AgentModels.DailyBars;
import com.xinwei.kurumistock.agent.AgentModels.Quote;
import com.xinwei.kurumistock.agent.AgentModels.Stock;
import com.xinwei.kurumistock.agent.MarketRepository.Tick;
import com.xinwei.kurumistock.jooq.tables.records.StockInfoRecord;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.LocalDate;
import java.util.Comparator;
import java.util.List;
import java.util.Objects;

/** 股票搜索、最新行情、日 K。股票代码先查 stock_info，不存在就明确报错，避免模型编造行情。 */
@Service
@Transactional(readOnly = true)
public class MarketService {

    private final MarketRepository market;

    public MarketService(MarketRepository market) {
        this.market = market;
    }

    public List<Stock> search(String q, int limit) {
        StockSearchQuery query = StockSearchQuery.parse(q);
        if (query.text().isEmpty()) {
            // 空查询词会匹配所有股票，按参数错误处理，让 Agent 换关键词
            throw new AgentApiException(AgentError.INVALID_ARGUMENT, "q: 不能只有空白");
        }
        return market.searchStocks(query, limit).stream()
                .map(s -> new Stock(s.stockNumber(), s.stockName(), s.exchange(), s.matchedBy(), s.matchedTerm()))
                .toList();
    }

    public Quote quote(String stockNumber) {
        StockInfoRecord stock = requireStock(stockNumber);
        Tick tick = market.latestTick(stockNumber)
                .orElseThrow(() -> new AgentApiException(AgentError.QUOTE_NOT_FOUND, stockNumber + " 暂无行情数据"));
        BigDecimal prevClose = market.closeBefore(stockNumber, tick.time().toLocalDate()).orElse(null);
        BigDecimal change = prevClose == null ? null : tick.price().subtract(prevClose);
        return new Quote(stockNumber, stock.getStockName(), tick.price(), tick.time(), prevClose, change,
                change == null ? null : PortfolioService.percent(change, prevClose), tick.turnoverRate());
    }

    public DailyBars dailyBars(String stockNumber, LocalDate from, LocalDate to, int limit) {
        StockInfoRecord stock = requireStock(stockNumber);
        if (from != null && to != null && from.isAfter(to)) {
            throw new AgentApiException(AgentError.INVALID_ARGUMENT, "from 不能晚于 to");
        }
        List<DailyBar> bars = market.dailyBars(stockNumber, from, to, limit).stream()
                .map(b -> new DailyBar(b.tradeDate(), b.open(), b.high(), b.low(), b.close(),
                        b.volume().setScale(0, RoundingMode.HALF_UP).longValue()))
                .toList();
        return new DailyBars(stockNumber, stock.getStockName(), bars, summary(bars));
    }

    private StockInfoRecord requireStock(String stockNumber) {
        return market.findStock(stockNumber)
                .orElseThrow(() -> new AgentApiException(AgentError.STOCK_NOT_FOUND, stockNumber + " 不存在"));
    }

    private static BarSummary summary(List<DailyBar> bars) {
        List<DailyBar> closed = bars.stream().filter(b -> b.close() != null).toList();
        if (closed.isEmpty()) {
            return null;
        }
        DailyBar first = closed.getFirst();
        DailyBar last = closed.getLast();
        return new BarSummary(
                first.date(),
                last.date(),
                first.close(),
                last.close(),
                PortfolioService.percent(last.close().subtract(first.close()), first.close()),
                closed.stream().map(DailyBar::close).max(Comparator.naturalOrder()).orElseThrow(),
                closed.stream().map(DailyBar::close).min(Comparator.naturalOrder()).orElseThrow(),
                bars.stream().map(DailyBar::high).filter(Objects::nonNull).max(Comparator.naturalOrder()).orElse(null),
                bars.stream().map(DailyBar::low).filter(Objects::nonNull).min(Comparator.naturalOrder()).orElse(null));
    }
}
