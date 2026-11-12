package com.xinwei.kurumistock.messaging;

import com.xinwei.kurumistock.config.TracePropagation;
import com.xinwei.kurumistock.messaging.outbox.OutboxPublisher;
import com.xinwei.kurumistock.messaging.outbox.OutboxRepository;
import com.xinwei.kurumistock.messaging.rocketmq.ConsumedEventPurger;
import com.xinwei.kurumistock.messaging.rocketmq.RocketMqProperties;
import com.xinwei.kurumistock.messaging.rocketmq.RocketMqPublishScheduler;
import io.micrometer.core.instrument.MeterRegistry;
import org.jooq.DSLContext;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.transaction.PlatformTransactionManager;
import tools.jackson.databind.json.JsonMapper;

import java.util.List;
import java.util.Set;

/** ADR 0026：默认使用进程内消费者；打开 RocketMQ 时整套装配退出，沿用原来的发布/消费路径。 */
@Configuration
@ConditionalOnProperty(name = "app.messaging.events.enabled", havingValue = "true", matchIfMissing = true)
@ConditionalOnProperty(name = "app.messaging.rocketmq.enabled", havingValue = "false", matchIfMissing = true)
public class InProcessEventConfiguration {

    @Bean
    public InProcessEventTransport inProcessEventTransport(List<BusinessEventHandler> handlers,
                                                           RocketMqProperties properties,
                                                           TracePropagation tracePropagation) {
        properties.validate();
        if (properties.consumerGroup().equals(properties.statsConsumerGroup())) {
            throw new IllegalStateException("通知和统计必须使用不同的消费组");
        }
        return new InProcessEventTransport(handlers,
                Set.of(properties.consumerGroup(), properties.statsConsumerGroup()), tracePropagation);
    }

    @Bean
    public OutboxPublisher outboxPublisher(OutboxRepository repository, EventTransport transport, JsonMapper json,
                                           PlatformTransactionManager transactions, RocketMqProperties properties,
                                           ObjectProvider<MeterRegistry> meters) {
        return new OutboxPublisher(repository, transport, json, transactions,
                properties.publisherBatchSize(), properties.maxAttempts(), properties.publishedRetention(),
                meters.getIfAvailable());
    }

    @Bean
    public RocketMqPublishScheduler outboxPublishScheduler(OutboxPublisher publisher) {
        return new RocketMqPublishScheduler(publisher);
    }

    @Bean
    public ConsumedEventPurger consumedEventPurger(DSLContext dsl, RocketMqProperties properties) {
        return new ConsumedEventPurger(dsl, properties.consumedRetention());
    }
}
