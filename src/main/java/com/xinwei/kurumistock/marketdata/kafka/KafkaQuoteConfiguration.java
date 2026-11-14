package com.xinwei.kurumistock.marketdata.kafka;

import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.common.serialization.StringDeserializer;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.kafka.config.ConcurrentKafkaListenerContainerFactory;
import org.springframework.kafka.core.DefaultKafkaConsumerFactory;
import org.springframework.kafka.listener.ContainerProperties;
import org.springframework.kafka.listener.DefaultErrorHandler;
import org.springframework.util.backoff.FixedBackOff;

import java.util.Map;

@Configuration
@ConditionalOnProperty(name = {"app.messaging.kafka.enabled", "app.messaging.kafka.quote-consumer-enabled"}, havingValue = "true")
@ConditionalOnProperty(name = "app.messaging.kafka.consumer-enabled", havingValue = "true", matchIfMissing = true)
public class KafkaQuoteConfiguration {
    @Bean
    ConcurrentKafkaListenerContainerFactory<String, String> kafkaQuoteListenerContainerFactory(
            KafkaTickProperties properties,
            @Value("${app.messaging.kafka.quote-consumer-group:kurumi-market-quotes}") String quoteGroup) {
        if (quoteGroup.isBlank() || quoteGroup.equals(properties.consumerGroup())) {
            throw new IllegalStateException("报价消费组必须非空且不同于写库消费组");
        }
        var consumerFactory = new DefaultKafkaConsumerFactory<String, String>(Map.of(
                ConsumerConfig.BOOTSTRAP_SERVERS_CONFIG, properties.bootstrapServers(),
                ConsumerConfig.ENABLE_AUTO_COMMIT_CONFIG, false,
                ConsumerConfig.AUTO_OFFSET_RESET_CONFIG, "latest",
                ConsumerConfig.MAX_POLL_RECORDS_CONFIG, properties.maxPollRecords()),
                new StringDeserializer(), new StringDeserializer());
        var factory = new ConcurrentKafkaListenerContainerFactory<String, String>();
        factory.setConsumerFactory(consumerFactory);
        factory.setBatchListener(true);
        factory.setConcurrency(1);
        factory.getContainerProperties().setAckMode(ContainerProperties.AckMode.MANUAL_IMMEDIATE);
        factory.setCommonErrorHandler(new DefaultErrorHandler(new FixedBackOff(1000L, FixedBackOff.UNLIMITED_ATTEMPTS)));
        return factory;
    }
}
