package com.xinwei.kurumistock.marketdata;

import java.math.BigDecimal;
import java.time.Duration;
import java.time.Instant;
import java.util.regex.Pattern;

/**
 * 一笔成交，与数据源无关。各数据源（回放文件、实时接口）都转换成它再写入 market_tick。
 *
 * @param side 主动方：{@code "B"} 买、{@code "S"} 卖，未知为 null
 */
public record Tick(String symbol, Instant ts, long seq, BigDecimal price, BigDecimal size, String side) {

    /** 与 market_tick 列定义一致：VARCHAR(32)、NUMERIC(20,8)、NUMERIC(24,8)。 */
    static final int MAX_SYMBOL_LENGTH = 32;
    static final int MAX_SCALE = 8;
    private static final Pattern SYMBOL = Pattern.compile("[A-Za-z0-9._:/-]+");

    public Tick {
        if (symbol == null || symbol.isEmpty() || symbol.length() > MAX_SYMBOL_LENGTH || !SYMBOL.matcher(symbol).matches()) {
            throw new IllegalArgumentException("symbol 必须是 1～32 位字母、数字或 ._:/-：" + symbol);
        }
        if (ts == null) {
            throw new IllegalArgumentException("ts 不能为空");
        }
        if (price == null || price.signum() <= 0 || price.stripTrailingZeros().scale() > MAX_SCALE) {
            throw new IllegalArgumentException("price 必须大于 0，且最多 8 位小数：" + price);
        }
        if (size == null || size.signum() <= 0 || size.stripTrailingZeros().scale() > MAX_SCALE) {
            throw new IllegalArgumentException("size 必须大于 0，且最多 8 位小数：" + size);
        }
        if (side != null && !side.equals("B") && !side.equals("S")) {
            throw new IllegalArgumentException("side 只能是 B、S 或空：" + side);
        }
    }

    public Tick withTs(Instant newTs) {
        return new Tick(symbol, newTs, seq, price, size, side);
    }

    public Tick shiftedBy(Duration offset) {
        return offset.isZero() ? this : withTs(ts.plus(offset));
    }
}
