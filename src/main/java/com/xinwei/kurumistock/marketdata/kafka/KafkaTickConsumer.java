package com.xinwei.kurumistock.marketdata.kafka;

import com.xinwei.kurumistock.config.TracePropagation;
import com.xinwei.kurumistock.marketdata.MarketDataProperties;
import com.xinwei.kurumistock.marketdata.Tick;
import com.xinwei.kurumistock.marketdata.TickWriter;
import io.micrometer.core.instrument.MeterRegistry;
import jakarta.annotation.PostConstruct;
import jakarta.annotation.PreDestroy;
import lombok.extern.slf4j.Slf4j;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.common.header.Header;
import org.springframework.beans.factory.ObjectProvider;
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
 * 解析/校验失败的消息（毒丸）不再静默丢弃：逐条转发到死信 topic（{@link KafkaTickDeadLetterPublisher}，ADR 0023），
 * 每条都在写库事务之外单独等待 broker 确认，转发失败时整批抛出、不 ack，宁可重投也不丢；转发成功才随批次一起 commit。
 * <p>
 * 顺序是<b>先写库、再转发死信、最后 ack</b>：写库按 {@code (symbol, ts, seq)} 幂等，重做没有副作用；
 * 死信没有幂等，转发一次就多一条。反过来（先转发再写库）的话，数据库故障期间容器每秒重投一次，
 * 同一条毒丸每次都会再进一次死信，库挂一小时就是几千条重复。现在只有「死信本身转发失败」才会让
 * 已转发过的毒丸在重投时再发一遍。
 * {@code app.messaging.kafka.dead-letter-enabled=false} 时退回旧行为：只记 error 日志并跳过。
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
    /**
     * 每成功转发一条就 +1，含整批重投时对同一条毒丸的重复转发：它计的是「往死信 topic 里写了多少次」，
     * 所以可能大于 {@link Stats#deadLettered()}（那个只统计已提交批次里的毒丸）。转发在写库之后，
     * 只有死信本身转发失败导致的重投才会让两者不等。没有 MeterRegistry 时不统计（ObjectProvider 允许 actuator 缺失）。
     */
    static final String METRIC_DEAD_LETTER_PUBLISHED = "messaging.kafka.dead_letter.published";

    private final TickWriter writer;
    private final TracePropagation tracePropagation;
    /** 死信发布器；{@code app.messaging.kafka.dead-letter-enabled=false} 时 bean 不存在，这里取到 null。 */
    private final KafkaTickDeadLetterPublisher deadLetterPublisher;
    private final MeterRegistry meterRegistry;
    private final Duration statsInterval;
    private final ScheduledExecutorService statsScheduler;
    private final AtomicLong received = new AtomicLong();
    private final AtomicLong written = new AtomicLong();
    private final AtomicLong inserted = new AtomicLong();
    private final AtomicLong batches = new AtomicLong();
    private final AtomicLong deadLettered = new AtomicLong();
    private volatile int lastBatchSize;
    private long lastReceived;
    private long lastStatsNanos = System.nanoTime();

    public KafkaTickConsumer(TickWriter writer, MarketDataProperties properties, TracePropagation tracePropagation,
                             ObjectProvider<KafkaTickDeadLetterPublisher> deadLetterPublisher,
                             ObjectProvider<MeterRegistry> meterRegistry) {
        this.writer = writer;
        this.tracePropagation = tracePropagation;
        this.deadLetterPublisher = deadLetterPublisher.getIfAvailable();
        this.meterRegistry = meterRegistry.getIfAvailable();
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
            // 解析失败的记录先攒着，等写库提交之后再转发（顺序的理由见类注释）
            List<PoisonPill> poisonPills = new ArrayList<>();
            // 死信关闭时只记日志跳过的条数；打开死信时坏消息走 poisonPills，不落进这个计数
            int skipped = 0;
            for (ConsumerRecord<String, String> record : records) {
                try {
                    ticks.add(TickJsonCodec.decode(record.value()));
                } catch (RuntimeException e) {
                    if (deadLetterPublisher == null) {
                        // 死信关闭：保持旧行为，只记日志跳过，坏消息不挡后面的消息
                        skipped++;
                        log.error("跳过无法解析的 Kafka 行情消息：topic={}，partition={}，offset={}，原因：{}，"
                                        + "原始消息（最多 500 字符）：{}",
                                record.topic(), record.partition(), record.offset(), e.getMessage(),
                                abbreviate(record.value()));
                        continue;
                    }
                    poisonPills.add(new PoisonPill(record, e));
                }
            }
            // write 返回时事务已经提交；write 抛异常则不 ack、也不转发死信，容器会重投这一批
            TickWriter.Result result = writer.write(ticks, SOURCE);
            // 逐条转发、在写库事务之外，并等 broker 确认；这里抛异常 => 整批不 ack，容器重投（写库幂等）
            int forwarded = 0;
            for (PoisonPill pill : poisonPills) {
                deadLetterPublisher.publish(pill.record(), pill.error());
                forwarded++;
                if (meterRegistry != null) {
                    meterRegistry.counter(METRIC_DEAD_LETTER_PUBLISHED).increment();
                }
                log.error("Kafka 行情消息无法解析，已转发到死信 topic {}：topic={}，partition={}，offset={}，原因：{}",
                        deadLetterPublisher.topic(), pill.record().topic(), pill.record().partition(),
                        pill.record().offset(), pill.error().getMessage());
            }
            received.addAndGet(records.size());
            written.addAndGet(result.received());
            inserted.addAndGet(result.inserted());
            deadLettered.addAndGet(forwarded);
            long batchNo = batches.incrementAndGet();
            lastBatchSize = records.size();
            span.tag("messaging.system", SOURCE);
            span.tag("messaging.destination.name", records.isEmpty() ? null : records.get(0).topic());
            span.tag("messaging.batch.message_count", records.size());
            span.tag("market.tick.inserted", result.inserted());
            span.tag("market.tick.duplicates", result.duplicates());
            span.tag("market.tick.dead_letter", forwarded);
            log.debug("Kafka 行情批次 #{}：收到 {} 条，写入 {} 条（新增 {}，重复 {}），只记日志跳过 {} 条，"
                            + "转发死信 {} 条（含重投的重复转发）",
                    batchNo, records.size(), result.received(), result.inserted(), result.duplicates(), skipped,
                    forwarded);
            acknowledgment.acknowledge();
        }
    }

    /** 一条解析失败、等写库提交后再转发死信的记录。 */
    private record PoisonPill(ConsumerRecord<String, String> record, RuntimeException error) {
    }

    /**
     * 原始消息只截一小段进日志：排障时能按 topic/partition/offset 回捞，又不会把整批数据写进日志。
     * 打开死信（ADR 0023）时坏消息会整条进死信 topic，这里的日志只是本地留痕。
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
        return new Stats(received.get(), written.get(), inserted.get(), batches.get(), lastBatchSize, deadLettered.get());
    }

    /**
     * received：消费到的消息数（只统计已提交的批次）；written：成功交给写入器且事务已提交的笔数
     * （不含跳过/进死信的）；duplicates：其中已有过的；deadLettered：已提交的批次里转发到死信 topic 的条数。
     * <p>
     * 整批重投时同一条毒丸会被重新转发一次，但 {@code deadLettered} 只在那批最终提交后累加一次，
     * 所以它计的是「处理掉多少毒丸」；「往死信 topic 里实际写了多少次」看 Micrometer 的
     * {@value #METRIC_DEAD_LETTER_PUBLISHED}（转发一次记一次，可能大于 {@code deadLettered}）。
     */
    public record Stats(long received, long written, long inserted, long batches, int lastBatchSize,
                        long deadLettered) {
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
        log.info("Kafka 行情消费：收到 {} 条，写入 {} 条（新增 {}，重复 {}），死信 {} 条，{} 条/秒，{} 批，最近批大小 {}",
                totalReceived, totalWritten, totalInserted, totalWritten - totalInserted, deadLettered.get(), rate,
                batches.get(), lastBatchSize);
    }
}
