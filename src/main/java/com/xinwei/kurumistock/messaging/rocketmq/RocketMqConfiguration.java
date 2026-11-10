package com.xinwei.kurumistock.messaging.rocketmq;

import com.xinwei.kurumistock.config.TracePropagation;
import com.xinwei.kurumistock.messaging.BusinessEventHandler;
import com.xinwei.kurumistock.messaging.EventTransport;
import com.xinwei.kurumistock.messaging.outbox.OutboxPublisher;
import com.xinwei.kurumistock.messaging.outbox.OutboxRepository;
import io.micrometer.core.instrument.MeterRegistry;
import org.jooq.DSLContext;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.SmartInitializingSingleton;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.transaction.PlatformTransactionManager;
import tools.jackson.databind.json.JsonMapper;

import java.util.List;

/**
 * RocketMQ 的装配（ADR 0021）：{@code app.messaging.rocketmq.enabled=true} 时创建发布者、Outbox 发布器、
 * 发布调度器和两个业务事件消费者（通知组、统计组）；默认关闭，不创建任何客户端 bean、不连 broker。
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

    /**
     * 通知组的消费者：只跑 {@link BusinessEventHandler#consumerGroup()} 等于
     * {@code app.messaging.rocketmq.consumer-group} 的处理器（成交、撤单 → station 通知）。
     * 只发布不消费的部署可以设置 {@code app.messaging.rocketmq.consumer-enabled=false} 关掉它。
     */
    @Bean
    @ConditionalOnProperty(name = "app.messaging.rocketmq.consumer-enabled", havingValue = "true",
            matchIfMissing = true)
    public BusinessEventConsumer businessEventConsumer(RocketMqProperties properties,
                                                       List<BusinessEventHandler> handlers, JsonMapper jsonMapper,
                                                       TracePropagation tracePropagation) {
        return new BusinessEventConsumer(properties, properties.consumerGroup(), properties.subscription(), handlers,
                jsonMapper, tracePropagation);
    }

    /**
     * 统计组的消费者（ADR 0021 §L37-38 预留的第二个消费组）：订阅 OrderPlaced || OrderFilled || OrderCancelled，
     * 把个人每日交易统计聚合进 user_trade_stat。OrderPlaced 只有这个组消费。
     * <p>
     * 两个组各有一份独立偏移和 consumed_event 账本，所以同一个事件会被投递两次、被两个 handler 分别处理一次，
     * 这是设计如此：通知和统计的幂等边界不同（通知去重键是 (user_id, event_id)，统计是 (consumer_group, event_id)）。
     * 同时受 {@code consumer-enabled} 和 {@code stats-consumer-enabled} 控制。
     */
    @Bean
    @ConditionalOnProperty(name = "app.messaging.rocketmq.consumer-enabled", havingValue = "true",
            matchIfMissing = true)
    @ConditionalOnProperty(name = "app.messaging.rocketmq.stats-consumer-enabled", havingValue = "true",
            matchIfMissing = true)
    public BusinessEventConsumer statsBusinessEventConsumer(RocketMqProperties properties,
                                                            List<BusinessEventHandler> handlers, JsonMapper jsonMapper,
                                                            TracePropagation tracePropagation) {
        return new BusinessEventConsumer(properties, properties.statsConsumerGroup(), properties.statsSubscription(),
                handlers, jsonMapper, tracePropagation);
    }

    /** 定期清理过期的 consumed_event 去重记录；只有消费的实例才写这张表，也只有它们来清。 */
    @Bean
    @ConditionalOnProperty(name = "app.messaging.rocketmq.consumer-enabled", havingValue = "true",
            matchIfMissing = true)
    public ConsumedEventPurger consumedEventPurger(DSLContext dsl, RocketMqProperties properties) {
        return new ConsumedEventPurger(dsl, properties.consumedRetention());
    }

    /**
     * 启动期校验每个 handler 的消费组都有对应的消费者：组名写错（比如复制 handler 时忘了改）会让事件永远
     * 没人处理，而 RocketMQ 那边看不出任何异常，所以对齐本类的风格直接 fail fast。
     * <p>
     * 用 {@link SmartInitializingSingleton} 而不是构造函数注入 handler：它在所有单例装配完之后、Lifecycle
     * （也就是消费者的 {@code start()}）之前执行，既能拿到全部 handler，又还没连 broker。
     * 消费者被显式关掉不算配置错误，只 WARN——那是「只发布不消费」的正常部署。
     */
    @Bean
    public SmartInitializingSingleton businessEventHandlerGroupCheck(RocketMqProperties properties,
                                                                    List<BusinessEventHandler> handlers) {
        return () -> {
            List<String> unknown = handlers.stream()
                    .map(BusinessEventHandler::consumerGroup)
                    .filter(group -> group == null || (!group.equals(properties.consumerGroup())
                            && !group.equals(properties.statsConsumerGroup())))
                    .distinct()
                    .toList();
            if (!unknown.isEmpty()) {
                throw new IllegalStateException("以下处理器声明的消费组没有对应的消费者：" + unknown
                        + "（可用组：app.messaging.rocketmq.consumer-group=" + properties.consumerGroup()
                        + "、app.messaging.rocketmq.stats-consumer-group=" + properties.statsConsumerGroup() + "）");
            }
            if (!properties.consumerEnabled()) {
                log.warn("app.messaging.rocketmq.consumer-enabled=false：通知组和统计组的消费者都不会启动，"
                        + "{} 个事件处理器不会执行任何事件", handlers.size());
            } else if (!properties.statsConsumerEnabled()) {
                log.warn("app.messaging.rocketmq.stats-consumer-enabled=false：消费组 {} 的处理器不会执行，"
                        + "个人交易统计不会被更新", properties.statsConsumerGroup());
            }
        };
    }
}
