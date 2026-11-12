package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.TradeOrderMapper;
import com.xinwei.kurumistock.mapper.TradeRecordMapper;
import com.xinwei.kurumistock.messaging.BusinessEventRecorder;
import com.xinwei.kurumistock.model.*;
import com.xinwei.kurumistock.web.ApiError;
import com.xinwei.kurumistock.web.ApiException;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.Date;
import java.util.List;

@Service
@Slf4j
public class TradeOrderService {

    @Autowired
    private TradeOrderMapper tradeOrderMapper;

    @Autowired
    private TradeRecordService tradeRecordService;

    @Autowired
    private TradeRecordMapper tradeRecordMapper;

    @Autowired
    private PendingOrderService pendingOrderService;

    @Autowired
    private QuoteService quoteService;

    @Autowired
    private SettlementService settlementService;

    /** 业务事件记录器：和下单/成交在同一个事务里写 outbox_event（ADR 0021）。 */
    @Autowired
    private BusinessEventRecorder businessEventRecorder;

    /** 结算被拒绝。对交易页还是 422 加原因；待确认操作按 {@link #result()} 记错误码。 */
    public static class OrderRejectedException extends ResponseStatusException {
        private final SettlementService.Result result;

        public OrderRejectedException(SettlementService.Result result) {
            super(HttpStatus.UNPROCESSABLE_CONTENT, switch (result) {
                case NO_ACCOUNT -> "没有资产账户";
                case INSUFFICIENT_BALANCE -> "余额不足";
                case INSUFFICIENT_POSITION -> "持仓不足";
                case OK -> throw new IllegalArgumentException();
            });
            this.result = result;
        }

        public SettlementService.Result result() {
            return result;
        }
    }

    /** 市价单成交的结果：落库后的订单（状态已是 EXECUTED，带创建时间）和对应的成交记录。 */
    public record MarketFill(TradeOrder order, TradeRecord record) {
    }

    /** 限价单挂出的结果：落库后的订单（状态 PENDING，带创建时间）和对应的挂单 ID（撤单用）。 */
    public record LimitPlaced(TradeOrder order, int pendingOrderId) {
    }

    /**
     * 市价单：按服务端取到的最新价立即成交（{@link QuoteService}），不接受客户端传来的价格。
     * 没有行情或行情已过期时 409；余额、持仓不足或没有资产账户时 422，此时不写入任何数据。
     *
     * @return 成交记录，价格就是结算用的成交价
     */
    @Transactional
    public TradeRecord handleMarketOrder(Integer userId, String symbol, BigDecimal quantity, Side side) {
        return placeMarketOrder(userId, symbol, quantity, side).record();
    }

    /** 同 {@link #handleMarketOrder}，另外把落库后的订单一起返回（交易页接口响应里要订单号）。 */
    @Transactional
    public MarketFill placeMarketOrder(Integer userId, String symbol, BigDecimal quantity, Side side) {
        SettlementService.requireValidOrder(symbol, quantity);
        QuoteService.Quote quote = quoteService.latest(symbol)
                .orElseThrow(() -> new ApiException(ApiError.QUOTE_UNAVAILABLE, "这只股票暂无行情，不能按市价成交"));
        return fillMarket(userId, symbol, quantity, side, quote, null);
    }

    /**
     * 按给定的价格立即成交。助手的待确认操作用它：判断市价偏差和结算要用同一个价格，所以由调用方取价
     * （docs/agent/p4-write-plan.md D6）。
     *
     * @param idempotencyKey 写进 trade_orders，同一个用户同一个键只能有一笔（D5）；交易页下的单为空
     * @throws OrderRejectedException 余额、持仓不足或没有资产账户，此时不写入任何数据
     */
    @Transactional
    public TradeRecord fillMarketOrder(Integer userId, String symbol, BigDecimal quantity, Side side,
                                       QuoteService.Quote quote, String idempotencyKey) {
        return fillMarket(userId, symbol, quantity, side, quote, idempotencyKey).record();
    }

    private MarketFill fillMarket(Integer userId, String symbol, BigDecimal quantity, Side side,
                                  QuoteService.Quote quote, String idempotencyKey) {
        SettlementService.requireValidOrder(symbol, quantity);
        // 放在这里而不是 handleMarketOrder：助手确认的市价单也走这个方法
        if (!quoteService.isFresh(quote)) {
            throw new ApiException(ApiError.QUOTE_STALE, "行情已过期，不能按市价成交");
        }
        BigDecimal price = quote.price();

        SettlementService.Result result = settlementService.settle(userId, symbol, side, quantity, price);
        if (result != SettlementService.Result.OK) {
            throw new OrderRejectedException(result);
        }

        TradeOrder order = createMarketOrder(userId, symbol, quantity, side, price);
        order.setIdempotencyKey(idempotencyKey);
        // insert 返回的是影响行数，订单 ID 由 useGeneratedKeys 回填到 order 上
        tradeOrderMapper.insert(order);
        executeMarketOrder(order.getOrderId());

        // 创建交易记录
        TradeRecord tradeRecord = new TradeRecord();
        tradeRecord.setUserId(userId);
        tradeRecord.setSymbol(symbol);
        tradeRecord.setQuantity(quantity);
        tradeRecord.setPrice(price);
        tradeRecord.setTotalValue(SettlementService.amount(price, quantity));
        tradeRecord.setTradeType(side == Side.BUY ? "buy" : "sell");
        tradeRecord.setOrderType("market");

        // 将 LocalDateTime 转换为 Date
        LocalDateTime now = LocalDateTime.now();
        tradeRecord.setTradeTime(Date.from(now.atZone(ZoneId.systemDefault()).toInstant()));

        tradeRecord.setStatus("EXECUTED");

        tradeRecordService.createTradeRecord(tradeRecord);

        // 市价单立即成交，只记成交事件；不记 OrderPlaced，避免消费者看到一张不存在的中间态订单
        businessEventRecorder.recordOrderFilled(order.getOrderId(), null, userId, symbol,
                side == Side.BUY ? "buy" : "sell", "market", quantity, price);
        log.info("市价单成交：用户 {} {} {} {} @ {}（{}）", userId, side, symbol, quantity, price, quote.source());
        return new MarketFill(tradeOrderMapper.findByOrderId(order.getOrderId()), tradeRecord);
    }

    /**
     * 限价单：只记录挂单，由 {@link PendingOrderService#executePendingOrders()} 按服务端最新价撮合。
     * 下单时不取价，也不接受客户端传来的当前价。买单按限价冻结资金，可用余额不够时 422（{@link OrderRejectedException}）。
     * 同时写一条 PENDING 的订单和成交记录，
     * 都关联到这张挂单；成交后改成实际成交价和 EXECUTED，撤单后改成 CANCELLED。
     */
    @Transactional
    public void handleLimitOrder(Integer userId, String symbol, BigDecimal quantity, Side side, BigDecimal limitPrice) {
        handleLimitOrder(userId, symbol, quantity, side, limitPrice, null);
    }

    /**
     * @param idempotencyKey 写进 trade_orders，同一个用户同一个键只能有一笔（D5）；交易页下的单为空
     * @return 挂单 ID
     */
    @Transactional
    public int handleLimitOrder(Integer userId, String symbol, BigDecimal quantity, Side side, BigDecimal limitPrice,
                                String idempotencyKey) {
        return placeLimitOrder(userId, symbol, quantity, side, limitPrice, idempotencyKey).pendingOrderId();
    }

    /** 同 {@link #handleLimitOrder}，另外把落库后的订单一起返回（交易页接口响应里要订单号）。 */
    @Transactional
    public LimitPlaced placeLimitOrder(Integer userId, String symbol, BigDecimal quantity, Side side,
                                       BigDecimal limitPrice, String idempotencyKey) {
        // 创建挂单记录（含参数校验），写入 pending_orders 表
        PendingOrder pendingOrder = new PendingOrder();
        pendingOrder.setUserId(userId);
        pendingOrder.setStockNumber(symbol);
        pendingOrder.setSide(side == Side.BUY ? "buy" : "sell");
        pendingOrder.setQuantity(quantity);
        pendingOrder.setLimitPrice(limitPrice);
        pendingOrderService.createPendingOrder(pendingOrder);

        TradeOrder order = createLimitOrder(userId, symbol, quantity, side, limitPrice);
        order.setIdempotencyKey(idempotencyKey);
        tradeOrderMapper.insert(order);

        // 创建交易记录
        TradeRecord tradeRecord = new TradeRecord();
        tradeRecord.setUserId(userId);
        tradeRecord.setSymbol(symbol);
        tradeRecord.setQuantity(quantity);
        tradeRecord.setPrice(limitPrice);
        tradeRecord.setTotalValue(SettlementService.amount(limitPrice, quantity));
        tradeRecord.setTradeType(side == Side.BUY ? "buy" : "sell");
        tradeRecord.setOrderType("limit");

        // 将 LocalDateTime 转换为 Date
        LocalDateTime now = LocalDateTime.now();
        tradeRecord.setTradeTime(Date.from(now.atZone(ZoneId.systemDefault()).toInstant()));

        tradeRecord.setStatus("PENDING");

        // 调用 tradeRecordService 创建交易记录
        tradeRecordService.createTradeRecord(tradeRecord);

        // 订单和成交记录都记下对应的挂单，撮合成交或撤单时由 PendingOrderService 同步状态和成交价
        // 依赖三条 insert 都回填了主键。订单或成交记录的主键没回填时 UPDATE 影响 0 行；挂单的主键没回填时
        // UPDATE 仍然影响 1 行，但写进去的是 NULL。两种情况关联都会悄悄丢失，所以都直接报错
        if (pendingOrder.getPendingOrderId() == null
                || tradeOrderMapper.linkPendingOrder(order.getOrderId(), pendingOrder.getPendingOrderId()) != 1
                || tradeRecordMapper.linkPendingOrder(tradeRecord.getTradeId(), pendingOrder.getPendingOrderId()) != 1) {
            throw new IllegalStateException("限价单关联挂单失败：订单 " + order.getOrderId()
                    + "、成交记录 " + tradeRecord.getTradeId() + "、挂单 " + pendingOrder.getPendingOrderId());
        }
        // 三张表和关联都写好了才记下单事件：消费者看到 OrderPlaced 时订单确实存在
        businessEventRecorder.recordOrderPlaced(order.getOrderId(), pendingOrder.getPendingOrderId(), userId, symbol,
                side == Side.BUY ? "buy" : "sell", "limit", quantity, limitPrice);
        return new LimitPlaced(tradeOrderMapper.findByOrderId(order.getOrderId()), pendingOrder.getPendingOrderId());
    }

    private TradeOrder createMarketOrder(Integer userId, String symbol, BigDecimal quantity, Side side, BigDecimal price) {
        TradeOrder order = new TradeOrder();
        order.setUserId(userId);
        order.setSymbol(symbol);
        order.setOrderType(OrderType.MARKET);
        order.setSide(side);
        order.setQuantity(quantity);
        order.setStatus(OrderStatus.PENDING);
        order.setPrice(price);
        order.setLimitPrice(null);
        return order;
    }

    private TradeOrder createLimitOrder(Integer userId, String symbol, BigDecimal quantity, Side side, BigDecimal limitPrice) {
        TradeOrder order = new TradeOrder();
        order.setUserId(userId);
        order.setSymbol(symbol);
        order.setOrderType(OrderType.LIMIT);
        order.setSide(side);
        order.setQuantity(quantity);
        // 成交价在撮合时才确定
        order.setPrice(null);
        order.setStatus(OrderStatus.PENDING);
        order.setLimitPrice(limitPrice);
        return order;
    }

    public List<TradeOrder> getPendingOrdersByUserId(Integer userId) {
        return tradeOrderMapper.findPendingOrdersByUserId(userId);
    }

    public void executeMarketOrder(Integer orderId) {
        tradeOrderMapper.updateStatus(orderId, OrderStatus.EXECUTED.toString());
    }
}