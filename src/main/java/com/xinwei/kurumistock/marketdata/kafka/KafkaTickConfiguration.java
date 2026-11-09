package com.xinwei.kurumistock.marketdata.kafka;

import com.xinwei.kurumistock.config.TracePropagation;
import org.apache.kafka.clients.admin.Admin;
import org.apache.kafka.clients.admin.AdminClientConfig;
import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.producer.ProducerConfig;
import org.apache.kafka.common.serialization.StringDeserializer;
import org.apache.kafka.common.serialization.StringSerializer;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.kafka.annotation.EnableKafka;
import org.springframework.kafka.config.ConcurrentKafkaListenerContainerFactory;
import org.springframework.kafka.core.ConsumerFactory;
import org.springframework.kafka.core.DefaultKafkaConsumerFactory;
import org.springframework.kafka.core.DefaultKafkaProducerFactory;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.core.ProducerFactory;
import org.springframework.kafka.listener.ContainerProperties;
import org.springframework.kafka.listener.DefaultErrorHandler;
import org.springframework.util.backoff.FixedBackOff;

import java.time.Duration;
import java.util.HashMap;
import java.util.Map;

/**
 * Kafka 行情流的装配（ADR 0021）。
 * <p>
 * 依赖里只有 spring-kafka，没有 spring-boot-starter-kafka，所以 Boot 的 Kafka 自动配置不生效：
 * 生产者、消费者和监听容器都在这里按 {@code app.messaging.kafka.*} 自己建。
 * {@code app.messaging.kafka.enabled=false} 时整个配置类不生效，进程里没有 Kafka 客户端 bean，也不会连 broker。
 * <p>
 * 死信生产者（{@code dead-letter-enabled}）是额外一套、且不依赖 {@code producer-enabled}：
 * 只消费不发布的写库实例也要能写死信 topic（ADR 0023）。
 */
@Configuration
@EnableKafka
@EnableConfigurationProperties(KafkaTickProperties.class)
@ConditionalOnProperty(name = "app.messaging.kafka.enabled", havingValue = "true")
public class KafkaTickConfiguration {

    /**
     * 两个生产者的公共配置：String 序列化（key 是 symbol），acks=all 保证不丢。
     * <p>
     * {@code max.block.ms} 必须跟着 {@code send-timeout} 走：{@code send()} 在拉元数据、或者缓冲区满的时候
     * 会先阻塞一段，默认 {@code max.block.ms} 是 60 秒，比默认的 {@code send-timeout}（30 秒）还长，
     * 不设的话「send-timeout 就是一笔发送的等待上界」这句话不成立。
     */
    private static Map<String, Object> producerConfig(KafkaTickProperties properties, int lingerMs) {
        Map<String, Object> config = new HashMap<>();
        config.put(ProducerConfig.BOOTSTRAP_SERVERS_CONFIG, properties.bootstrapServers());
        config.put(ProducerConfig.ACKS_CONFIG, "all");
        config.put(ProducerConfig.LINGER_MS_CONFIG, lingerMs);
        config.put(ProducerConfig.MAX_BLOCK_MS_CONFIG, properties.sendTimeout().toMillis());
        return config;
    }

    /** 发布端：很小的 linger 用来攒批。 */
    @Bean
    @ConditionalOnProperty(name = "app.messaging.kafka.producer-enabled", havingValue = "true", matchIfMissing = true)
    ProducerFactory<String, String> kafkaTickProducerFactory(KafkaTickProperties properties) {
        return new DefaultKafkaProducerFactory<>(producerConfig(properties, 5),
                new StringSerializer(), new StringSerializer());
    }

    @Bean
    @ConditionalOnProperty(name = "app.messaging.kafka.producer-enabled", havingValue = "true", matchIfMissing = true)
    KafkaTemplate<String, String> kafkaTickTemplate(
            @Qualifier("kafkaTickProducerFactory") ProducerFactory<String, String> producerFactory) {
        return new KafkaTemplate<>(producerFactory);
    }

    @Bean
    @ConditionalOnProperty(name = "app.messaging.kafka.producer-enabled", havingValue = "true", matchIfMissing = true)
    KafkaTickPublisher kafkaTickPublisher(
            @Qualifier("kafkaTickTemplate") KafkaTemplate<String, String> kafkaTickTemplate,
            KafkaTickProperties properties, TracePropagation tracePropagation) {
        return new KafkaTickPublisher(kafkaTickTemplate, tracePropagation, properties.topic(),
                properties.sendTimeout(), properties.shutdownTimeout());
    }

    /**
     * 死信生产者：和发布端各一套，写库实例即使 {@code producer-enabled=false} 也能写死信（ADR 0023）。
     * acks=all 且不 linger：一条毒丸必须等 broker 确认，确认不了就让整批重投。
     */
    @Bean
    @ConditionalOnProperty(name = "app.messaging.kafka.dead-letter-enabled", havingValue = "true",
            matchIfMissing = true)
    ProducerFactory<String, String> kafkaTickDeadLetterProducerFactory(KafkaTickProperties properties) {
        return new DefaultKafkaProducerFactory<>(producerConfig(properties, 0),
                new StringSerializer(), new StringSerializer());
    }

    @Bean
    @ConditionalOnProperty(name = "app.messaging.kafka.dead-letter-enabled", havingValue = "true",
            matchIfMissing = true)
    KafkaTemplate<String, String> kafkaTickDeadLetterTemplate(
            @Qualifier("kafkaTickDeadLetterProducerFactory") ProducerFactory<String, String> producerFactory) {
        return new KafkaTemplate<>(producerFactory);
    }

    @Bean
    @ConditionalOnProperty(name = "app.messaging.kafka.dead-letter-enabled", havingValue = "true",
            matchIfMissing = true)
    KafkaTickDeadLetterPublisher kafkaTickDeadLetterPublisher(
            @Qualifier("kafkaTickDeadLetterTemplate") KafkaTemplate<String, String> template,
            KafkaTickProperties properties) {
        return new KafkaTickDeadLetterPublisher(template, properties.deadLetterTopic(), properties.sendTimeout());
    }

    /** 启动时查死信 topic 最多等多久；和 send-timeout 取小，别让一个连不上的 broker 拖慢启动。 */
    private static final Duration DEAD_LETTER_TOPIC_CHECK_TIMEOUT = Duration.ofSeconds(10);

    /**
     * 写库实例启动时确认死信 topic 已经建好，没建就启动失败（见 {@link KafkaTickDeadLetterTopicCheck}）。
     * 只在既消费又开了死信时检查：只发布的实例不写死信。
     */
    @Bean
    @ConditionalOnProperty(name = "app.messaging.kafka.consumer-enabled", havingValue = "true", matchIfMissing = true)
    @ConditionalOnProperty(name = "app.messaging.kafka.dead-letter-enabled", havingValue = "true",
            matchIfMissing = true)
    KafkaTickDeadLetterTopicCheck kafkaTickDeadLetterTopicCheck(KafkaTickProperties properties) {
        Duration timeout = properties.sendTimeout().compareTo(DEAD_LETTER_TOPIC_CHECK_TIMEOUT) < 0
                ? properties.sendTimeout() : DEAD_LETTER_TOPIC_CHECK_TIMEOUT;
        return new KafkaTickDeadLetterTopicCheck(() -> {
            Map<String, Object> config = new HashMap<>();
            config.put(AdminClientConfig.BOOTSTRAP_SERVERS_CONFIG, properties.bootstrapServers());
            config.put(AdminClientConfig.REQUEST_TIMEOUT_MS_CONFIG, (int) timeout.toMillis());
            config.put(AdminClientConfig.DEFAULT_API_TIMEOUT_MS_CONFIG, (int) timeout.toMillis());
            return Admin.create(config);
        }, properties.deadLetterTopic(), timeout);
    }

    /** 一次 poll 一个批次交给 TickWriter 写一个事务；earliest + 手动提交，写库成功之后才 ack。 */
    @Bean
    @ConditionalOnProperty(name = "app.messaging.kafka.consumer-enabled", havingValue = "true", matchIfMissing = true)
    ConsumerFactory<String, String> kafkaTickConsumerFactory(KafkaTickProperties properties) {
        Map<String, Object> config = new HashMap<>();
        config.put(ConsumerConfig.BOOTSTRAP_SERVERS_CONFIG, properties.bootstrapServers());
        config.put(ConsumerConfig.AUTO_OFFSET_RESET_CONFIG, "earliest");
        config.put(ConsumerConfig.ENABLE_AUTO_COMMIT_CONFIG, false);
        config.put(ConsumerConfig.MAX_POLL_RECORDS_CONFIG, properties.maxPollRecords());
        // 一批 5000 条对应一个写库事务。数据库慢时单批可能超过默认的 5 分钟，消费者会被踢出组触发 rebalance；
        // 显式放宽到 10 分钟，给“写库 + 提交 offset”留出余量（重复消费仍由 TickWriter 幂等兜底）。
        config.put(ConsumerConfig.MAX_POLL_INTERVAL_MS_CONFIG, 600_000);
        return new DefaultKafkaConsumerFactory<>(config, new StringDeserializer(), new StringDeserializer());
    }

    /**
     * 批量监听容器。concurrency=1：一个进程只有一个消费线程，和 {@link com.xinwei.kurumistock.marketdata.TickWriter}
     * 假设「只有一个写入者」一致，也保证同一分区内的成交按顺序写库。
     */
    @Bean
    @ConditionalOnProperty(name = "app.messaging.kafka.consumer-enabled", havingValue = "true", matchIfMissing = true)
    ConcurrentKafkaListenerContainerFactory<String, String> kafkaTickListenerContainerFactory(
            ConsumerFactory<String, String> kafkaTickConsumerFactory) {
        ConcurrentKafkaListenerContainerFactory<String, String> factory = new ConcurrentKafkaListenerContainerFactory<>();
        factory.setConsumerFactory(kafkaTickConsumerFactory);
        factory.setBatchListener(true);
        factory.setConcurrency(1);
        factory.getContainerProperties().setAckMode(ContainerProperties.AckMode.MANUAL_IMMEDIATE);
        // 写库失败时不 ack、也不跳过：一直重投，数据库恢复后按 (symbol, ts, seq) 幂等补齐
        factory.setCommonErrorHandler(new DefaultErrorHandler(
                new FixedBackOff(1000L, FixedBackOff.UNLIMITED_ATTEMPTS)));
        return factory;
    }
}
