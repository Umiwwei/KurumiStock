package com.xinwei.kurumistock.stats;

import com.xinwei.kurumistock.jooq.tables.records.UserTradeStatRecord;

import java.math.BigDecimal;
import java.time.LocalDate;

/**
 * 个人每日交易统计的一行（ADR 0021，workflow ②）。数量、金额都是累计值，不是当日净额：
 * {@code filledAmount} = 当日该股票的成交额合计，{@code filledQuantity} = 成交量合计。
 *
 * @param statDate       统计日期（按 {@code app.marketdata.zone} 换算，A 股口径）
 * @param symbol         股票代码
 * @param placedCount    当日下单笔数
 * @param filledCount    当日成交笔数
 * @param cancelledCount 当日撤单笔数
 * @param filledQuantity 当日成交量合计
 * @param filledAmount   当日成交额合计
 */
public record TradeStatDto(LocalDate statDate, String symbol, int placedCount, int filledCount, int cancelledCount,
                           BigDecimal filledQuantity, BigDecimal filledAmount) {

    public static TradeStatDto of(UserTradeStatRecord record) {
        return new TradeStatDto(record.getStatDate(), record.getSymbol(), record.getPlacedCount(),
                record.getFilledCount(), record.getCancelledCount(), record.getFilledQuantity(),
                record.getFilledAmount());
    }
}
