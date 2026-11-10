package com.xinwei.kurumistock.marketdata.kafka;

import com.xinwei.kurumistock.marketdata.Tick;
import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.kafka.clients.producer.KafkaProducer;
import org.apache.kafka.clients.producer.ProducerConfig;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.clients.producer.RecordMetadata;
import org.apache.kafka.common.TopicPartition;
import org.apache.kafka.common.header.Header;
import org.apache.kafka.common.serialization.StringDeserializer;
import org.apache.kafka.common.serialization.StringSerializer;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.kafka.test.EmbeddedKafkaBroker;
import org.springframework.kafka.test.EmbeddedKafkaKraftBroker;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.testcontainers.postgresql.PostgreSQLContainer;

import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Properties;
import java.util.Set;
import java.util.UUID;
import java.util.function.BooleanSupplier;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * 毒丸消息 → 死信 topic 的端到端验证（ADR 0023）：内嵌 broker + 真生产者/真消费者容器，
 * 不用 mock，确认死信 topic 收到的确实是原始字节、原始 key 和来源坐标，并且成功转发之后整批仍然照常提交 offset。
 * <p>
 * 与 {@code KafkaTickFlowIT} 一样故意不继承 {@code IntegrationTest}：消费者在别的线程、自己的事务里写库。
 */
@SpringBootTest
@ActiveProfiles("test")
@DirtiesContext(classMode = DirtiesContext.ClassMode.AFTER_CLASS)
class KafkaTickDeadLetterIT {

    static final String SYMBOL_PREFIX = "KFKDLQ.";
    static final String SYMBOL = SYMBOL_PREFIX + UUID.randomUUID().toString().replace("-", "")
            .substring(0, 8).toUpperCase(Locale.ROOT);
    static final Instant T0 = Instant.parse("2003-04-05T06:07:00Z");
    static final String TOPIC = "market.tick.v1.dlq-it." + UUID.randomUUID();
    static final String DLQ_TOPIC = TOPIC + ".dlq";
    static final String GROUP = "kurumi-market-writer-dlq-it-" + UUID.randomUUID();
    static final String CONNECTION_OPTIONS = "currentSchema=biz&stringtype=unspecified";
    static final String POISON = "{这不是合法的行情 JSON";
    static final int RECORDS = 3;

    private static final EmbeddedKafkaBroker BROKER = startBroker();
    private static PostgreSQLContainer postgres;

    @Autowired KafkaTickConsumer consumer;
    @Autowired JdbcTemplate jdbc;

    private static EmbeddedKafkaBroker startBroker() {
        EmbeddedKafkaBroker broker = new EmbeddedKafkaKraftBroker(1, 1, TOPIC, DLQ_TOPIC);
        broker.afterPropertiesSet();
        return broker;
    }

    @AfterAll
    static void stopBroker() {
        BROKER.destroy();
    }

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) {
        String externalUrl = System.getenv("TEST_DB_URL");
        if (externalUrl != null && !externalUrl.isBlank()) {
            registry.add("spring.datasource.url", () -> withOptions(externalUrl));
            registry.add("spring.datasource.username",
                    () -> System.getenv().getOrDefault("TEST_DB_USERNAME", "kurumi"));
            registry.add("spring.datasource.password",
                    () -> System.getenv().getOrDefault("TEST_DB_PASSWORD", "kurumi"));
        } else {
            if (postgres == null) {
                postgres = new PostgreSQLContainer("postgres:16-alpine");
                postgres.start();
            }
            registry.add("spring.datasource.url", () -> withOptions(postgres.getJdbcUrl()));
            registry.add("spring.datasource.username", postgres::getUsername);
            registry.add("spring.datasource.password", postgres::getPassword);
        }
        registry.add("app.messaging.kafka.enabled", () -> "true");
        registry.add("app.messaging.kafka.bootstrap-servers", BROKER::getBrokersAsString);
        registry.add("app.messaging.kafka.topic", () -> TOPIC);
        registry.add("app.messaging.kafka.consumer-group", () -> GROUP);
        registry.add("app.messaging.kafka.producer-enabled", () -> "true");
        registry.add("app.messaging.kafka.consumer-enabled", () -> "true");
        registry.add("app.messaging.kafka.dead-letter-enabled", () -> "true");
        registry.add("app.messaging.kafka.dead-letter-topic", () -> DLQ_TOPIC);
    }

    @AfterEach
    void cleanUp() {
        String pattern = SYMBOL_PREFIX + "%";
        jdbc.update("DELETE FROM latest_quote WHERE symbol LIKE ?", pattern);
        jdbc.update("DELETE FROM market_bar_1m WHERE symbol LIKE ?", pattern);
        jdbc.update("DELETE FROM market_bar_1d WHERE symbol LIKE ?", pattern);
        jdbc.update("DELETE FROM market_tick WHERE symbol LIKE ?", pattern);
    }

    @Test
    void poisonPillLandsInTheDeadLetterTopicAndTheBatchStillCommits() throws Exception {
        long startedAt = System.currentTimeMillis();
        long poisonOffset = produce(POISON);
        produce(tickJson(1));
        produce(tickJson(2));

        List<ConsumerRecord<String, String>> dead = new ArrayList<>();
        try (KafkaConsumer<String, String> dlqReader = rawConsumer("dlq-reader-" + UUID.randomUUID())) {
            dlqReader.subscribe(List.of(DLQ_TOPIC));
            await("毒丸转发到死信 topic", Duration.ofSeconds(30), () -> {
                dlqReader.poll(Duration.ofMillis(300)).forEach(dead::add);
                return !dead.isEmpty();
            });
            drain(dlqReader, dead, Duration.ofSeconds(2));

            assertThat(dead).as("一条毒丸只产生一条死信").hasSize(1);
            ConsumerRecord<String, String> record = dead.get(0);
            assertThat(record.key()).as("死信保留原 key").isEqualTo(SYMBOL);
            assertThat(record.value()).as("死信保存原始字符串，不做任何加工").isEqualTo(POISON);
            assertThat(header(record, KafkaTickDeadLetterPublisher.HEADER_ORIGINAL_TOPIC)).isEqualTo(TOPIC);
            assertThat(header(record, KafkaTickDeadLetterPublisher.HEADER_ORIGINAL_PARTITION)).isEqualTo("0");
            assertThat(header(record, KafkaTickDeadLetterPublisher.HEADER_ORIGINAL_OFFSET))
                    .isEqualTo(String.valueOf(poisonOffset));
            assertThat(header(record, KafkaTickDeadLetterPublisher.HEADER_ERROR_CLASS))
                    .isEqualTo(IllegalArgumentException.class.getName());
            assertThat(header(record, KafkaTickDeadLetterPublisher.HEADER_ERROR_MESSAGE)).contains("不是合法的 JSON");
            Instant failedAt = Instant.parse(header(record, KafkaTickDeadLetterPublisher.HEADER_FAILED_AT));
            assertThat(failedAt.toEpochMilli()).isBetween(startedAt - 5_000, System.currentTimeMillis() + 5_000);

            // 同一批里的正常消息照写不误
            await("同批的正常行情落库", Duration.ofSeconds(30), () -> tickCount() == 2);
            assertThat(tickCount()).isEqualTo(2);
            assertThat(consumer.stats().deadLettered()).isGreaterThanOrEqualTo(1);

            // 成功转发之后整批照常提交：提交位点推到全部消息之后（ADR 0010 一批一次 ack，不逐条提交）
            await("整批 offset 已提交", Duration.ofSeconds(30), () -> committedOffset() == RECORDS);
            assertThat(committedOffset()).isEqualTo(RECORDS);

            // 提交之后再等一会：没有重投，死信不重复，库里的行数也不变
            Thread.sleep(2_000);
            drain(dlqReader, dead, Duration.ofSeconds(1));
            assertThat(dead).as("提交位点之后不应重投").hasSize(1);
            assertThat(tickCount()).isEqualTo(2);
        }
    }

    private long produce(String value) throws Exception {
        try (KafkaProducer<String, String> producer = new KafkaProducer<>(producerProperties())) {
            RecordMetadata metadata = producer.send(new ProducerRecord<>(TOPIC, SYMBOL, value)).get();
            assertThat(metadata.partition()).isEqualTo(0);
            return metadata.offset();
        }
    }

    private static void drain(KafkaConsumer<String, String> reader, List<ConsumerRecord<String, String>> sink,
                              Duration window) {
        long deadline = System.nanoTime() + window.toNanos();
        while (System.nanoTime() < deadline) {
            reader.poll(Duration.ofMillis(300)).forEach(sink::add);
        }
    }

    private long committedOffset() {
        try (KafkaConsumer<String, String> raw = rawConsumer(GROUP)) {
            TopicPartition partition = new TopicPartition(TOPIC, 0);
            raw.assign(List.of(partition));
            var committed = raw.committed(Set.of(partition)).get(partition);
            return committed == null ? -1L : committed.offset();
        }
    }

    private static String header(ConsumerRecord<String, String> record, String name) {
        Header header = record.headers().lastHeader(name);
        assertThat(header).as("死信缺少 header %s", name).isNotNull();
        return new String(header.value(), StandardCharsets.UTF_8);
    }

    private static String tickJson(long seq) {
        return TickJsonCodec.encode(new Tick(SYMBOL, T0.plusSeconds(seq), seq, new BigDecimal("12.5"),
                new BigDecimal("100"), "B"));
    }

    private static Properties producerProperties() {
        Properties properties = new Properties();
        properties.put(ProducerConfig.BOOTSTRAP_SERVERS_CONFIG, BROKER.getBrokersAsString());
        properties.put(ProducerConfig.ACKS_CONFIG, "all");
        properties.put(ProducerConfig.KEY_SERIALIZER_CLASS_CONFIG, StringSerializer.class.getName());
        properties.put(ProducerConfig.VALUE_SERIALIZER_CLASS_CONFIG, StringSerializer.class.getName());
        return properties;
    }

    private static KafkaConsumer<String, String> rawConsumer(String group) {
        Properties properties = new Properties();
        properties.put(ConsumerConfig.BOOTSTRAP_SERVERS_CONFIG, BROKER.getBrokersAsString());
        properties.put(ConsumerConfig.GROUP_ID_CONFIG, group);
        properties.put(ConsumerConfig.AUTO_OFFSET_RESET_CONFIG, "earliest");
        properties.put(ConsumerConfig.ENABLE_AUTO_COMMIT_CONFIG, "false");
        properties.put(ConsumerConfig.KEY_DESERIALIZER_CLASS_CONFIG, StringDeserializer.class.getName());
        properties.put(ConsumerConfig.VALUE_DESERIALIZER_CLASS_CONFIG, StringDeserializer.class.getName());
        return new KafkaConsumer<>(properties);
    }

    private static String withOptions(String url) {
        return url + (url.contains("?") ? "&" : "?") + CONNECTION_OPTIONS;
    }

    private long tickCount() {
        return jdbc.queryForObject("SELECT count(*) FROM market_tick WHERE symbol = ?", Long.class, SYMBOL);
    }

    private static void await(String what, Duration timeout, BooleanSupplier condition) throws InterruptedException {
        long deadline = System.nanoTime() + timeout.toNanos();
        while (System.nanoTime() < deadline) {
            if (condition.getAsBoolean()) {
                return;
            }
            Thread.sleep(100);
        }
        assertThat(condition.getAsBoolean()).as("%s：%s 内未完成", what, timeout).isTrue();
    }
}
