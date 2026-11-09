package com.xinwei.kurumistock.messaging.rocketmq;

import com.xinwei.kurumistock.config.TracePropagation;
import com.xinwei.kurumistock.messaging.BusinessEventHandler;
import com.xinwei.kurumistock.messaging.EventTransport;
import com.xinwei.kurumistock.messaging.outbox.OutboxPublisher;
import com.xinwei.kurumistock.messaging.outbox.OutboxRepository;
import io.micrometer.core.instrument.MeterRegistry;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.transaction.PlatformTransactionManager;
import tools.jackson.databind.json.JsonMapper;

import java.util.List;

/**
 * RocketMQ 的装配（ADR 0021）：{@code app.messaging.rocketmq.enabled=true} 时创建发布者、Outbox 发布器、
 * 发布调度器和通知消费者；默认关闭，不创建任何客户端 bean、不连 broker。
 * <p>
 * 和事件落库开关的关系：这里只发送 outbox_event 里的行，落库开关关掉时一行都没有，所以启动时直接检查
 * {@code app.messaging.events.enabled}，配置错了就在启动阶段报清楚，而不是静默地什么都不发。
 */
@Configuration
@ConditionalOnProperty(name = "app.messaging.rocketmq.enabled", havingValue = "true")
public class RocketMqConfiguration {

    private static final Logger log = LoggerFactory.getLogger(RocketMqConfiguration.class);

    /**
     * @throws IllegalStateException RocketMQ 打开但业务事件落库开关关闭：发布器永远没有事件可发，是配置错误
     */
    public RocketMqConfiguration(@Value("${app.messaging.events.enabled:false}") boolean eventsEnabled,
                                 @Value("${app.scheduling.enabled:true}") boolean schedulingEnabled) {
        if (!eventsEnabled) {
            throw new IllegalStateException("app.messaging.rocketmq.enabled=true 时必须同时设置 app.messaging.events.enabled=true："
                    + "RocketMQ 发布器只发送 outbox_event 里的事件，落库开关关闭时不会写入任何事件");
        }
        if (!schedulingEnabled) {
            // 发布器靠 @Scheduled 驱动；定时任务整体关闭时事件只会写进 outbox_event，不会自动发出去
            log.warn("app.messaging.rocketmq.enabled=true 但 app.scheduling.enabled=false：Outbox 发布器不会自动运行，"
                    + "事件会持续积压在 outbox_event 里，需要手动驱动或恢复定时任务");
        }
    }

    /**
     * 返回具体类型而不是 {@code EventTransport}：Spring 的 LifecycleProcessor 按 bean 声明的类型找
     * SmartLifecycle，声明成接口时不会启动生产者和消费者。
     */
    @Bean
    public RocketMqEventTransport rocketMqEventTransport(RocketMqProperties properties, JsonMapper jsonMapper) {
        return new RocketMqEventTransport(properties, jsonMapper);
    }

    @Bean
    public OutboxPublisher outboxPublisher(OutboxRepository repository, EventTransport transport, JsonMapper jsonMapper,
                                           PlatformTransactionManager transactionManager,
                                           RocketMqProperties properties,
                                           ObjectProvider<MeterRegistry> meterRegistry) {
        return new OutboxPublisher(repository, transport, jsonMapper, transactionManager,
                properties.publisherBatchSize(), properties.maxAttempts(), properties.publishedRetention(),
                meterRegistry.getIfAvailable());
    }

    @Bean
    public RocketMqPublishScheduler rocketMqPublishScheduler(OutboxPublisher publisher) {
        return new RocketMqPublishScheduler(publisher);
    }

    /** 只发布不消费的部署可以设置 {@code app.messaging.rocketmq.consumer-enabled=false} 关掉消费者。 */
    @Bean
    @ConditionalOnProperty(name = "app.messaging.rocketmq.consumer-enabled", havingValue = "true",
            matchIfMissing = true)
    public BusinessEventConsumer businessEventConsumer(RocketMqProperties properties,
                                                       List<BusinessEventHandler> handlers, JsonMapper jsonMapper,
                                                       TracePropagation tracePropagation) {
        return new BusinessEventConsumer(properties, handlers, jsonMapper, tracePropagation);
    }
}
