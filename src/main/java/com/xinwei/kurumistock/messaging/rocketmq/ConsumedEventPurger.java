package com.xinwei.kurumistock.messaging.rocketmq;

import org.jooq.DSLContext;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Scheduled;

import java.time.Duration;
import java.time.OffsetDateTime;

import static com.xinwei.kurumistock.jooq.Tables.CONSUMED_EVENT;
import static com.xinwei.kurumistock.jooq.Tables.OUTBOX_EVENT;
import static org.jooq.impl.DSL.field;
import static org.jooq.impl.DSL.inline;
import static org.jooq.impl.DSL.selectOne;

/**
 * 定期清掉过期的 consumed_event 去重记录（ADR 0021/0023）。
 * <p>
 * 每个消费组每处理一个事件就记一行，两个组就是两行，不清会一直涨。去重只需要覆盖「同一个事件还可能被再投递」
 * 的窗口：broker 重投、Outbox 重发、人工重置位点都只能拿到 broker 还保留着的消息（默认 72 小时），
 * 所以超过保留期（默认 7 天，下限 1 天）且没有对应 Outbox 行的记录才可以删。
 * 尚有 Outbox 行时可能再次投递，即使这条去重记录已经很旧也必须保留（ADR 0026）。
 * <p>
 * 按 {@code consumed_at} 删，这一列没有索引：表的大小被保留期限住，每 {@code purge-delay-ms}（默认一小时）
 * 扫一遍的代价很小，不值得为它加索引、改表结构。
 * <p>
 * 在默认进程内消费者或 RocketMQ 消费实例上装配；只发布的 RocketMQ 实例不清理。
 */
public class ConsumedEventPurger {

    private static final Logger log = LoggerFactory.getLogger(ConsumedEventPurger.class);

    private final DSLContext dsl;
    private final Duration retention;

    public ConsumedEventPurger(DSLContext dsl, Duration retention) {
        this.dsl = dsl;
        this.retention = retention;
    }

    @Scheduled(fixedDelayString = "${app.messaging.rocketmq.purge-delay-ms:3600000}",
            initialDelayString = "${app.messaging.rocketmq.purge-delay-ms:3600000}")
    public void scheduledPurge() {
        try {
            purge();
        } catch (RuntimeException e) {
            // 清理失败只影响表的大小，下一轮再试；别让异常把调度线程上的其它任务带崩
            log.warn("清理过期的 consumed_event 失败，下一轮再试：{}", e.toString());
        }
    }

    /** 删掉 {@code consumed_at} 早于保留期的去重记录，返回删掉的行数。 */
    public int purge() {
        var c = CONSUMED_EVENT;
        int purged = dsl.deleteFrom(c)
                .where(c.CONSUMED_AT.lt(field("clock_timestamp() - make_interval(secs => {0})",
                        OffsetDateTime.class, inline(retention.toSeconds()))))
                // 已处理但未标记的事件可能在 pending 中停留任意久；仍有 Outbox 行就保留去重凭据。
                // 已发布行也可能被人工重发，等发布器清理后才允许删凭据。
                .andNotExists(selectOne().from(OUTBOX_EVENT).where(OUTBOX_EVENT.EVENT_ID.eq(c.EVENT_ID)))
                .execute();
        if (purged > 0) {
            log.info("清理了 {} 条超过保留期（{}）的 consumed_event 去重记录", purged, retention);
        }
        return purged;
    }
}
