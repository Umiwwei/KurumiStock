package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.agent.AgentModels.CancelOrderRequest;
import com.xinwei.kurumistock.agent.AgentModels.PendingActionCreated;
import com.xinwei.kurumistock.agent.AgentModels.PlaceOrderRequest;
import com.xinwei.kurumistock.agent.AgentModels.WatchlistActionRequest;
import com.xinwei.kurumistock.jooq.tables.records.AgentPendingActionRecord;
import com.xinwei.kurumistock.jooq.tables.records.UserAssetsRecord;
import com.xinwei.kurumistock.service.QuoteService;
import com.xinwei.kurumistock.service.SettlementService;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.databind.json.JsonMapper;

import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Duration;
import java.util.HexFormat;
import java.util.Map;
import java.util.Objects;
import java.util.TreeMap;
import java.util.function.Supplier;

/**
 * 生成待确认记录（P4，docs/agent/p4-write-plan.md）。这里<b>只写待确认表和审计表，不碰任何业务表</b>：
 * 确认和执行只能由用户在前端发起（D3），Agent 内部接口上没有确认入口。
 * <p>
 * 校验不通过就不生成记录（D6），这些校验只是提前告知，真正的余额和持仓判断是结算时的条件更新。
 * 价格只来自服务端，请求里传不进来（ADR 0009）。用户 ID 一律由调用方从 JWT 取来传入。
 */
@Service
public class PendingActionService {

    /** D9：每人同时有效的条数上限。 */
    public static final int MAX_ACTIVE = 5;
    /** D1：下单、挂单、撤单 60 秒，自选 10 分钟。 */
    static final Duration TRADE_TTL = Duration.ofSeconds(60);
    static final Duration WATCHLIST_TTL = Duration.ofMinutes(10);

    /** 创建请求的追溯信息，由 Agent 代码放在请求头里，模型指定不了。 */
    public record Origin(String idempotencyKey, String conversationId, String promptRef) {
    }

    private final PendingActionRepository repo;
    private final MarketRepository market;
    private final PortfolioRepository portfolio;
    private final QuoteService quotes;
    private final JsonMapper json;
    private final boolean enabled;

    public PendingActionService(PendingActionRepository repo, MarketRepository market, PortfolioRepository portfolio,
                                QuoteService quotes, JsonMapper json,
                                @Value("${app.agent.writes.enabled:false}") boolean enabled) {
        this.repo = repo;
        this.market = market;
        this.portfolio = portfolio;
        this.quotes = quotes;
        this.json = json;
        this.enabled = enabled;
    }

    @Transactional
    public PendingActionCreated placeOrder(int userId, Origin origin, PlaceOrderRequest request) {
        BigDecimal quantity = request.quantity();
        BigDecimal limitPrice = request.limitPrice();
        Map<String, Object> args = new TreeMap<>();
        args.put("stockNumber", request.stockNumber());
        args.put("side", request.side());
        args.put("quantity", plain(quantity));
        if (limitPrice != null) {
            args.put("limitPrice", plain(limitPrice));
        }
        return create(userId, origin, "place_order", args, TRADE_TTL, () -> {
            requireStock(request.stockNumber());
            // 市价单用服务端最新价预估，并记下来，确认时算偏差；限价单按限价预估，由撮合决定成交
            BigDecimal reference = limitPrice != null ? null : quotes.latest(request.stockNumber())
                    .orElseThrow(() -> new AgentApiException(AgentError.QUOTE_NOT_FOUND, null))
                    .price();
            BigDecimal price = limitPrice != null ? limitPrice : reference;
            requireFunds(userId, request.stockNumber(), request.side(), quantity, price);
            return reference;
        });
    }

    @Transactional
    public PendingActionCreated cancelOrder(int userId, Origin origin, CancelOrderRequest request) {
        return create(userId, origin, "cancel_order", Map.of("pendingOrderId", request.pendingOrderId()), TRADE_TTL, () -> {
            if (!repo.isOpenOrder(userId, request.pendingOrderId())) {
                throw new AgentApiException(AgentError.ORDER_NOT_FOUND, null);
            }
            return null;
        });
    }

    @Transactional
    public PendingActionCreated addToWatchlist(int userId, Origin origin, WatchlistActionRequest request) {
        String stock = request.stockNumber();
        return create(userId, origin, "add_to_watchlist", Map.of("stockNumber", stock), WATCHLIST_TTL, () -> {
            requireStock(stock);
            if (repo.inWatchlist(userId, stock)) {
                throw new AgentApiException(AgentError.ALREADY_IN_WATCHLIST, null);
            }
            return null;
        });
    }

    @Transactional
    public PendingActionCreated removeFromWatchlist(int userId, Origin origin, WatchlistActionRequest request) {
        String stock = request.stockNumber();
        return create(userId, origin, "remove_from_watchlist", Map.of("stockNumber", stock), WATCHLIST_TTL, () -> {
            // 不查股票是否存在：自选里可能有基础信息已经缺失的旧代码，也应该能删
            if (!repo.inWatchlist(userId, stock)) {
                throw new AgentApiException(AgentError.NOT_IN_WATCHLIST, null);
            }
            return null;
        });
    }

    /**
     * 幂等键的语义同记忆写入：同一个人同一个键重放同样的参数，返回第一次生成的记录（不管它现在是什么状态），不再校验；
     * 同一个键配不同参数拒绝。校验不通过的请求不留记录，也就不占键。
     *
     * @param validate 通过时返回 reference_price，不通过时抛异常
     */
    private PendingActionCreated create(int userId, Origin origin, String actionType, Map<String, Object> args,
                                        Duration ttl, Supplier<BigDecimal> validate) {
        if (!enabled) {
            throw new AgentApiException(AgentError.AGENT_WRITES_DISABLED, null);
        }
        String canonical = json.writeValueAsString(new TreeMap<>(args));
        String argsHash = sha256(actionType + "\n" + canonical);

        repo.lockUser(userId);
        var existing = repo.findByKey(userId, origin.idempotencyKey());
        if (existing.isPresent()) {
            if (!existing.get().getArgsHash().equals(argsHash)) {
                throw new AgentApiException(AgentError.IDEMPOTENCY_KEY_REUSED, null);
            }
            return created(existing.get());
        }

        BigDecimal referencePrice = validate.get();
        if (repo.countActive(userId) >= MAX_ACTIVE) {
            throw new AgentApiException(AgentError.TOO_MANY_PENDING_ACTIONS, null);
        }
        AgentPendingActionRecord action = repo.insert(userId, actionType, canonical, argsHash, referencePrice,
                origin.idempotencyKey(), origin.conversationId(), origin.promptRef(), ttl);
        repo.audit(action, "created");
        return created(action);
    }

    private void requireStock(String stockNumber) {
        if (market.findStock(stockNumber).isEmpty()) {
            throw new AgentApiException(AgentError.STOCK_NOT_FOUND, null);
        }
    }

    /** 比交易页严（D6）：限价单也要过这一关，防止助手挂出一张永远成交不了的单。 */
    private void requireFunds(int userId, String stockNumber, String side, BigDecimal quantity, BigDecimal price) {
        UserAssetsRecord asset = portfolio.findAsset(userId)
                .orElseThrow(() -> new AgentApiException(AgentError.ACCOUNT_NOT_FOUND, null));
        if ("buy".equals(side)) {
            BigDecimal cash = Objects.requireNonNullElse(asset.getAccountBalance(), BigDecimal.ZERO);
            if (SettlementService.amount(price, quantity).compareTo(cash) > 0) {
                throw new AgentApiException(AgentError.INSUFFICIENT_BALANCE, null);
            }
            return;
        }
        BigDecimal held = portfolio.openHoldings(userId).stream()
                .filter(h -> h.stockNumber().equals(stockNumber))
                .map(PortfolioRepository.Holding::quantity)
                .findFirst().orElse(BigDecimal.ZERO);
        if (quantity.compareTo(held) > 0) {
            throw new AgentApiException(AgentError.INSUFFICIENT_POSITION, null);
        }
    }

    private static PendingActionCreated created(AgentPendingActionRecord action) {
        return new PendingActionCreated(action.getId().toString(), action.getActionType(), action.getStatus(),
                action.getExpiresAt());
    }

    /** 100 和 100.00 是同一个参数，规范化之后哈希才一致。 */
    private static String plain(BigDecimal value) {
        return value.stripTrailingZeros().toPlainString();
    }

    private static String sha256(String text) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(digest);
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}
