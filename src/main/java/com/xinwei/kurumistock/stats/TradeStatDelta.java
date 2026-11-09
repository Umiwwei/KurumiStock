package com.xinwei.kurumistock.stats;

import java.math.BigDecimal;

/**
 * 一条业务事件给 user_trade_stat 带来的增量（ADR 0021，个人交易统计）。
 * <p>
 * 计数是只增不减的累加值：下单只加 {@code placedCount}，撤单只加 {@code cancelledCount}，
 * 成交加 {@code filledCount} 并把成交量和成交额累加进去。成交量按事件里的 {@code quantity} 原样累加，
 * 成交额是 {@code quantity × price}（4 位小数：数量 2 位 × 价格 3 位）。
 *
 * @param placedCount    本次要累加的下单笔数，0 或 1
 * @param filledCount    本次要累加的成交笔数，0 或 1
 * @param cancelledCount 本次要累加的撤单笔数，0 或 1
 * @param filledQuantity 本次要累加的成交量，无成交时是 0
 * @param filledAmount   本次要累加的成交额，无成交时是 0
 */
public record TradeStatDelta(int placedCount, int filledCount, int cancelledCount,
                             BigDecimal filledQuantity, BigDecimal filledAmount) {

    private static final BigDecimal ZERO = BigDecimal.ZERO;

    /** 下单：只加下单笔数。 */
    public static TradeStatDelta placed() {
        return new TradeStatDelta(1, 0, 0, ZERO, ZERO);
    }

    /** 撤单：只加撤单笔数。 */
    public static TradeStatDelta cancelled() {
        return new TradeStatDelta(0, 0, 1, ZERO, ZERO);
    }

    /** 成交：笔数 +1，成交量按 quantity、成交额按 quantity × price 累加。 */
    public static TradeStatDelta filled(BigDecimal quantity, BigDecimal price) {
        return new TradeStatDelta(0, 1, 0, quantity, quantity.multiply(price));
    }
}
