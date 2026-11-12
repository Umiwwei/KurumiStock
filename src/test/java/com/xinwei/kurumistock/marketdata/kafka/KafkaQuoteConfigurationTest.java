package com.xinwei.kurumistock.marketdata.kafka;

import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;

import static org.assertj.core.api.Assertions.assertThat;

class KafkaQuoteConfigurationTest {
    @Test
    void producerOnlyProcessDoesNotCreateQuoteConsumerOrItsListenerFactory() {
        // 不提供 stream/properties 依赖：若条件失效，容器会报错，不能静默加入报价组。
        new ApplicationContextRunner()
                .withUserConfiguration(KafkaQuoteConfiguration.class, KafkaQuoteConsumer.class)
                .withPropertyValues("app.messaging.kafka.enabled=true",
                        "app.messaging.kafka.producer-enabled=true",
                        "app.messaging.kafka.consumer-enabled=false",
                        "app.messaging.kafka.quote-consumer-enabled=true")
                .run(context -> {
                    assertThat(context).hasNotFailed();
                    assertThat(context).doesNotHaveBean(KafkaQuoteConsumer.class);
                    assertThat(context).doesNotHaveBean("kafkaQuoteListenerContainerFactory");
                });
    }
}
