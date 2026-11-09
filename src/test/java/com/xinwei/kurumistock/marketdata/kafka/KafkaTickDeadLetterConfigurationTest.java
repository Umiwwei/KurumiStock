package com.xinwei.kurumistock.marketdata.kafka;

import com.xinwei.kurumistock.config.TracePropagation;
import com.xinwei.kurumistock.config.TracePropagationTestSupport;
import org.apache.kafka.clients.producer.ProducerConfig;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.context.ApplicationContext;
import org.springframework.kafka.core.DefaultKafkaProducerFactory;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.core.ProducerFactory;

import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * 死信生产者的开关（ADR 0023）：自己的 {@code dead-letter-enabled}，不跟着 {@code producer-enabled} —
 * 只消费不发布的写库实例也要能写死信 topic。
 */
class KafkaTickDeadLetterConfigurationTest {

    private final ApplicationContextRunner runner = new ApplicationContextRunner()
            .withUserConfiguration(KafkaTickConfiguration.class)
            .withPropertyValues("app.messaging.kafka.enabled=true",
                    "app.messaging.kafka.producer-enabled=false",
                    "app.messaging.kafka.consumer-enabled=false");

    @Test
    void deadLetterProducerExistsEvenWhenThePublisherIsDisabled() {
        runner.run(context -> {
            assertThat(context).doesNotHaveBean(KafkaTickPublisher.class);
            assertThat(context).doesNotHaveBean("kafkaTickTemplate");
            assertThat(context).hasSingleBean(KafkaTickDeadLetterPublisher.class);
            assertThat(context).hasBean("kafkaTickDeadLetterProducerFactory");
            assertThat(context).hasBean("kafkaTickDeadLetterTemplate");
            assertThat(context.getBean(KafkaTickDeadLetterPublisher.class).topic())
                    .isEqualTo("market.tick.v1.dlq");
            assertThat(context.getBean("kafkaTickDeadLetterTemplate", KafkaTemplate.class)).isNotNull();
            assertThat(context.getBean("kafkaTickDeadLetterProducerFactory", ProducerFactory.class)).isNotNull();
        });
    }

    @Test
    void deadLetterProducerStaysOffWhenDeadLetterIsDisabled() {
        runner.withPropertyValues("app.messaging.kafka.dead-letter-enabled=false")
                .run(context -> {
                    assertThat(context).doesNotHaveBean(KafkaTickDeadLetterPublisher.class);
                    assertThat(context).doesNotHaveBean("kafkaTickDeadLetterProducerFactory");
                    assertThat(context).doesNotHaveBean("kafkaTickDeadLetterTemplate");
                });
    }

    @Test
    void nothingKafkaIsWiredWhenKafkaIsDisabled() {
        new ApplicationContextRunner()
                .withUserConfiguration(KafkaTickConfiguration.class)
                .withPropertyValues("app.messaging.kafka.enabled=false")
                .run(context -> assertThat(context).doesNotHaveBean(KafkaTickDeadLetterPublisher.class));
    }

    /**
     * {@code send-timeout} 要同时管住发送前的阻塞：{@code send()} 在拉元数据、缓冲区满时会先等，
     * 默认的 `max.block.ms`（60 秒）比默认的 `send-timeout`（30 秒）还长，不设就等于上限失效。
     */
    @Test
    void sendTimeoutAlsoBoundsTheBlockingPartOfSend() {
        runner.withPropertyValues("app.messaging.kafka.send-timeout=7s").run(context ->
                assertThat(producerConfig(context, "kafkaTickDeadLetterProducerFactory"))
                        .containsEntry(ProducerConfig.MAX_BLOCK_MS_CONFIG, 7_000L));

        new ApplicationContextRunner()
                .withUserConfiguration(KafkaTickConfiguration.class)
                .withBean(TracePropagation.class, TracePropagationTestSupport::newTracePropagation)
                .withPropertyValues("app.messaging.kafka.enabled=true",
                        "app.messaging.kafka.consumer-enabled=false",
                        "app.messaging.kafka.send-timeout=7s")
                .run(context -> assertThat(producerConfig(context, "kafkaTickProducerFactory"))
                        .containsEntry(ProducerConfig.MAX_BLOCK_MS_CONFIG, 7_000L));
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> producerConfig(ApplicationContext context, String beanName) {
        DefaultKafkaProducerFactory<String, String> factory =
                (DefaultKafkaProducerFactory<String, String>) context.getBean(beanName);
        return factory.getConfigurationProperties();
    }
}
