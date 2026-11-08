package com.xinwei.kurumistock.messaging.outbox;

import com.xinwei.kurumistock.jooq.tables.records.OutboxEventRecord;
import com.xinwei.kurumistock.messaging.BusinessEvent;
import com.xinwei.kurumistock.messaging.EventTransport;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import tools.jackson.databind.json.JsonMapper;

import java.time.Duration;
import java.util.List;

/**
 * Outbox 发布器（ADR 0021）：每轮先在短事务里认领一批到期的 pending 事件，把 next_attempt_at 推到租约到期，
 * 然后在事务之外逐条投递，最后逐条标记结果。
 * <p>
 * 不在数据库事务里做远程调用：broker 超时或抖动时不会长时间占着行锁和连接。<b>租约</b>保证同一批行在租约内
 * 不会被其他实例或下一轮重复认领；进程崩溃导致租约过期后重发同一个 eventId，消费者用 consumed_event
 * 保证副作用只生效一次。
 * <p>
 * 成功（broker 确认）标记 published；失败记录 attempts + 退避时间，下一轮再试。
 * <p>
 * 不是 {@code @Component}：普通类，测试可以直接 new；由 {@code RocketMqConfiguration} 在
 * {@code app.messaging.rocketmq.enabled=true} 时装配。定时调用由 RocketMqPublishScheduler 负责。
 */
public class OutboxPublisher {

    private static final Logger log = LoggerFactory.getLogger(OutboxPublisher.class);

    private static final String METRIC_PUBLISHED = "messaging.outbox.published";
    private static final String METRIC_FAILED = "messaging.outbox.failed";
    private static final String METRIC_PURGED = "messaging.outbox.purged";
    private static final String METRIC_PENDING = "messaging.outbox.pending";
    /**
     * 认领租约：认领后这段时间内其他实例/下一轮不会再抢同一批行。broker 抖动时一批 100 条、每条最多等 5 秒，
     * 最坏约 8 分钟，所以取 10 分钟；回调标记结果不受租约限制。进程崩溃时行最多晚 10 分钟重试，可以接受。
     */
    static final Duration CLAIM_LEASE = Duration.ofMinutes(10);

    private final OutboxRepository repository;
    private final EventTransport transport;
    private final JsonMapper json;
    private final TransactionTemplate transactionTemplate;
    private final int batchSize;
    private final int maxAttempts;
    private final Duration publishedRetention;
    /** 可为空：测试直接 new 时没有指标注册表。 */
    private final MeterRegistry meterRegistry;

    public OutboxPublisher(OutboxRepository repository, EventTransport transport, JsonMapper json,
                           PlatformTransactionManager transactionManager, int batchSize, int maxAttempts,
                           Duration publishedRetention) {
        this(repository, transport, json, transactionManager, batchSize, maxAttempts, publishedRetention, null);
    }

    public OutboxPublisher(OutboxRepository repository, EventTransport transport, JsonMapper json,
                           PlatformTransactionManager transactionManager, int batchSize, int maxAttempts,
                           Duration publishedRetention, MeterRegistry meterRegistry) {
        this.repository = repository;
        this.transport = transport;
        this.json = json;
        this.transactionTemplate = new TransactionTemplate(transactionManager);
        this.batchSize = batchSize;
        this.maxAttempts = maxAttempts;
        this.publishedRetention = publishedRetention;
        this.meterRegistry = meterRegistry;
        if (meterRegistry != null) {
            Gauge.builder(METRIC_PENDING, this, OutboxPublisher::pendingCount)
                    .description("待发送的业务事件数")
                    .register(meterRegistry);
        }
    }

    /**
     * 发送一批待发布事件。
     *
     * @return 这一轮成功投递的条数
     */
    public int publishPending() {
        // 短事务只做认领和租约更新；发送在事务外做
        List<OutboxEventRecord> batch = transactionTemplate.execute(
                status -> repository.claimBatch(batchSize, CLAIM_LEASE));
        int count = batch == null ? 0 : publishClaimed(batch);
        int backlog = repository.pendingCount();
        if (count > 0 || backlog > 0) {
            log.info("Outbox 本轮发布 {} 条，剩余待发送 {} 条", count, backlog);
        } else {
            log.debug("Outbox 没有待发送事件");
        }
        return count;
    }

    /** 事务外逐条投递已认领的行，然后逐条写回结果。 */
    private int publishClaimed(List<OutboxEventRecord> batch) {
        int published = 0;
        for (OutboxEventRecord row : batch) {
            if (row.getAttempts() >= maxAttempts) {
                // 表里只有 pending/published 两种状态，不能标成死信；保留行等人工处理，退避已到上限 5 分钟
                log.error("事件 {} 已失败 {} 次，达到最大重试次数 {}，跳过自动投递，需要人工检查 broker 和事件内容",
                        row.getEventId(), row.getAttempts(), maxAttempts);
                continue;
            }
            BusinessEvent event;
            try {
                event = json.readValue(row.getPayload().data(), BusinessEvent.class);
            } catch (RuntimeException e) {
                log.error("事件 {} 的 payload 无法解析，标记失败等待人工处理：{}", row.getEventId(), e.getMessage());
                repository.markFailed(row.getEventId(), "payload 无法解析：" + e.getMessage());
                failed();
                continue;
            }
            try {
                transport.publish(event, row.getTraceParent());
                repository.markPublished(row.getEventId());
                published++;
                counter(METRIC_PUBLISHED);
                log.debug("事件 {} 发送成功", event.eventId());
            } catch (Exception e) {
                // 不中断整批：一条失败只影响自己，下一轮按退避重试
                log.warn("事件 {} 发送失败（第 {} 次），稍后重试：{}", row.getEventId(), row.getAttempts() + 1, e.toString());
                repository.markFailed(row.getEventId(), e.toString());
                failed();
            }
        }
        return published;
    }

    /** 按保留期清理已发布行，返回清理条数。 */
    public int purge() {
        int purged = repository.purgePublished(publishedRetention);
        if (purged > 0) {
            log.info("清理了 {} 条超过保留期（{}）的已发布事件", purged, publishedRetention);
            if (meterRegistry != null) {
                meterRegistry.counter(METRIC_PURGED).increment(purged);
            }
        }
        return purged;
    }

    /** 当前积压（pending 行数）。 */
    public long pendingCount() {
        return repository.pendingCount();
    }

    private void failed() {
        if (meterRegistry != null) {
            meterRegistry.counter(METRIC_FAILED).increment();
        }
    }

    private void counter(String name) {
        if (meterRegistry != null) {
            meterRegistry.counter(name).increment();
        }
    }
}
