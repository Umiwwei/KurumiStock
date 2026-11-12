package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.agent.AgentModels.Account;
import com.xinwei.kurumistock.agent.AgentModels.OpenOrder;
import com.xinwei.kurumistock.agent.AgentModels.Position;
import com.xinwei.kurumistock.agent.AgentModels.Trade;
import com.xinwei.kurumistock.agent.AgentModels.WatchlistItem;
import com.xinwei.kurumistock.agent.MarketRepository.Tick;
import com.xinwei.kurumistock.agent.PortfolioRepository.Holding;
import com.xinwei.kurumistock.jooq.tables.records.PendingOrdersRecord;
import com.xinwei.kurumistock.jooq.tables.records.TradeRecordsRecord;
import com.xinwei.kurumistock.jooq.tables.records.UserPickStockRecord;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.Comparator;
import java.util.List;
import java.util.Map;
import java.util.Objects;

/** 资金、持仓、成交、自选。市值和盈亏在这里用代码算好，不交给模型算。 */
@Service
@Transactional(readOnly = true)
public class PortfolioService {

    private final PortfolioRepository portfolio;
    private final MarketRepository market;

    public PortfolioService(PortfolioRepository portfolio, MarketRepository market) {
        this.portfolio = portfolio;
        this.market = market;
    }

    public List<Position> positions(int userId) {
        List<Holding> holdings = portfolio.openHoldings(userId);
        if (holdings.isEmpty()) {
            return List.of();
        }
        List<String> codes = holdings.stream().map(Holding::stockNumber).toList();
        Map<String, String> names = market.stockNames(codes);
        Map<String, Tick> ticks = market.latestTicks(codes);
        return holdings.stream().map(h -> position(h, names.get(h.stockNumber()), ticks.get(h.stockNumber()))).toList();
    }

    public Account account(int userId) {
        var asset = portfolio.findAsset(userId)
                .orElseThrow(() -> new AgentApiException(AgentError.ACCOUNT_NOT_FOUND, null));
        BigDecimal cash = Objects.requireNonNullElse(asset.getAccountBalance(), BigDecimal.ZERO);
        List<Position> positions = positions(userId);
        List<Position> priced = positions.stream().filter(p -> p.marketValue() != null).toList();
        BigDecimal marketValue = sum(priced.stream().map(Position::marketValue).toList());
        return new Account(
                cash,
                marketValue,
                // 总资产要算上挂单冻结的钱，否则挂一张买单总资产就少一块；cash 仍然只是可用资金
                cash.add(asset.getFrozenBalance()).add(marketValue),
                sum(priced.stream().map(Position::unrealizedPnl).toList()),
                positions.size(),
                positions.stream().filter(p -> p.marketValue() == null).map(Position::stockNumber).toList(),
                priced.stream().map(Position::priceTime).filter(Objects::nonNull)
                        .max(Comparator.naturalOrder()).orElse(null));
    }

    public List<Trade> recentTrades(int userId, int limit) {
        List<TradeRecordsRecord> trades = portfolio.recentTrades(userId, limit);
        Map<String, String> names = market.stockNames(trades.stream().map(TradeRecordsRecord::getSymbol).toList());
        return trades.stream().map(t -> new Trade(
                t.getTradeId(),
                t.getSymbol(),
                names.get(t.getSymbol()),
                lower(t.getTradeType()),
                lower(t.getOrderType()),
                t.getQuantity(),
                t.getPrice(),
                t.getTotalValue() != null ? t.getTotalValue() : multiply(t.getPrice(), t.getQuantity()),
                t.getTradeTime(),
                t.getStatus())).toList();
    }

    public List<OpenOrder> openOrders(int userId, int limit) {
        List<PendingOrdersRecord> orders = portfolio.openOrders(userId, limit);
        Map<String, String> names = market.stockNames(orders.stream().map(PendingOrdersRecord::getStockNumber).toList());
        return orders.stream().map(o -> new OpenOrder(o.getPendingOrderId(), o.getStockNumber(),
                names.get(o.getStockNumber()), lower(o.getSide()), o.getQuantity(), o.getLimitPrice(),
                o.getCreateTime())).toList();
    }

    public List<WatchlistItem> watchlist(int userId) {
        List<UserPickStockRecord> picks = portfolio.watchlist(userId);
        List<String> codes = picks.stream().map(UserPickStockRecord::getStockNumber).toList();
        Map<String, String> names = market.stockNames(codes);
        Map<String, Tick> ticks = market.latestTicks(codes);
        return picks.stream().map(p -> {
            Tick tick = ticks.get(p.getStockNumber());
            return new WatchlistItem(p.getStockNumber(), names.get(p.getStockNumber()), p.getImportanceRate(),
                    p.getPickTime(), tick != null ? tick.price() : null, tick != null ? tick.time() : null);
        }).toList();
    }

    private static Position position(Holding h, String name, Tick tick) {
        BigDecimal costValue = h.costValue().setScale(2, RoundingMode.HALF_UP);
        BigDecimal costPrice = h.costValue().divide(h.quantity(), 3, RoundingMode.HALF_UP);
        if (tick == null) {
            return new Position(h.stockNumber(), name, h.quantity(), costPrice, null, null, costValue, null, null, null);
        }
        BigDecimal marketValue = tick.price().multiply(h.quantity()).setScale(2, RoundingMode.HALF_UP);
        BigDecimal pnl = marketValue.subtract(costValue);
        return new Position(h.stockNumber(), name, h.quantity(), costPrice, tick.price(), tick.time(),
                costValue, marketValue, pnl, percent(pnl, costValue));
    }

    /** part / whole × 100，保留两位；whole 为 0 时返回 null。 */
    static BigDecimal percent(BigDecimal part, BigDecimal whole) {
        if (whole == null || whole.signum() == 0) {
            return null;
        }
        return part.multiply(BigDecimal.valueOf(100)).divide(whole, 2, RoundingMode.HALF_UP);
    }

    private static BigDecimal sum(List<BigDecimal> values) {
        return values.stream().reduce(BigDecimal.ZERO, BigDecimal::add);
    }

    private static BigDecimal multiply(BigDecimal a, BigDecimal b) {
        return a == null || b == null ? null : a.multiply(b).setScale(2, RoundingMode.HALF_UP);
    }

    private static String lower(String s) {
        return s == null ? null : s.toLowerCase();
    }
}
