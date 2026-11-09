package com.xinwei.kurumistock.marketdata.kafka;

import com.xinwei.kurumistock.config.TracePropagation;
import com.xinwei.kurumistock.marketdata.MarketDataProperties;
import com.xinwei.kurumistock.marketdata.Tick;
import com.xinwei.kurumistock.marketdata.TickWriter;
import jakarta.annotation.PostConstruct;
import jakarta.annotation.PreDestroy;
import lombok.extern.slf4j.Slf4j;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.common.header.Header;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.kafka.support.Acknowledgment;
import org.springframework.stereotype.Component;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;

/**
 * 消费 Kafka 上的行情 Tick，批量交给 {@link TickWriter} 写库（ADR 0021）。
 * <p>
 * 一次 poll 的消息是一个批次，整批在一个数据库事务里写（{@link TickWriter} 内部负责事务），
 * <b>只有写库返回、事务提交之后才 ack</b>；写库抛异常时不 ack 并向上抛，监听容器会重投，
 * {@link TickWriter} 按 {@code (symbol, ts, seq)} 幂等，重复投递不会重复入库、也不会让 K 线多算。
 * 格式错误的消息只记 error 日志并跳过，不挡后面的消息。
 * <p>
 * 统计：每批打一条 debug 日志，另外每 {@code app.marketdata.ingest.stats-interval} 打一条 info 日志。
 * <p>
 * trace：从批次里第一条带 traceparent header 的记录接续发布端的 trace，整批的写库和日志都在这个 CONSUMER span
 * 下；一批只有一个 span，数量随批次增长，不随 Tick 笔数增长。没有 header 时开新 trace。
 */
@Slf4j
@Component
@ConditionalOnProperty(name = {"app.messaging.kafka.enabled", "app.messaging.kafka.consumer-enabled"},
        havingValue = "true")
public class KafkaTickConsumer {

    static final String SOURCE = "kafka";
    /** 一批消息一个 span：消费、写库、ack 在同一个 trace 下。 */
    static final String SPAN_NAME = "market.tick.write";

    private final TickWriter writer;
    private final TracePropagation tracePropagation;
    private final Duration statsInterval;
    private final ScheduledExecutorService statsScheduler;
    private final AtomicLong received = new AtomicLong();
    private final AtomicLong written = new AtomicLong();
    private final AtomicLong inserted = new AtomicLong();
    private final AtomicLong batches = new AtomicLong();
    private volatile int lastBatchSize;
    private long lastReceived;
    private long lastStatsNanos = System.nanoTime();

    public KafkaTickConsumer(TickWriter writer, MarketDataProperties properties, TracePropagation tracePropagation) {
        this.writer = writer;
        this.tracePropagation = tracePropagation;
        this.statsInterval = properties.ingest().statsInterval();
        this.statsScheduler = Executors.newSingleThreadScheduledExecutor(
                Thread.ofPlatform().name("kafka-tick-stats").daemon().factory());
    }

    @PostConstruct
    void startStats() {
        long intervalMs = Math.max(statsInterval.toMillis(), 1000);
        lastStatsNanos = System.nanoTime();
        statsScheduler.scheduleAtFixedRate(this::logPeriodicStats, intervalMs, intervalMs, TimeUnit.MILLISECONDS);
    }

    @PreDestroy
    void stopStats() {
        statsScheduler.shutdownNow();
        logPeriodicStats();
    }

    @KafkaListener(topics = "${app.messaging.kafka.topic}", groupId = "${app.messaging.kafka.consumer-group}",
            containerFactory = "kafkaTickListenerContainerFactory")
    public void onBatch(List<ConsumerRecord<String, String>> records, Acknowledgment acknowledgment) {
        String traceParent = firstTraceParent(records);
        try (TracePropagation.ConsumerSpan span =
                     tracePropagation.startConsumerSpan(traceParent, SPAN_NAME)) {
            List<Tick> ticks = new ArrayList<>(records.size());
            int malformed = 0;
            for (ConsumerRecord<String, String> record : records) {
                try {
                    ticks.add(TickJsonCodec.decode(record.value()));
                } catch (RuntimeException e) {
                    malformed++;
                    log.error("跳过无法解析的 Kafka 行情消息：topic={}，partition={}，offset={}，原因：{}，"
                                    + "原始消息（最多 500 字符）：{}",
                            record.topic(), record.partition(), record.offset(), e.getMessage(),
                            abbreviate(record.value()));
                }
            }
            // write 返回时事务已经提交，这里才 ack；write 抛异常则不 ack，容器会重投这一批
            TickWriter.Result result = writer.write(ticks, SOURCE);
            received.addAndGet(records.size());
            written.addAndGet(result.received());
            inserted.addAndGet(result.inserted());
            long batchNo = batches.incrementAndGet();
            lastBatchSize = records.size();
            span.tag("messaging.system", SOURCE);
            span.tag("messaging.destination.name", records.isEmpty() ? null : records.get(0).topic());
            span.tag("messaging.batch.message_count", records.size());
            span.tag("market.tick.inserted", result.inserted());
            span.tag("market.tick.duplicates", result.duplicates());
            log.debug("Kafka 行情批次 #{}：收到 {} 条，写入 {} 条（新增 {}，重复 {}），跳过 {} 条",
                    batchNo, records.size(), result.received(), result.inserted(), result.duplicates(), malformed);
            acknowledgment.acknowledge();
        }
    }

    /**
     * 原始消息只截一小段进日志：排障时能按 topic/partition/offset 回捞，又不会把整批数据写进日志。
     * 坏消息目前只记日志后跳过，没有死信 topic（ADR 0021 的已知取舍）。
     */
    private static String abbreviate(String value) {
        if (value == null) {
            return "null";
        }
        return value.length() <= 500 ? value : value.substring(0, 500) + "…";
    }

    /** 批次里第一条带 traceparent header 的记录给出发布端的 trace；一条都没有时返回 null（消费者会开新 trace）。 */
    private static String firstTraceParent(List<ConsumerRecord<String, String>> records) {
        for (ConsumerRecord<String, String> record : records) {
            Header header = record.headers().lastHeader(TracePropagation.TRACEPARENT);
            if (header == null || header.value() == null) {
                continue;
            }
            String traceParent = new String(header.value(), StandardCharsets.UTF_8);
            if (!traceParent.isBlank()) {
                return traceParent;
            }
        }
        return null;
    }

    public Stats stats() {
        return new Stats(received.get(), written.get(), inserted.get(), batches.get(), lastBatchSize);
    }

    /** received：消费到的消息数；written：成功交给写入器且事务已提交的笔数（不含格式错误跳过的）；duplicates：其中已有过的。 */
    public record Stats(long received, long written, long inserted, long batches, int lastBatchSize) {
        public long duplicates() {
            return written - inserted;
        }
    }

    private void logPeriodicStats() {
        long now = System.nanoTime();
        double seconds = Math.max((now - lastStatsNanos) / 1e9, 1e-3);
        long totalReceived = received.get();
        long totalWritten = written.get();
        long totalInserted = inserted.get();
        long rate = Math.round((totalReceived - lastReceived) / seconds);
        lastReceived = totalReceived;
        lastStatsNanos = now;
        log.info("Kafka 行情消费：收到 {} 条，写入 {} 条（新增 {}，重复 {}），{} 条/秒，{} 批，最近批大小 {}",
                totalReceived, totalWritten, totalInserted, totalWritten - totalInserted, rate,
                batches.get(), lastBatchSize);
    }
}
