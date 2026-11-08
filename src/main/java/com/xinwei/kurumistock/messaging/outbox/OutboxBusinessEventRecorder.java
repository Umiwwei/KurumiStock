package com.xinwei.kurumistock.messaging.outbox;

import com.xinwei.kurumistock.config.TracePropagation;
import com.xinwei.kurumistock.jooq.Tables;
import com.xinwei.kurumistock.messaging.BusinessEvent;
import com.xinwei.kurumistock.messaging.BusinessEventRecorder;
import org.jooq.DSLContext;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import tools.jackson.databind.json.JsonMapper;

import java.math.BigDecimal;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;

import static com.xinwei.kurumistock.jooq.Tables.TRADE_ORDERS;

/**
 * 业务事件落库实现（ADR 0021）：在调用方的事务里往 outbox_event 写一行。
 * <p>
 * 调用方是交易服务，它们本来就在 {@code @Transactional} 里，所以事件和订单/成交/撤单一起提交、一起回滚。
 * eventId 是确定性的（{@code order:{orderId}:placed|filled|cancelled}），重复记录被主键挡住。
 * 挂单路径只传 pendingOrderId，这里按它查 trade_orders.order_id 补出订单 ID。
 */
public class OutboxBusinessEventRecorder implements BusinessEventRecorder {

    private static final Logger log = LoggerFactory.getLogger(OutboxBusinessEventRecorder.class);
    private static final int SCHEMA_VERSION = 1;

    private final OutboxRepository repository;
    private final JsonMapper json;
    private final String topic;
    private final DSLContext dsl;
    private final TracePropagation tracePropagation;

    public OutboxBusinessEventRecorder(OutboxRepository repository, JsonMapper json, String topic, DSLContext dsl,
                                       TracePropagation tracePropagation) {
        this.repository = repository;
        this.json = json;
        this.topic = topic;
        this.dsl = dsl;
        this.tracePropagation = tracePropagation;
    }

    @Override
    public void recordOrderPlaced(Integer orderId, Integer pendingOrderId, int userId, String symbol, String side,
                                  String orderType, BigDecimal quantity, BigDecimal limitPrice) {
        record(BusinessEvent.ORDER_PLACED, "placed", orderId, pendingOrderId, userId, symbol, side, orderType,
                quantity, null, limitPrice);
    }

    @Override
    public void recordOrderFilled(Integer orderId, Integer pendingOrderId, int userId, String symbol, String side,
                                  String orderType, BigDecimal quantity, BigDecimal price) {
        record(BusinessEvent.ORDER_FILLED, "filled", orderId, pendingOrderId, userId, symbol, side, orderType,
                quantity, price, null);
    }

    @Override
    public void recordOrderCancelled(Integer orderId, Integer pendingOrderId, int userId, String symbol, String side,
                                     String orderType, BigDecimal quantity, BigDecimal limitPrice) {
        record(BusinessEvent.ORDER_CANCELLED, "cancelled", orderId, pendingOrderId, userId, symbol, side, orderType,
                quantity, null, limitPrice);
    }

    /**
     * @param action placed / filled / cancelled，决定 eventId 的后缀
     * @param price  成交价（只有成交事件有）；与 limitPrice 二选一
     */
    private void record(String eventType, String action, Integer orderId, Integer pendingOrderId, int userId,
                        String symbol, String side, String orderType, BigDecimal quantity, BigDecimal price,
                        BigDecimal limitPrice) {
        Integer resolvedOrderId = orderId != null ? orderId : findOrderIdByPendingOrderId(pendingOrderId);
        if (resolvedOrderId == null) {
            // 没有关联订单（例如直接 POST /api/pending-orders 创建的挂单）就没有订单事件可发
            log.warn("记录 {} 事件失败：没有找到挂单 {} 关联的订单", eventType, pendingOrderId);
            return;
        }
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("orderId", resolvedOrderId);
        payload.put("pendingOrderId", pendingOrderId);
        payload.put("userId", userId);
        payload.put("symbol", symbol);
        payload.put("side", side == null ? null : side.toLowerCase(Locale.ROOT));
        payload.put("orderType", orderType == null ? null : orderType.toLowerCase(Locale.ROOT));
        payload.put("quantity", quantity);
        if (price != null) {
            payload.put("price", price);
        } else {
            payload.put("limitPrice", limitPrice);
        }
        BusinessEvent event = new BusinessEvent(
                BusinessEvent.orderEventId(resolvedOrderId, action),
                eventType,
                BusinessEvent.AGGREGATE_TYPE_ORDER,
                String.valueOf(resolvedOrderId),
                Instant.now(),
                SCHEMA_VERSION,
                payload);
        // 记录事件时抓当前上下文（HTTP 请求线程里就是这次请求的 span），发布器再把它带进 RocketMQ 用户属性
        int inserted = repository.insert(event, topic, json.writeValueAsString(event),
                tracePropagation.currentTraceParent());
        if (inserted == 0) {
            log.debug("事件 {} 已存在，跳过重复记录", event.eventId());
        } else {
            log.debug("记录业务事件 {}（{}）", event.eventId(), eventType);
        }
    }

    /** 挂单路径（撮合成交、撤单）只有挂单 ID，按唯一键查下单时写的订单。查不到返回 null。 */
    private Integer findOrderIdByPendingOrderId(Integer pendingOrderId) {
        if (pendingOrderId == null) {
            return null;
        }
        return dsl.select(Tables.TRADE_ORDERS.ORDER_ID)
                .from(TRADE_ORDERS)
                .where(TRADE_ORDERS.PENDING_ORDER_ID.eq(pendingOrderId))
                .limit(1)
                .fetchOne(TRADE_ORDERS.ORDER_ID);
    }
}
