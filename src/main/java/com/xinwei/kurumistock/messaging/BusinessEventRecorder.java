package com.xinwei.kurumistock.messaging;

import java.math.BigDecimal;

/**
 * 交易服务记录业务事件的入口（ADR 0021）。实现必须和下单/成交/撤单的业务写入在同一个事务里：
 * 业务回滚时事件一起消失，不会出现「订单没成交但有成交事件」。
 * <p>
 * 打开 {@code app.messaging.events.enabled} 时是 Outbox 实现（写 outbox_event），关闭时是空实现。
 * 挂单路径（撮合成交、撤单）只有 pendingOrderId，实现自己按它查 trade_orders.order_id。
 *
 * @see BusinessEvent
 */
public interface BusinessEventRecorder {

    /** 限价单创建成功（三张表都写好、关联也建立后调用）。 */
    void recordOrderPlaced(Integer orderId, Integer pendingOrderId, int userId, String symbol, String side,
                           String orderType, BigDecimal quantity, BigDecimal limitPrice);

    /** 成交：市价单立即成交，或挂单撮合成交。price 是实际成交价。 */
    void recordOrderFilled(Integer orderId, Integer pendingOrderId, int userId, String symbol, String side,
                           String orderType, BigDecimal quantity, BigDecimal price);

    /** 撤单：用户撤单或删除挂单。limitPrice 是挂单的限价。 */
    void recordOrderCancelled(Integer orderId, Integer pendingOrderId, int userId, String symbol, String side,
                              String orderType, BigDecimal quantity, BigDecimal limitPrice);
}
