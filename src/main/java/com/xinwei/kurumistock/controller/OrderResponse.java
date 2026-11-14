package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.TradeOrder;
import io.swagger.v3.oas.annotations.media.Schema;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.Locale;

/**
 * 下单接口（{@code POST /api/orders/market}、{@code /limit}）的响应：落库后的订单（{@code trade_orders} 一行）。
 * 枚举字段的取值和请求里的 {@code side} 一样用小写。
 */
@Schema(description = "下单后的订单。市价单立即成交，限价单挂出等待撮合")
public record OrderResponse(
        @Schema(description = "订单 ID（trade_orders.order_id）", requiredMode = Schema.RequiredMode.REQUIRED)
        Integer orderId,
        @Schema(description = "挂单 ID，撤单（DELETE /api/pending-orders/{id}）用；只有限价单有，市价单为 null",
                nullable = true)
        Integer pendingOrderId,
        @Schema(description = "订单类型", allowableValues = {"market", "limit"}, requiredMode = Schema.RequiredMode.REQUIRED)
        String orderType,
        @Schema(description = "方向", allowableValues = {"buy", "sell"}, requiredMode = Schema.RequiredMode.REQUIRED)
        String side,
        @Schema(description = "股票代码", requiredMode = Schema.RequiredMode.REQUIRED)
        String symbol,
        @Schema(description = "数量（股）", requiredMode = Schema.RequiredMode.REQUIRED)
        BigDecimal quantity,
        @Schema(description = "成交价：市价单是服务端取的成交价；限价单成交前为 null，撮合后才有", nullable = true)
        BigDecimal price,
        @Schema(description = "限价：只有限价单有，市价单为 null", nullable = true)
        BigDecimal limitPrice,
        @Schema(description = "状态：市价单下单即 executed；限价单下单时 pending，之后撮合成 executed 或撤成 cancelled",
                allowableValues = {"pending", "executed", "cancelled"}, requiredMode = Schema.RequiredMode.REQUIRED)
        String status,
        @Schema(description = "下单时间（服务端时间，不带时区）", requiredMode = Schema.RequiredMode.REQUIRED)
        LocalDateTime createTime) {

    static OrderResponse of(TradeOrder order, Integer pendingOrderId) {
        return new OrderResponse(order.getOrderId(), pendingOrderId,
                lower(order.getOrderType()), lower(order.getSide()), order.getSymbol(), order.getQuantity(),
                order.getPrice(), order.getLimitPrice(), lower(order.getStatus()), order.getCreateTime());
    }

    private static String lower(Enum<?> value) {
        return value.name().toLowerCase(Locale.ROOT);
    }
}
