package com.xinwei.kurumistock.messaging.outbox;

import com.xinwei.kurumistock.jooq.tables.records.OutboxEventRecord;
import com.xinwei.kurumistock.messaging.BusinessEvent;
import org.jooq.DSLContext;
import org.jooq.Field;
import org.jooq.JSONB;
import org.jooq.impl.DSL;
import org.springframework.stereotype.Repository;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.List;

import static com.xinwei.kurumistock.jooq.Tables.OUTBOX_EVENT;
import static org.jooq.impl.DSL.field;
import static org.jooq.impl.DSL.inline;

/**
 * outbox_event（V10，ADR 0021）的 jOOQ 仓储。
 * <p>
 * 写入和业务数据在同一个事务里（由调用方的 {@code @Transactional} 保证）；发布器用 FOR UPDATE SKIP LOCKED
 * 多实例抢占同一批待发送行，不会重复发送同一行（发送成功但标记前崩溃的重发由消费者幂等兜住）。
 * <p>
 * 退避用数据库时钟，不依赖应用实例的时钟；退避时间 = 2^attempts 秒，上限 5 分钟。
 */
@Repository
public class OutboxRepository {

    /** 指数退避的上限：2^attempts 秒最多 300 秒。 */
    static final int MAX_BACKOFF_SECONDS = 300;

    private static final Field<OffsetDateTime> NOW = field("clock_timestamp()", OffsetDateTime.class);

    private final DSLContext dsl;

    public OutboxRepository(DSLContext dsl) {
        this.dsl = dsl;
    }

    /**
     * 写入一条待发布事件。eventId 已存在时什么都不做（主键冲突被 DO NOTHING 吃掉），返回 0。
     *
     * @param payloadJson 整个事件的 JSON，发布器按它投递
     * @param traceParent 记录事件时当前 trace 的 traceparent，可为 null（历史行或没有 tracing 时）
     * @return 1 表示新写入，0 表示重复事件
     */
    public int insert(BusinessEvent event, String topic, String payloadJson, String traceParent) {
        var o = OUTBOX_EVENT;
        return dsl.insertInto(o)
                .set(o.EVENT_ID, event.eventId())
                .set(o.EVENT_TYPE, event.eventType())
                .set(o.AGGREGATE_TYPE, event.aggregateType())
                .set(o.AGGREGATE_ID, event.aggregateId())
                .set(o.TOPIC, topic)
                .set(o.PAYLOAD, JSONB.jsonb(payloadJson))
                .set(o.TRACE_PARENT, traceParent)
                .set(o.STATUS, "pending")
                .onConflict(o.EVENT_ID).doNothing()
                .execute();
    }

    /**
     * 抢占一批到期的待发送事件：{@code status = 'pending' AND next_attempt_at <= now()}，
     * 按创建时间、event_id 排序，LIMIT 后加 FOR UPDATE SKIP LOCKED，多个发布器实例不会抢到同一行。
     *
     * <p>抢到的行会把 {@code next_attempt_at} 推到 now() + {@code lease}，作为「已认领」租约：发布器随后在
     * <b>事务之外</b>投递，其他实例和下一轮在租约内都不会再抢到这些行，避免把 broker 的远程调用放进数据库事务。
     * 如果进程在标记结果前崩溃，租约到期后会被重新抢到并重发，重复由消费者幂等兜住。
     *
     * <p>必须在事务里调用；事务只包住 SELECT 和这次 UPDATE，不包网络调用。
     */
    public List<OutboxEventRecord> claimBatch(int limit, Duration lease, int maxAttempts) {
        var o = OUTBOX_EVENT;
        List<OutboxEventRecord> batch = dsl.selectFrom(o)
                .where(o.STATUS.eq(inline("pending"))
                        .and(o.NEXT_ATTEMPT_AT.le(NOW))
                        .and(o.ATTEMPTS.lt(maxAttempts)))
                .orderBy(o.CREATED_AT, o.EVENT_ID)
                .limit(limit)
                .forUpdate()
                .skipLocked()
                .fetch();
        if (batch.isEmpty()) {
            return batch;
        }
        List<String> ids = batch.stream().map(OutboxEventRecord::getEventId).toList();
        dsl.update(o)
                .set(o.NEXT_ATTEMPT_AT, field("clock_timestamp() + make_interval(secs => {0})",
                        OffsetDateTime.class, inline(lease.toSeconds())))
                .where(o.EVENT_ID.in(ids))
                .execute();
        return batch;
    }

    /** broker 确认后标记已发布；published_at 只在第一次标记时写。 */
    public int markPublished(String eventId) {
        var o = OUTBOX_EVENT;
        return dsl.update(o)
                .set(o.STATUS, "published")
                .set(o.PUBLISHED_AT, DSL.coalesce(o.PUBLISHED_AT, NOW))
                .where(o.EVENT_ID.eq(eventId))
                .execute();
    }

    /**
     * 记录一次发送失败：attempts + 1，下次可重试时间 = now() + 2^attempts 秒（attempts 用递增后的值，
     * 所以第 1 次失败等 2 秒、第 2 次等 4 秒，上限 5 分钟）。SQL 里的 attempts 是旧值，
     * {@code power(2, attempts + 1)} 正好是递增后的退避秒数。
     */
    public int markFailed(String eventId, String error) {
        var o = OUTBOX_EVENT;
        return dsl.update(o)
                .set(o.ATTEMPTS, o.ATTEMPTS.plus(1))
                .set(o.NEXT_ATTEMPT_AT, field("clock_timestamp() + make_interval(secs => least(power(2, attempts + 1), "
                        + MAX_BACKOFF_SECONDS + "))", OffsetDateTime.class))
                .set(o.LAST_ERROR, error == null ? "未知错误" : error)
                .where(o.EVENT_ID.eq(eventId))
                .execute();
    }

    /** 清理超过保留期的已发布事件（排障用，published 行保留一段时间）。 */
    public int purgePublished(Duration retention) {
        var o = OUTBOX_EVENT;
        return dsl.deleteFrom(o)
                .where(o.STATUS.eq(inline("published"))
                        .and(o.PUBLISHED_AT.lt(field("clock_timestamp() - make_interval(secs => {0})",
                                OffsetDateTime.class, inline(retention.toSeconds())))))
                .execute();
    }

    /** 已达到最大重试次数、不会再被自动认领的事件数；积压告警用。 */
    public int countExhausted(int maxAttempts) {
        var o = OUTBOX_EVENT;
        return dsl.fetchCount(o, o.STATUS.eq(inline("pending")).and(o.ATTEMPTS.ge(maxAttempts)));
    }

    /** 待发送条数，用于日志和指标展示积压。 */
    public int pendingCount() {
        return dsl.fetchCount(OUTBOX_EVENT, OUTBOX_EVENT.STATUS.eq(inline("pending")));
    }
}
