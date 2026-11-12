package com.xinwei.kurumistock.messaging;

import com.xinwei.kurumistock.config.TracePropagation;
import com.xinwei.kurumistock.messaging.outbox.OutboxBusinessEventRecorder;
import com.xinwei.kurumistock.messaging.outbox.OutboxRepository;
import com.xinwei.kurumistock.messaging.rocketmq.RocketMqProperties;
import org.jooq.DSLContext;
import org.springframework.boot.autoconfigure.condition.ConditionalOnMissingBean;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import tools.jackson.databind.json.JsonMapper;

/**
 * 业务事件落库的装配：{@code app.messaging.events.enabled=true} 时写 outbox_event，否则用空实现。
 * <p>
 * 这一步只写表、不需要 broker；RocketMQ 的发布器/消费者在 {@code app.messaging.rocketmq.enabled=true} 时
 * 由 {@code RocketMqConfiguration} 另外装配。RocketMQ 打开时必须同时打开这里（启动时会检查）。
 */
@Configuration
@EnableConfigurationProperties(RocketMqProperties.class)
public class BusinessEventConfiguration {

    @Bean
    @ConditionalOnProperty(name = "app.messaging.events.enabled", havingValue = "true", matchIfMissing = true)
    public BusinessEventRecorder outboxBusinessEventRecorder(OutboxRepository repository, JsonMapper jsonMapper,
                                                             RocketMqProperties properties, DSLContext dsl,
                                                             TracePropagation tracePropagation) {
        return new OutboxBusinessEventRecorder(repository, jsonMapper, properties.topic(), dsl, tracePropagation);
    }

    @Bean
    @ConditionalOnProperty(name = "app.messaging.events.enabled", havingValue = "false")
    @ConditionalOnMissingBean(BusinessEventRecorder.class)
    public BusinessEventRecorder noopBusinessEventRecorder() {
        return new NoopBusinessEventRecorder();
    }
}
