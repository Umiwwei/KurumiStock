package com.xinwei.kurumistock.messaging;

import java.math.BigDecimal;

/**
 * {@code app.messaging.events.enabled=false} 时的记录器：什么也不做。默认关闭，本地开发和测试不需要中间件。
 */
public class NoopBusinessEventRecorder implements BusinessEventRecorder {

    @Override
    public void recordOrderPlaced(Integer orderId, Integer pendingOrderId, int userId, String symbol, String side,
                                  String orderType, BigDecimal quantity, BigDecimal limitPrice) {
    }

    @Override
    public void recordOrderFilled(Integer orderId, Integer pendingOrderId, int userId, String symbol, String side,
                                  String orderType, BigDecimal quantity, BigDecimal price) {
    }

    @Override
    public void recordOrderCancelled(Integer orderId, Integer pendingOrderId, int userId, String symbol, String side,
                                     String orderType, BigDecimal quantity, BigDecimal limitPrice) {
    }
}
