package com.xinwei.kurumistock.marketdata.kafka;

import com.xinwei.kurumistock.config.TracePropagation;
import com.xinwei.kurumistock.marketdata.Tick;
import io.micrometer.tracing.Span;
import io.micrometer.tracing.Tracer;
import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.kafka.common.header.Header;
import org.apache.kafka.common.serialization.StringDeserializer;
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
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Properties;
import java.util.UUID;
import java.util.function.BooleanSupplier;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * 回放发布 → Kafka → 消费写库的完整链路（ADR 0021）。用 spring-kafka-test 的内嵌 broker，不需要 Docker 跑 Kafka；
 * 数据库用 TEST_DB_URL 指向的外部库（没有时退回 Testcontainers 的 PostgreSQL）。
 * <p>
 * 故意不继承 {@code IntegrationTest}：它带 {@code @Transactional}，而消费者在另一个线程、自己的事务里写库，
 * 测试事务里看不到那些提交；这里改成按唯一 symbol 前缀自己清理。
 * <p>
 * 重点验证 ADR 0010 的不变量：同一批 Tick 重复投递时 market_tick 仍是 3 行，1 分钟线的量和笔数不翻倍。
 */
@SpringBootTest
@ActiveProfiles("test")
@DirtiesContext(classMode = DirtiesContext.ClassMode.AFTER_CLASS)
class KafkaTickFlowIT {

    static final String SYMBOL_PREFIX = "KFKIT.";
    static final String SYMBOL = SYMBOL_PREFIX + UUID.randomUUID().toString().replace("-", "")
            .substring(0, 8).toUpperCase(Locale.ROOT);
    static final Instant T0 = Instant.parse("2002-03-04T05:06:00Z");
    static final String TOPIC = "market.tick.v1.it." + UUID.randomUUID();
    static final String GROUP = "kurumi-market-writer-it-" + UUID.randomUUID();
    static final String CONNECTION_OPTIONS = "currentSchema=biz&stringtype=unspecified";

    /**
     * 静态启动：@DynamicPropertySource 在容器加载时才读 property，而 consumer 容器启动前 broker 必须已经在跑。
     * 类初始化时启动，顺序最稳。
     */
    private static final EmbeddedKafkaBroker BROKER = startBroker();
    private static PostgreSQLContainer postgres;

    @Autowired KafkaTickPublisher publisher;
    @Autowired KafkaTickConsumer consumer;
    @Autowired JdbcTemplate jdbc;
    @org.springframework.test.context.bean.override.mockito.MockitoSpyBean
    com.xinwei.kurumistock.marketdata.stream.QuoteStreamService quoteStream;
    @Autowired Tracer tracer;
    @Autowired org.springframework.kafka.config.KafkaListenerEndpointRegistry listeners;

    private static EmbeddedKafkaBroker startBroker() {
        EmbeddedKafkaBroker broker = new EmbeddedKafkaKraftBroker(1, 1, TOPIC,
                // 死信默认打开，写库实例启动时会确认死信 topic 存在（KafkaTickDeadLetterTopicCheck）
                "market.tick.v1.dlq");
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
        registry.add("app.messaging.kafka.quote-consumer-group", () -> GROUP + "-quotes");
        registry.add("app.messaging.kafka.producer-enabled", () -> "true");
        registry.add("app.messaging.kafka.consumer-enabled", () -> "true");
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
    void publishesTicksThroughKafkaAndWritesEachOneOnlyOnce() throws Exception {
        List<Tick> ticks = List.of(
                tick(T0, 1, "10.00000001", "0.00000001", "B"),
                tick(T0.plusSeconds(1), 2, "10.00000002", "0.00000001", null),
                tick(T0.plusSeconds(2), 3, "10.00000003", "0.00000001", "S"));

        for (Tick tick : ticks) {
            publisher.accept(tick);
        }
        await("第一批行情落库", Duration.ofSeconds(30), () -> tickCount() == 3);

        assertThat(tickCount()).isEqualTo(3);
        assertThat(jdbc.queryForObject(
                "SELECT count(*) FROM market_tick WHERE symbol = ? AND source = 'kafka'", Long.class, SYMBOL))
                .isEqualTo(3);
        // JSON 里 side 为 null 的成交原样落库
        assertThat(jdbc.queryForObject(
                "SELECT count(*) FROM market_tick WHERE symbol = ? AND side IS NULL", Long.class, SYMBOL))
                .isEqualTo(1);
        assertThat(latestPrice()).isEqualByComparingTo("10.00000003");
        assertThat(jdbc.queryForObject("SELECT seq FROM latest_quote WHERE symbol = ?", Long.class, SYMBOL))
                .isEqualTo(3);
        Map<String, Object> bar = bar1m();
        assertThat((BigDecimal) bar.get("volume")).isEqualByComparingTo("0.00000003");
        assertThat(((Number) bar.get("trade_count")).intValue()).isEqualTo(3);

        // 再把同一批发一遍：market_tick 主键去重，K 线也不重复累加（ADR 0010）
        long consumed = consumer.stats().received();
        for (Tick tick : ticks) {
            publisher.accept(tick);
        }
        await("重复批次消费完", Duration.ofSeconds(30), () -> consumer.stats().received() >= consumed + 3);

        assertThat(tickCount()).isEqualTo(3);
        Map<String, Object> barAgain = bar1m();
        assertThat((BigDecimal) barAgain.get("volume")).isEqualByComparingTo("0.00000003");
        assertThat(((Number) barAgain.get("trade_count")).intValue()).isEqualTo(3);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM market_tick WHERE symbol = ?", Long.class, SYMBOL))
                .isEqualTo(3);
    }

    /**
     * 发布端把当前 span 的 traceparent 写进消息 header：测试线程开一个 span，在它的作用域里发一笔，
     * 再用独立的消费组（从 earliest 读）取到这条消息，检查 header 里的 trace id 与 span 一致。
     */
    @Test
    void carriesTraceParentHeaderOfPublisherSpan() throws Exception {
        Tick tick = tick(T0.plusSeconds(600), 600, "10.00000010", "0.00000001", "B");
        Span span = tracer.spanBuilder().name("test.publish").kind(Span.Kind.PRODUCER).start();
        String traceId;
        try (Tracer.SpanInScope ignored = tracer.withSpan(span)) {
            traceId = span.context().traceId();
            publisher.accept(tick);
        } finally {
            span.end();
        }

        String traceParent = readTraceParentOfSeq(tick.seq());
        assertThat(traceParent).as("消息 header 里应该有发布端注入的 traceparent").isNotNull();
        assertThat(traceParent).startsWith("00-" + traceId + "-");
    }

    @Test
    void quoteAndWriterGroupsCommitOffsetsIndependently() throws Exception {
        var writer = listeners.getListenerContainers().stream()
                .filter(container -> GROUP.equals(container.getGroupId())).findFirst().orElseThrow();
        var quotes = listeners.getListenerContainer("marketQuotes");
        await("两组分区分配", Duration.ofSeconds(30), () -> writer.getAssignedPartitions() != null
                && !writer.getAssignedPartitions().isEmpty() && quotes.getAssignedPartitions() != null
                && !quotes.getAssignedPartitions().isEmpty());
        try (var admin = org.apache.kafka.clients.admin.Admin.create(Map.of("bootstrap.servers", BROKER.getBrokersAsString()))) {
            long end = admin.listOffsets(Map.of(new org.apache.kafka.common.TopicPartition(TOPIC, 0),
                    org.apache.kafka.clients.admin.OffsetSpec.latest())).all().get().values().iterator().next().offset();
            await("两组追平旧数据", Duration.ofSeconds(30), () -> offset(admin, GROUP) >= end
                    && offset(admin, GROUP + "-quotes") >= end);
            writer.pause();
            await("写库组暂停", Duration.ofSeconds(15), writer::isContainerPaused);
            long beforeWriter = offset(admin, GROUP);
            publisher.accept(tick(T0.plusSeconds(10), 100, "10.01", "1", "B"));
            await("报价组单独提交", Duration.ofSeconds(30), () -> offset(admin, GROUP + "-quotes") > end);
            org.mockito.Mockito.verify(quoteStream, org.mockito.Mockito.timeout(5000)).publish(
                    org.mockito.ArgumentMatchers.argThat(batch -> batch.stream()
                            .anyMatch(tick -> tick.symbol().equals(SYMBOL) && tick.seq() == 100
                                    && tick.price().compareTo(new BigDecimal("10.01")) == 0)));
            assertThat(offset(admin, GROUP)).isEqualTo(beforeWriter);
            assertThat(tickCount()).isZero();
            writer.resume();
            await("写库组恢复", Duration.ofSeconds(30), () -> tickCount() == 1 && offset(admin, GROUP) > beforeWriter);
            quotes.pause();
            await("报价组暂停", Duration.ofSeconds(15), quotes::isContainerPaused);
            long beforeQuotes = offset(admin, GROUP + "-quotes");
            publisher.accept(tick(T0.plusSeconds(11), 101, "10.02", "1", "S"));
            await("写库组单独提交", Duration.ofSeconds(30), () -> tickCount() == 2
                    && offset(admin, GROUP) > beforeQuotes);
            assertThat(offset(admin, GROUP + "-quotes")).isEqualTo(beforeQuotes);
            quotes.resume();
            await("报价组恢复", Duration.ofSeconds(30), () -> offset(admin, GROUP + "-quotes") > beforeQuotes);
        } finally {
            writer.resume();
            quotes.resume();
        }
    }

    private static long offset(org.apache.kafka.clients.admin.Admin admin, String group) {
        try {
            return admin.listConsumerGroupOffsets(group).partitionsToOffsetAndMetadata().get()
                    .entrySet().stream().filter(entry -> entry.getKey().topic().equals(TOPIC))
                    .mapToLong(entry -> entry.getValue().offset()).sum();
        } catch (Exception error) { throw new IllegalStateException(error); }
    }

    private String readTraceParentOfSeq(long seq) {
        try (KafkaConsumer<String, String> raw = rawConsumer()) {
            raw.subscribe(List.of(TOPIC));
            long deadline = System.nanoTime() + Duration.ofSeconds(30).toNanos();
            while (System.nanoTime() < deadline) {
                for (ConsumerRecord<String, String> record : raw.poll(Duration.ofMillis(500))) {
                    if (!SYMBOL.equals(record.key()) || TickJsonCodec.decode(record.value()).seq() != seq) {
                        continue;
                    }
                    Header header = record.headers().lastHeader(TracePropagation.TRACEPARENT);
                    return header == null ? null : new String(header.value(), StandardCharsets.UTF_8);
                }
            }
            return null;
        }
    }

    private static KafkaConsumer<String, String> rawConsumer() {
        Properties properties = new Properties();
        properties.put(ConsumerConfig.BOOTSTRAP_SERVERS_CONFIG, BROKER.getBrokersAsString());
        properties.put(ConsumerConfig.GROUP_ID_CONFIG, "trace-header-" + UUID.randomUUID());
        properties.put(ConsumerConfig.AUTO_OFFSET_RESET_CONFIG, "earliest");
        properties.put(ConsumerConfig.ENABLE_AUTO_COMMIT_CONFIG, "false");
        properties.put(ConsumerConfig.KEY_DESERIALIZER_CLASS_CONFIG, StringDeserializer.class.getName());
        properties.put(ConsumerConfig.VALUE_DESERIALIZER_CLASS_CONFIG, StringDeserializer.class.getName());
        return new KafkaConsumer<>(properties);
    }

    private static Tick tick(Instant ts, long seq, String price, String size, String side) {
        return new Tick(SYMBOL, ts, seq, new BigDecimal(price), new BigDecimal(size), side);
    }

    private static String withOptions(String url) {
        return url + (url.contains("?") ? "&" : "?") + CONNECTION_OPTIONS;
    }

    private long tickCount() {
        return jdbc.queryForObject("SELECT count(*) FROM market_tick WHERE symbol = ?", Long.class, SYMBOL);
    }

    private BigDecimal latestPrice() {
        return jdbc.queryForObject("SELECT price FROM latest_quote WHERE symbol = ?", BigDecimal.class, SYMBOL);
    }

    private Map<String, Object> bar1m() {
        return jdbc.queryForMap("SELECT volume, trade_count FROM market_bar_1m WHERE symbol = ?", SYMBOL);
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
