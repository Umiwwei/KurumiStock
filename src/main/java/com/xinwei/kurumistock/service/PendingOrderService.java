package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.PendingOrderMapper;
import com.xinwei.kurumistock.mapper.TradeOrderMapper;
import com.xinwei.kurumistock.mapper.TradeRecordMapper;
import com.xinwei.kurumistock.mapper.UserAssetMapper;
import com.xinwei.kurumistock.messaging.BusinessEventRecorder;
import com.xinwei.kurumistock.model.PendingOrder;
import com.xinwei.kurumistock.model.Side;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.TransactionStatus;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Optional;

@Service
@Slf4j
public class PendingOrderService {

    @Autowired
    private PendingOrderMapper pendingOrderMapper;

    @Autowired
    private UserAssetMapper userAssetMapper;

    @Autowired
    private QuoteService quoteService;

    @Autowired
    private SettlementService settlementService;

    @Autowired
    private FundsService funds;

    @Autowired
    private PlatformTransactionManager transactionManager;

    @Autowired
    private TradeOrderMapper tradeOrderMapper;

    @Autowired
    private TradeRecordMapper tradeRecordMapper;

    /** 业务事件记录器：和成交/撤单在同一个事务里写 outbox_event（ADR 0021）。 */
    @Autowired
    private BusinessEventRecorder businessEventRecorder;

    /**
     * 校验参数后写入挂单；状态、创建时间、冻结金额由服务端决定。参数不合法时 400。
     * <p>
     * 买单在同一个事务里冻结「限价 × 数量」：可用余额不够时 422，挂单也不会留下。
     * 所以一个用户挂着的所有买单加起来不会超过他的钱，两张买单不能指望同一笔钱。
     * 卖单不冻结持仓，持仓够不够在撮合时才检查（见 docs/cases/funds-integrity.md 的边界）。
     */
    @Transactional
    public void createPendingOrder(PendingOrder pendingOrder) {
        SettlementService.requireValidOrder(pendingOrder.getStockNumber(), pendingOrder.getQuantity());
        Side side = SettlementService.parseSide(pendingOrder.getSide());
        if (pendingOrder.getLimitPrice() == null || pendingOrder.getLimitPrice().signum() <= 0) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "限价必须大于 0");
        }
        pendingOrder.setSide(side == Side.BUY ? "buy" : "sell");
        pendingOrder.setStatus("pending");
        pendingOrder.setCreateTime(LocalDateTime.now());
        // 请求体里带来的冻结金额不算数
        BigDecimal frozen = side == Side.BUY
                ? SettlementService.amount(pendingOrder.getLimitPrice(), pendingOrder.getQuantity()) : null;
        pendingOrder.setFrozenAmount(frozen);
        pendingOrderMapper.insertPendingOrder(pendingOrder);
        if (frozen != null && !funds.freeze(pendingOrder.getUserId(), frozen, pendingOrder.getStockNumber(),
                pendingOrder.getPendingOrderId())) {
            // 抛异常回滚上面的 INSERT
            throw new TradeOrderService.OrderRejectedException(
                    userAssetMapper.findByUserId(pendingOrder.getUserId()) == null
                            ? SettlementService.Result.NO_ACCOUNT : SettlementService.Result.INSUFFICIENT_BALANCE);
        }
    }

    /**
     * 用户只能把自己仍在挂单中的订单改成 cancelled。成交只能由撮合任务完成：
     * 如果允许改回 pending 或直接改成 executed，同一张挂单就可能成交两次。
     * 其他状态 400，已经成交或撤销的 409。关联的订单和成交记录同时改成 CANCELLED。
     * <p>
     * 写入放在单独的事务模板里，两种错误都在模板之外抛出：400 在写入前，409 在模板返回之后。
     * 这样不会出现「抛异常之前已经写了一半」，也不会把调用方的外层事务标记成只能回滚。
     */
    public void updatePendingOrderStatus(Integer pendingOrderId, Integer ownerId, String status) {
        if (!"cancelled".equals(status)) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "只能把挂单改为 cancelled");
        }
        Boolean cancelled = new TransactionTemplate(transactionManager).execute(tx -> {
            if (pendingOrderMapper.cancelIfPending(pendingOrderId, ownerId, LocalDateTime.now()) == 0) {
                return false;
            }
            cancelLinked(pendingOrderId);
            releaseAndRecordCancelled(pendingOrderId);
            return true;
        });
        if (!Boolean.TRUE.equals(cancelled)) {
            throw new ResponseStatusException(HttpStatus.CONFLICT, "挂单已成交或已撤销");
        }
    }

    /**
     * 删除挂单。先用带所有者和状态条件的 UPDATE 撤单，撤成功了（说明是本人仍在挂单中的）才把关联的
     * 订单和成交记录改成 CANCELLED；已成交的、别人的都不动。和撮合并发时，这条 UPDATE 会等撮合事务提交，
     * 那时挂单已经是 executed，影响 0 行。删除后关联置空，订单和成交记录本身保留。
     */
    @Transactional
    public void deletePendingOrder(Integer pendingOrderId, Integer ownerId) {
        if (pendingOrderMapper.cancelIfPending(pendingOrderId, ownerId, LocalDateTime.now()) == 1) {
            cancelLinked(pendingOrderId);
            releaseAndRecordCancelled(pendingOrderId);
        }
        pendingOrderMapper.deletePendingOrder(pendingOrderId, ownerId);
    }

    public List<PendingOrder> getPendingOrdersByUserId(Integer userId) {
        return pendingOrderMapper.findPendingOrdersByUserId(userId);
    }

    public PendingOrder getPendingOrderById(Integer pendingOrderId) {
        return pendingOrderMapper.findPendingOrderById(pendingOrderId);
    }

    public List<PendingOrder> getAllPendingOrders() {
        return pendingOrderMapper.findAllPendingOrders();
    }

    /**
     * 撮合挂单：最新价穿过限价时按最新价成交（买入：最新价 ≤ 限价；卖出：最新价 ≥ 限价）。
     * <p>
     * 每张挂单单独一个事务（已经在事务里时用保存点）。先用 {@code UPDATE … WHERE status = 'pending'} 抢占，
     * 抢不到说明已经成交或撤单，直接跳过，所以重复执行、多实例同时执行都只会成交一次。
     * 没有行情、余额或持仓不足的挂单保持 pending，下一轮再试。
     *
     * @return 本轮成交的挂单数
     */
    @Scheduled(fixedDelayString = "${app.trading.pending-orders.fill-delay-ms:10000}",
            initialDelayString = "${app.trading.pending-orders.fill-delay-ms:10000}")
    public int executePendingOrders() {
        TransactionTemplate perOrder = new TransactionTemplate(transactionManager);
        perOrder.setPropagationBehavior(TransactionDefinition.PROPAGATION_NESTED);
        int filled = 0;
        for (PendingOrder order : pendingOrderMapper.findOpenPendingOrders()) {
            try {
                if (Boolean.TRUE.equals(perOrder.execute(status -> tryFill(order, status)))) {
                    filled++;
                }
            } catch (RuntimeException e) {
                // 一张挂单出错不影响其他挂单
                log.error("挂单 {} 撮合失败", order.getPendingOrderId(), e);
            }
        }
        return filled;
    }

    private boolean tryFill(PendingOrder order, TransactionStatus status) {
        Side side = "buy".equalsIgnoreCase(order.getSide()) ? Side.BUY
                : "sell".equalsIgnoreCase(order.getSide()) ? Side.SELL : null;
        if (side == null || !isValidQuantity(order.getQuantity())
                || order.getLimitPrice() == null || order.getLimitPrice().signum() <= 0) {
            // 新挂单在下单时已经校验过；这里拦住的是历史脏数据（比如负数数量），它们永远不能成交，直接作废
            log.warn("挂单 {} 数据不合法（side={}, quantity={}, limitPrice={}），作废", order.getPendingOrderId(),
                    order.getSide(), order.getQuantity(), order.getLimitPrice());
            if (pendingOrderMapper.rejectIfPending(order.getPendingOrderId(), LocalDateTime.now()) == 1) {
                cancelLinked(order.getPendingOrderId());
                release(order);
            }
            return false;
        }
        // 先校验再取价：没有行情的股票上的脏挂单也能及时作废
        // 行情过期和没有行情一样处理：保持 pending，等下一笔行情
        Optional<QuoteService.Quote> quote = quoteService.latest(order.getStockNumber()).filter(quoteService::isFresh);
        if (quote.isEmpty()) {
            return false;
        }
        BigDecimal price = quote.get().price();
        int cmp = price.compareTo(order.getLimitPrice());
        if (side == Side.BUY ? cmp > 0 : cmp < 0) {
            return false;
        }
        LocalDateTime filledAt = LocalDateTime.now();
        if (pendingOrderMapper.markExecutedIfPending(order.getPendingOrderId(), filledAt) != 1) {
            return false;
        }
        SettlementService.Result result = settlementService.settle(
                order.getUserId(), order.getStockNumber(), side, order.getQuantity(), price,
                order.getPendingOrderId(), side == Side.BUY ? order.getFrozenAmount() : null);
        if (result != SettlementService.Result.OK) {
            // 撤销上面的抢占，挂单保持 pending
            status.setRollbackOnly();
            log.debug("挂单 {} 暂不成交：{}", order.getPendingOrderId(), result);
            return false;
        }
        // 下单时写的订单和成交记录改成实际成交价（ADR 0009：成交记录、持仓、余额用同一个价格）
        tradeOrderMapper.markFilled(order.getPendingOrderId(), price);
        tradeRecordMapper.markFilled(order.getPendingOrderId(), price, SettlementService.amount(price, order.getQuantity()), filledAt);
        // 和成交在同一个（嵌套）事务里记事件，撮合失败回滚时事件一起消失
        businessEventRecorder.recordOrderFilled(null, order.getPendingOrderId(), order.getUserId(),
                order.getStockNumber(), order.getSide(), "limit", order.getQuantity(), price);
        log.info("挂单 {} 成交：用户 {} {} {} {} @ {}（限价 {}，{}）", order.getPendingOrderId(), order.getUserId(),
                side, order.getStockNumber(), order.getQuantity(), price, order.getLimitPrice(), quote.get().source());
        return true;
    }

    private void cancelLinked(Integer pendingOrderId) {
        tradeOrderMapper.markCancelled(pendingOrderId);
        tradeRecordMapper.markCancelled(pendingOrderId);
    }

    /**
     * 撤单成功后在同一个事务里解冻并记 OrderCancelled；挂单没有关联订单（直接创建的挂单）时记录器会自己跳过。
     * 只在 {@code cancelIfPending} 影响了 1 行之后调用：那条带状态条件的 UPDATE 只有一个赢家，所以一张挂单只解冻一次。
     */
    private void releaseAndRecordCancelled(Integer pendingOrderId) {
        PendingOrder pending = pendingOrderMapper.findPendingOrderById(pendingOrderId);
        if (pending == null) {
            return;
        }
        release(pending);
        businessEventRecorder.recordOrderCancelled(null, pendingOrderId, pending.getUserId(),
                pending.getStockNumber(), pending.getSide(), "limit", pending.getQuantity(), pending.getLimitPrice());
    }

    /** 把挂单冻结的钱划回可用余额。账户已经被管理员删掉时没有东西可解冻，只记日志。 */
    private void release(PendingOrder order) {
        BigDecimal frozen = order.getFrozenAmount();
        if (frozen == null || !"buy".equalsIgnoreCase(order.getSide())) {
            return;
        }
        if (!funds.unfreeze(order.getUserId(), frozen, order.getStockNumber(), order.getPendingOrderId())) {
            if (userAssetMapper.findByUserId(order.getUserId()) != null) {
                throw new IllegalStateException("解冻失败：用户 " + order.getUserId() + "、挂单 " + order.getPendingOrderId());
            }
            log.warn("挂单 {} 撤销时用户 {} 已经没有资产账户，跳过解冻", order.getPendingOrderId(), order.getUserId());
        }
    }

    private static boolean isValidQuantity(BigDecimal quantity) {
        return quantity != null && quantity.signum() > 0 && quantity.stripTrailingZeros().scale() <= 2;
    }
}
