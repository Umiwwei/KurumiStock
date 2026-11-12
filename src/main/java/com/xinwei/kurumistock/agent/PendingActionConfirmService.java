package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.agent.AgentModels.PendingActionList;
import com.xinwei.kurumistock.agent.AgentModels.PendingActionView;
import com.xinwei.kurumistock.agent.MarketRepository.Tick;
import com.xinwei.kurumistock.jooq.tables.records.AgentPendingActionRecord;
import com.xinwei.kurumistock.jooq.tables.records.PendingOrdersRecord;
import com.xinwei.kurumistock.model.Side;
import com.xinwei.kurumistock.model.TradeRecord;
import com.xinwei.kurumistock.service.PendingOrderService;
import com.xinwei.kurumistock.service.QuoteService;
import com.xinwei.kurumistock.service.SettlementService;
import com.xinwei.kurumistock.service.TradeOrderService;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;
import tools.jackson.databind.json.JsonMapper;

import java.math.BigDecimal;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;

/**
 * 用户确认、拒绝、查看待确认记录（P4，docs/agent/p4-write-plan.md D3–D6）。
 * <p>
 * <b>抢占和执行在同一个事务里</b>：执行失败时抢占一起回滚，进程崩溃也不会留下「已确认但没执行」的记录，所以没有中间状态。
 * 业务失败回滚之后另开事务标 {@code failed}，只改仍是 pending 的记录，不会覆盖别的请求已经成交的结果。
 * 执行服务必须加入当前事务，不能用 REQUIRES_NEW 或异步。
 * <p>
 * 用户 ID 一律由调用方从 JWT 取来传入，SQL 都带这个条件。这里不用 {@code CurrentUser.requireOwned}：它放行管理员，
 * 而管理员也不能替别人确认。
 */
@Service
public class PendingActionConfirmService {

    /** D6：市价单确认时的最新价和创建时的参考价相差超过 1% 就作废。 */
    private static final BigDecimal MAX_DEVIATION = new BigDecimal("0.01");
    private static final int MAX_LIST = 50;

    private final PendingActionRepository repo;
    private final MarketRepository market;
    private final QuoteService quotes;
    private final TradeOrderService trades;
    private final PendingOrderService pendingOrders;
    private final TransactionTemplate tx;
    private final JsonMapper json;
    private final boolean enabled;

    public PendingActionConfirmService(PendingActionRepository repo, MarketRepository market, QuoteService quotes,
                                       TradeOrderService trades, PendingOrderService pendingOrders,
                                       PlatformTransactionManager transactionManager, JsonMapper json,
                                       @Value("${app.agent.writes.enabled:false}") boolean enabled) {
        this.repo = repo;
        this.market = market;
        this.quotes = quotes;
        this.trades = trades;
        this.pendingOrders = pendingOrders;
        this.tx = new TransactionTemplate(transactionManager);
        this.json = json;
        this.enabled = enabled;
    }

    /** 业务上执行不了：回滚本次的所有写入，再把记录标成 failed。 */
    private static final class ExecutionFailed extends RuntimeException {
        private final String code;

        ExecutionFailed(String code) {
            super(code, null, false, false);
            this.code = code;
        }
    }

    // ---- 确认 ----

    /**
     * 确认并执行。业务失败（余额不足、没有行情等）和市价偏差都不是请求错误，返回 200，结果看 {@code status}。
     * 请求本身不成立（不存在、已处理、已过期、哈希不符）才抛异常，这时什么都没有写。
     */
    public PendingActionView confirm(int userId, UUID id, String argsHash) {
        if (!enabled) {
            throw new AgentApiException(AgentError.AGENT_WRITES_DISABLED, null);
        }
        PendingActionView done;
        try {
            // 响应也在事务里组装：查行情或名称出错就一起回滚，不会出现「已经成交但用户看到 500」
            done = tx.execute(status -> {
                AgentPendingActionRecord claimed = repo.claim(userId, id, argsHash).orElse(null);
                return claimed == null ? null : view(execute(claimed));
            });
        } catch (ExecutionFailed failed) {
            return view(markFailed(userId, id, failed.code));
        }
        if (done == null) {
            throw whyNotClaimed(userId, id, argsHash);
        }
        return done;
    }

    /** 只改仍是 pending 的记录；影响 0 行说明别的请求已经处理了，不覆盖，返回当前的结果。 */
    AgentPendingActionRecord markFailed(int userId, UUID id, String code) {
        return tx.execute(status -> repo.markFailed(userId, id, code)
                .map(action -> {
                    repo.audit(action, "failed");
                    return action;
                })
                .or(() -> repo.find(userId, id))
                .orElse(null));
    }

    /** 抢占失败的原因。这里只读，不存在和不是本人的一样是 404。 */
    private AgentApiException whyNotClaimed(int userId, UUID id, String argsHash) {
        AgentPendingActionRecord action = repo.find(userId, id)
                .orElseThrow(() -> new AgentApiException(AgentError.PENDING_ACTION_NOT_FOUND, null));
        if (isExpired(action)) {
            return new AgentApiException(AgentError.PENDING_ACTION_EXPIRED, null);
        }
        if (!"pending".equals(action.getStatus())) {
            return new AgentApiException(AgentError.PENDING_ACTION_NOT_PENDING, null);
        }
        if (!action.getArgsHash().equals(argsHash)) {
            return new AgentApiException(AgentError.ARGS_HASH_MISMATCH, null);
        }
        // 判断的这一刻已经不符合「抢占失败」的任何原因：和别的请求竞争时才会到这里，让用户重试
        return new AgentApiException(AgentError.PENDING_ACTION_NOT_PENDING, null);
    }

    private AgentPendingActionRecord execute(AgentPendingActionRecord action) {
        int userId = action.getUserId();
        Map<String, Object> args = args(action);
        Map<String, Object> result = switch (action.getActionType()) {
            case "place_order" -> {
                if (args.containsKey("limitPrice")) {
                    yield placeLimit(action, args);
                }
                yield placeMarket(action, args);
            }
            case "cancel_order" -> cancel(userId, ((Number) args.get("pendingOrderId")).intValue());
            case "add_to_watchlist" -> {
                repo.addToWatchlist(userId, (String) args.get("stockNumber"));
                yield Map.of();
            }
            case "remove_from_watchlist" -> {
                repo.removeFromWatchlist(userId, (String) args.get("stockNumber"));
                yield Map.of();
            }
            default -> throw new IllegalStateException("未知的操作类型：" + action.getActionType());
        };
        if (result == null) {
            AgentPendingActionRecord changed = repo.markPriceChanged(userId, action.getId());
            repo.audit(changed, "price_changed");
            return changed;
        }
        AgentPendingActionRecord executed = repo.saveResult(userId, action.getId(), json.writeValueAsString(result));
        repo.audit(executed, "executed");
        return executed;
    }

    /** @return 执行结果；市价偏差超限时返回 null，这时什么都没有成交 */
    private Map<String, Object> placeMarket(AgentPendingActionRecord action, Map<String, Object> args) {
        String stock = (String) args.get("stockNumber");
        // 只取一次价：判断偏差和结算用的是同一个价格
        QuoteService.Quote quote = quotes.latest(stock).orElseThrow(() -> new ExecutionFailed(AgentError.QUOTE_NOT_FOUND.code()));
        if (deviates(quote.price(), action.getReferencePrice())) {
            return null;
        }
        try {
            TradeRecord trade = trades.fillMarketOrder(action.getUserId(), stock, quantity(args), side(args), quote,
                    action.getId().toString());
            return Map.of("price", trade.getPrice().toPlainString(), "amount", trade.getTotalValue().toPlainString());
        } catch (TradeOrderService.OrderRejectedException e) {
            throw new ExecutionFailed(code(e.result()));
        }
    }

    private Map<String, Object> placeLimit(AgentPendingActionRecord action, Map<String, Object> args) {
        try {
            int pendingOrderId = trades.handleLimitOrder(action.getUserId(), (String) args.get("stockNumber"),
                    quantity(args), side(args), new BigDecimal((String) args.get("limitPrice")), action.getId().toString());
            return Map.of("pendingOrderId", pendingOrderId);
        } catch (TradeOrderService.OrderRejectedException e) {
            // 买单下单时冻结资金，生成记录之后钱被别的单占了就会到这里
            throw new ExecutionFailed(code(e.result()));
        }
    }

    private Map<String, Object> cancel(int userId, int pendingOrderId) {
        try {
            pendingOrders.updatePendingOrderStatus(pendingOrderId, userId, "cancelled");
            return Map.of();
        } catch (ResponseStatusException e) {
            if (e.getStatusCode() == HttpStatus.CONFLICT) {
                throw new ExecutionFailed(AgentError.ORDER_NOT_FOUND.code());
            }
            throw e;
        }
    }

    /** 恰好 1% 不算超限。 */
    static boolean deviates(BigDecimal latest, BigDecimal reference) {
        return latest.subtract(reference).abs().compareTo(reference.multiply(MAX_DEVIATION)) > 0;
    }

    private static String code(SettlementService.Result result) {
        return switch (result) {
            case NO_ACCOUNT -> AgentError.ACCOUNT_NOT_FOUND.code();
            case INSUFFICIENT_BALANCE -> AgentError.INSUFFICIENT_BALANCE.code();
            case INSUFFICIENT_POSITION -> AgentError.INSUFFICIENT_POSITION.code();
            case OK -> throw new IllegalStateException();
        };
    }

    // ---- 拒绝 ----

    /** 重复拒绝返回 200；其他已处理或已过期的 409。紧急停止时也能拒绝：拒绝不会执行任何操作。 */
    public PendingActionView reject(int userId, UUID id) {
        AgentPendingActionRecord rejected = tx.execute(status -> repo.reject(userId, id)
                .map(action -> {
                    repo.audit(action, "rejected");
                    return action;
                })
                .orElse(null));
        if (rejected != null) {
            return view(rejected);
        }
        AgentPendingActionRecord action = repo.find(userId, id)
                .orElseThrow(() -> new AgentApiException(AgentError.PENDING_ACTION_NOT_FOUND, null));
        if ("rejected".equals(action.getStatus())) {
            return view(action);
        }
        throw new AgentApiException(isExpired(action)
                ? AgentError.PENDING_ACTION_EXPIRED : AgentError.PENDING_ACTION_NOT_PENDING, null);
    }

    // ---- 查看 ----

    public PendingActionView get(int userId, UUID id) {
        return view(repo.find(userId, id)
                .orElseThrow(() -> new AgentApiException(AgentError.PENDING_ACTION_NOT_FOUND, null)));
    }

    public PendingActionList list(int userId, String status, int limit) {
        List<AgentPendingActionRecord> actions = repo.list(userId, status, Math.min(limit, MAX_LIST));
        OffsetDateTime now = repo.now();
        return new PendingActionList(actions.stream().map(action -> view(action, now)).toList(), now);
    }

    /** 卡片的内容全部来自这里（D14）：参数是创建时校验过的，价格和名称是服务端当前的。 */
    private PendingActionView view(AgentPendingActionRecord action) {
        return view(action, repo.now());
    }

    private PendingActionView view(AgentPendingActionRecord action, OffsetDateTime now) {
        Map<String, Object> args = args(action);
        String stock = (String) args.get("stockNumber");
        String side = (String) args.get("side");
        BigDecimal quantity = args.containsKey("quantity") ? quantity(args) : null;
        BigDecimal limitPrice = args.containsKey("limitPrice") ? new BigDecimal((String) args.get("limitPrice")) : null;
        Integer targetOrderId = null;
        if ("cancel_order".equals(action.getActionType())) {
            targetOrderId = ((Number) args.get("pendingOrderId")).intValue();
            Optional<PendingOrdersRecord> order = repo.findOrder(action.getUserId(), targetOrderId);
            if (order.isPresent()) {
                stock = order.get().getStockNumber();
                side = order.get().getSide();
                quantity = order.get().getQuantity();
                limitPrice = order.get().getLimitPrice();
            }
        }
        String stockName = stock == null ? null : market.stockNames(List.of(stock)).get(stock);
        Tick tick = stock == null ? null : market.latestTick(stock).orElse(null);
        String orderType = !"place_order".equals(action.getActionType()) ? null : limitPrice != null ? "limit" : "market";
        BigDecimal basis = limitPrice != null ? limitPrice : tick != null ? tick.price() : action.getReferencePrice();
        BigDecimal estimate = "place_order".equals(action.getActionType()) && basis != null && quantity != null
                ? SettlementService.amount(basis, quantity) : null;
        Map<String, Object> result = action.getResult() == null ? Map.of() : parse(action.getResult().data());
        String executedPrice = (String) result.get("price");
        String executedAmount = (String) result.get("amount");
        Number createdOrder = (Number) result.get("pendingOrderId");
        return new PendingActionView(action.getId().toString(), action.getActionType(), effectiveStatus(action, now),
                stock, stockName, side, orderType, quantity, limitPrice, action.getReferencePrice(),
                tick != null ? tick.price() : null, tick != null ? tick.time() : null, estimate, targetOrderId,
                action.getArgsHash(), action.getErrorCode(),
                executedPrice != null ? new BigDecimal(executedPrice) : null,
                executedAmount != null ? new BigDecimal(executedAmount) : null,
                createdOrder != null ? createdOrder.intValue() : null,
                action.getExpiresAt(), action.getCreatedAt(), now);
    }

    /** 过期了但定时任务还没改状态的，对外也显示 expired。 */
    private static String effectiveStatus(AgentPendingActionRecord action, OffsetDateTime now) {
        return "pending".equals(action.getStatus()) && !action.getExpiresAt().isAfter(now) ? "expired" : action.getStatus();
    }

    /** 定时任务改没改状态，都算过期，错误码不随时序变化。 */
    private boolean isExpired(AgentPendingActionRecord action) {
        return "expired".equals(effectiveStatus(action, repo.now()));
    }

    private Map<String, Object> args(AgentPendingActionRecord action) {
        return parse(action.getArgs().data());
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> parse(String data) {
        return json.readValue(data, Map.class);
    }

    private static BigDecimal quantity(Map<String, Object> args) {
        return new BigDecimal((String) args.get("quantity"));
    }

    private static Side side(Map<String, Object> args) {
        return SettlementService.parseSide((String) args.get("side"));
    }
}
