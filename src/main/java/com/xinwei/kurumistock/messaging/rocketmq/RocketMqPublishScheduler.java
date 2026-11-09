package com.xinwei.kurumistock.messaging.rocketmq;

import com.xinwei.kurumistock.messaging.outbox.OutboxPublisher;
import org.springframework.scheduling.annotation.Scheduled;

/**
 * Outbox 发布器的定时外壳（ADR 0021）：每 publish-delay-ms 发一轮，另外定期清理过期已发布行。
 * <p>
 * 逻辑都在 {@link OutboxPublisher} 里，这里只负责调度，方便测试直接 new 发布器。定时任务依赖
 * {@code @EnableScheduling}；RocketMQ 打开但定时任务整体关闭时不会自动发布。
 */
public class RocketMqPublishScheduler {

    private final OutboxPublisher publisher;

    public RocketMqPublishScheduler(OutboxPublisher publisher) {
        this.publisher = publisher;
    }

    @Scheduled(fixedDelayString = "${app.messaging.rocketmq.publish-delay-ms:1000}",
            initialDelayString = "${app.messaging.rocketmq.publish-delay-ms:1000}")
    public void publishPending() {
        publisher.publishPending();
    }

    @Scheduled(fixedDelayString = "${app.messaging.rocketmq.purge-delay-ms:3600000}",
            initialDelayString = "${app.messaging.rocketmq.purge-delay-ms:3600000}")
    public void purge() {
        publisher.purge();
    }
}
