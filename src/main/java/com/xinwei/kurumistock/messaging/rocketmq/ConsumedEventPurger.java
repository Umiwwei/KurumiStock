package com.xinwei.kurumistock.messaging.rocketmq;

import org.jooq.DSLContext;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Scheduled;

import java.time.Duration;
import java.time.OffsetDateTime;

import static com.xinwei.kurumistock.jooq.Tables.CONSUMED_EVENT;
import static org.jooq.impl.DSL.field;
import static org.jooq.impl.DSL.inline;

/**
 * 定期清掉过期的 consumed_event 去重记录（ADR 0021/0023）。
 * <p>
 * 每个消费组每处理一个事件就记一行，两个组就是两行，不清会一直涨。去重只需要覆盖「同一个事件还可能被再投递」
 * 的窗口：broker 重投、Outbox 重发、人工重置位点都只能拿到 broker 还保留着的消息（默认 72 小时），
 * 所以保留期（{@code app.messaging.rocketmq.consumed-retention}，默认 7 天，下限 1 天）之外的记录可以删。
 * <p>
 * 按 {@code consumed_at} 删，这一列没有索引：表的大小被保留期限住，每 {@code purge-delay-ms}（默认一小时）
 * 扫一遍的代价很小，不值得为它加索引、改表结构。
 * <p>
 * 只在消费者启用时装配（{@link RocketMqConfiguration}）：只发布的实例不写这张表，也不该去删。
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
                .execute();
        if (purged > 0) {
            log.info("清理了 {} 条超过保留期（{}）的 consumed_event 去重记录", purged, retention);
        }
        return purged;
    }
}
