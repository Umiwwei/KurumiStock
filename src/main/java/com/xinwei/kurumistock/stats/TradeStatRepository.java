package com.xinwei.kurumistock.stats;

import com.xinwei.kurumistock.jooq.tables.records.UserTradeStatRecord;
import org.jooq.DSLContext;
import org.jooq.Field;
import org.springframework.stereotype.Repository;

import java.time.LocalDate;
import java.time.OffsetDateTime;
import java.util.List;

import static com.xinwei.kurumistock.jooq.Tables.CONSUMED_EVENT;
import static com.xinwei.kurumistock.jooq.Tables.USER_TRADE_STAT;
import static org.jooq.impl.DSL.field;

/**
 * 个人交易统计的 jOOQ 仓储（V13 user_trade_stat + V10 consumed_event，ADR 0021）。
 * <p>
 * 幂等由数据库保证：统计消费组对同一个 event_id 只有一行 consumed_event（唯一键
 * {@code (consumer_group, event_id)}）；计数累加是一条 upsert 语句，不存在就插入、存在就加，
 * 并发下也不会丢更新。
 */
@Repository
public class TradeStatRepository {

    private static final Field<OffsetDateTime> NOW = field("clock_timestamp()", OffsetDateTime.class);

    private final DSLContext dsl;

    public TradeStatRepository(DSLContext dsl) {
        this.dsl = dsl;
    }

    /**
     * 统计消费组的消费幂等记录：同一个消费组 + eventId 已存在时 DO NOTHING，返回 0。
     * <p>
     * 和 {@code NotificationRepository#insertConsumed} 是同一条 SQL，但各记各的组名：
     * 去重账本是按 (consumer_group, event_id) 分的，统计组必须用自己的组名记账。
     *
     * @return 1 表示这个消费组第一次消费这个事件，0 表示重复投递
     */
    public int insertConsumed(String consumerGroup, String eventId) {
        var c = CONSUMED_EVENT;
        return dsl.insertInto(c)
                .set(c.CONSUMER_GROUP, consumerGroup)
                .set(c.EVENT_ID, eventId)
                .onConflict(c.CONSUMER_GROUP, c.EVENT_ID).doNothing()
                .execute();
    }

    /**
     * 把一次增量累加到 {@code (user_id, stat_date, symbol)} 这一行上。
     * <p>
     * 单条 {@code INSERT ... ON CONFLICT DO UPDATE}，新行按增量初始化，已有行在库内做加法，
     * 不用先读后写。
     */
    public void accumulate(int userId, LocalDate statDate, String symbol, TradeStatDelta delta) {
        var s = USER_TRADE_STAT;
        dsl.insertInto(s)
                .set(s.USER_ID, userId)
                .set(s.STAT_DATE, statDate)
                .set(s.SYMBOL, symbol)
                .set(s.PLACED_COUNT, delta.placedCount())
                .set(s.FILLED_COUNT, delta.filledCount())
                .set(s.CANCELLED_COUNT, delta.cancelledCount())
                .set(s.FILLED_QUANTITY, delta.filledQuantity())
                .set(s.FILLED_AMOUNT, delta.filledAmount())
                .set(s.UPDATED_AT, NOW)
                .onConflict(s.USER_ID, s.STAT_DATE, s.SYMBOL)
                .doUpdate()
                .set(s.PLACED_COUNT, s.PLACED_COUNT.add(delta.placedCount()))
                .set(s.FILLED_COUNT, s.FILLED_COUNT.add(delta.filledCount()))
                .set(s.CANCELLED_COUNT, s.CANCELLED_COUNT.add(delta.cancelledCount()))
                .set(s.FILLED_QUANTITY, s.FILLED_QUANTITY.add(delta.filledQuantity()))
                .set(s.FILLED_AMOUNT, s.FILLED_AMOUNT.add(delta.filledAmount()))
                .set(s.UPDATED_AT, NOW)
                .execute();
    }

    /**
     * 本人一段日期（含两端）的统计，按 stat_date 倒序、同一天按 symbol 正序；
     * 排序字段和主键前缀 {@code (user_id, stat_date)} 一致，不需要额外索引。
     */
    public List<UserTradeStatRecord> findByUser(int userId, LocalDate from, LocalDate to) {
        var s = USER_TRADE_STAT;
        return dsl.selectFrom(s)
                .where(s.USER_ID.eq(userId))
                .and(s.STAT_DATE.between(from, to))
                .orderBy(s.STAT_DATE.desc(), s.SYMBOL.asc())
                .fetch();
    }
}
