package com.xinwei.kurumistock.marketdata.stream;

import com.fasterxml.jackson.annotation.JsonFormat;
import com.xinwei.kurumistock.marketdata.Tick;
import java.math.BigDecimal;
import java.time.Instant;

/** 最新报价快照；不是每笔成交的可靠投递，重连从当前快照恢复。 */
public record QuoteUpdate(String symbol, Instant ts, @JsonFormat(shape = JsonFormat.Shape.STRING) long seq, BigDecimal price, BigDecimal size) {
    public static QuoteUpdate of(Tick tick) {
        return new QuoteUpdate(tick.symbol(), tick.ts(), tick.seq(), tick.price(), tick.size());
    }

    public boolean newerThan(QuoteUpdate other) {
        return other == null || ts.isAfter(other.ts()) || (ts.equals(other.ts()) && seq > other.seq());
    }
}
