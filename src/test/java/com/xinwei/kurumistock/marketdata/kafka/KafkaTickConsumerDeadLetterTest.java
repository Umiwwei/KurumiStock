package com.xinwei.kurumistock.marketdata.kafka;

import com.xinwei.kurumistock.config.TracePropagation;
import com.xinwei.kurumistock.marketdata.MarketDataProperties;
import com.xinwei.kurumistock.marketdata.Tick;
import com.xinwei.kurumistock.marketdata.TickWriter;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.NoSuchBeanDefinitionException;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.support.Acknowledgment;

import java.math.BigDecimal;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneId;
import java.util.List;
import java.util.concurrent.CompletableFuture;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

/**
 * 毒丸消息在消费批次里的走向（ADR 0023）：
 * 解析失败 => 逐条写死信、整批照常写库并 ack；死信写不进去 => 整批不 ack 等重投；
 * 写库失败 => 既不是毒丸也不是死信，行为保持 ADR 0010 的老样子（不 ack、不写死信）；
 * {@code dead-letter-enabled=false} => 退回「只记日志跳过后 ack」。
 */
class KafkaTickConsumerDeadLetterTest {

    private static final String POISON = "{这不是合法的行情 JSON";
    private static final Instant TS = Instant.parse("2026-10-27T13:30:00Z");

    @Test
    void poisonPillIsForwardedAndTheRestOfTheBatchIsStillWrittenAndAcked() {
        KafkaTemplate<String, String> template = acknowledgedTemplate();
        TickWriter writer = writerReturning(2, 2);
        Acknowledgment acknowledgment = mock(Acknowledgment.class);
        KafkaTickConsumer consumer = consumer(writer, publisher(template), null);
        ConsumerRecord<String, String> poison = record(POISON, 7L);

        consumer.onBatch(List.of(record(tick("AAPL", 1L), 5L), poison, record(tick("MSFT", 2L), 6L)), acknowledgment);

        ProducerRecord<String, String> dead = sentRecord(template);
        assertThat(dead.topic()).isEqualTo("market.tick.v1.dlq");
        assertThat(dead.key()).isEqualTo("AAPL");
        assertThat(dead.value()).as("坏消息原样进死信").isEqualTo(POISON);
        assertThat(header(dead, KafkaTickDeadLetterPublisher.HEADER_ORIGINAL_OFFSET)).isEqualTo("7");
        assertThat(header(dead, KafkaTickDeadLetterPublisher.HEADER_ERROR_CLASS))
                .isEqualTo(IllegalArgumentException.class.getName());

        @SuppressWarnings("unchecked")
        ArgumentCaptor<List<Tick>> ticks = ArgumentCaptor.forClass(List.class);
        verify(writer).write(ticks.capture(), eq(KafkaTickConsumer.SOURCE));
        assertThat(ticks.getValue()).as("毒丸不进写库").extracting(Tick::symbol).containsExactly("AAPL", "MSFT");

        verify(acknowledgment).acknowledge();
        assertThat(consumer.stats()).isEqualTo(new KafkaTickConsumer.Stats(3, 2, 2, 1, 3, 1));
        assertThat(consumer.stats().deadLettered()).isEqualTo(1);
    }

    @Test
    void deadLetterForwardFailureFailsTheWholeBatchWithoutAcking() {
        KafkaTemplate<String, String> template = failingTemplate(new RuntimeException("dlq broker down"));
        TickWriter writer = writerReturning(1, 1);
        Acknowledgment acknowledgment = mock(Acknowledgment.class);
        KafkaTickConsumer consumer = consumer(writer, publisher(template), null);

        assertThatThrownBy(() -> consumer.onBatch(List.of(record(tick("AAPL", 1L), 5L), record(POISON, 6L)),
                acknowledgment))
                .isInstanceOf(IllegalStateException.class)
                .hasMessageContaining("转发死信失败");

        verify(acknowledgment, never()).acknowledge();
        // 写库在转发之前、而且已经提交了：重投时按 (symbol, ts, seq) 幂等，不会重复入库
        verify(writer).write(any(), eq(KafkaTickConsumer.SOURCE));
        assertThat(consumer.stats().deadLettered()).isZero();
        assertThat(consumer.stats().received()).as("没 ack 的批次不计数").isZero();
    }

    @Test
    void writerFailureIsNotMistakenForAPoisonPill() {
        // 正常消息 + 写库炸了：必须整批重投，且一条死信都不能发
        KafkaTemplate<String, String> template = acknowledgedTemplate();
        TickWriter writer = mock(TickWriter.class);
        when(writer.write(any(), anyString())).thenThrow(new IllegalStateException("db down"));
        Acknowledgment acknowledgment = mock(Acknowledgment.class);
        KafkaTickConsumer consumer = consumer(writer, publisher(template), null);

        assertThatThrownBy(() -> consumer.onBatch(List.of(record(tick("AAPL", 1L), 5L)), acknowledgment))
                .isInstanceOf(IllegalStateException.class)
                .hasMessageContaining("db down");

        verify(acknowledgment, never()).acknowledge();
        verifyNoInteractions(template);
        assertThat(consumer.stats().deadLettered()).isZero();
        assertThat(consumer.stats().received()).as("没提交的批次不计数").isZero();
    }

    @Test
    void deadLetterDisabledKeepsSkippingAndAckingTheBatch() {
        TickWriter writer = writerReturning(1, 1);
        Acknowledgment acknowledgment = mock(Acknowledgment.class);
        KafkaTickConsumer consumer = consumer(writer, null, null);

        consumer.onBatch(List.of(record(tick("AAPL", 1L), 5L), record(POISON, 6L)), acknowledgment);

        @SuppressWarnings("unchecked")
        ArgumentCaptor<List<Tick>> ticks = ArgumentCaptor.forClass(List.class);
        verify(writer).write(ticks.capture(), eq(KafkaTickConsumer.SOURCE));
        assertThat(ticks.getValue()).extracting(Tick::symbol).containsExactly("AAPL");
        verify(acknowledgment).acknowledge();
        assertThat(consumer.stats()).isEqualTo(new KafkaTickConsumer.Stats(2, 1, 1, 1, 2, 0));
    }

    @Test
    void micrometerCounterCountsEveryForwardedDeadLetter() {
        SimpleMeterRegistry registry = new SimpleMeterRegistry();
        KafkaTickConsumer consumer = consumer(writerReturning(1, 1), publisher(acknowledgedTemplate()), registry);

        consumer.onBatch(List.of(record(tick("AAPL", 1L), 5L), record(POISON, 6L)), mock(Acknowledgment.class));

        assertThat(registry.get(KafkaTickConsumer.METRIC_DEAD_LETTER_PUBLISHED).counter().count()).isEqualTo(1.0);
    }

    /**
     * 库炸了之后整批重投：转发在写库之后，所以库没恢复之前一条死信都不发。
     * 先转发再写库的话，容器每秒重投一次，同一条毒丸每次都会再进一次死信。
     */
    @Test
    void writerFailureDoesNotForwardThePoisonPillOnEveryRetry() {
        SimpleMeterRegistry registry = new SimpleMeterRegistry();
        KafkaTemplate<String, String> template = acknowledgedTemplate();
        TickWriter writer = mock(TickWriter.class);
        when(writer.write(any(), anyString()))
                .thenThrow(new IllegalStateException("db down"))
                .thenThrow(new IllegalStateException("db down"))
                .thenThrow(new IllegalStateException("db down"))
                .thenReturn(new TickWriter.Result(1, 1));
        Acknowledgment acknowledgment = mock(Acknowledgment.class);
        KafkaTickConsumer consumer = consumer(writer, publisher(template), registry);
        List<ConsumerRecord<String, String>> batch = List.of(record(tick("AAPL", 1L), 5L), record(POISON, 6L));

        for (int attempt = 0; attempt < 3; attempt++) {
            assertThatThrownBy(() -> consumer.onBatch(batch, acknowledgment))
                    .isInstanceOf(IllegalStateException.class)
                    .hasMessageContaining("db down");
        }
        verifyNoInteractions(template);
        verify(acknowledgment, never()).acknowledge();

        // 库恢复之后的那次重投：写库、转发一次、ack
        consumer.onBatch(batch, acknowledgment);

        verify(template).send(any(ProducerRecord.class));
        verify(acknowledgment).acknowledge();
        assertThat(registry.get(KafkaTickConsumer.METRIC_DEAD_LETTER_PUBLISHED).counter().count())
                .as("三次失败的重投都没有转发，只有最后提交的那次转发了一次")
                .isEqualTo(1.0);
        assertThat(consumer.stats().deadLettered()).isEqualTo(1);
    }

    /**
     * 死信本身转发失败时整批重投，同一条毒丸会被重新转发：指标（转发尝试）和 {@code Stats.deadLettered}
     * （已提交批次里的毒丸）本来就是两个口径，这里把它们的差值钉住，别让人以为少转发了。
     */
    @Test
    void reforwardAfterADeadLetterFailureCountsInTheMetricOnlyOnceCommitted() {
        SimpleMeterRegistry registry = new SimpleMeterRegistry();
        @SuppressWarnings("unchecked")
        KafkaTemplate<String, String> template = mock(KafkaTemplate.class);
        when(template.send(any(ProducerRecord.class)))
                .thenReturn(CompletableFuture.completedFuture(null))
                .thenReturn(CompletableFuture.failedFuture(new RuntimeException("dlq broker down")))
                .thenReturn(CompletableFuture.completedFuture(null))
                .thenReturn(CompletableFuture.completedFuture(null));
        KafkaTickConsumer consumer = consumer(writerReturning(0, 0), publisher(template), registry);
        List<ConsumerRecord<String, String>> batch = List.of(record(POISON, 6L), record(POISON, 7L));

        assertThatThrownBy(() -> consumer.onBatch(batch, mock(Acknowledgment.class)))
                .isInstanceOf(IllegalStateException.class)
                .hasMessageContaining("转发死信失败");
        assertThat(consumer.stats().deadLettered()).as("没提交的批次不算处理掉毒丸").isZero();

        // 重投：offset 6 又被转发一次（第一次已经成功过），offset 7 这次成功
        consumer.onBatch(batch, mock(Acknowledgment.class));

        assertThat(registry.get(KafkaTickConsumer.METRIC_DEAD_LETTER_PUBLISHED).counter().count())
                .as("第一次成功的那条 + 重投的两条").isEqualTo(3.0);
        assertThat(consumer.stats().deadLettered()).isEqualTo(2);
    }

    private static KafkaTickConsumer consumer(TickWriter writer, KafkaTickDeadLetterPublisher deadLetterPublisher,
                                              io.micrometer.core.instrument.MeterRegistry meterRegistry) {
        return new KafkaTickConsumer(writer, properties(), noTracing(),
                provider(deadLetterPublisher), provider(meterRegistry));
    }

    private static KafkaTickDeadLetterPublisher publisher(KafkaTemplate<String, String> template) {
        return new KafkaTickDeadLetterPublisher(template, "market.tick.v1.dlq", Duration.ofSeconds(5));
    }

    private static MarketDataProperties properties() {
        return new MarketDataProperties(null,
                new MarketDataProperties.Ingest(5000, Duration.ofMillis(200), 100000, 7, Duration.ofHours(1),
                        Duration.ofSeconds(10)),
                ZoneId.of("Asia/Shanghai"));
    }

    /** 没有 Tracer/Propagator 的真实实现：span 是空作用域，onBatch 里的 tag/close 都退化成 no-op。 */
    private static TracePropagation noTracing() {
        return new TracePropagation(provider(null), provider(null));
    }

    private static TickWriter writerReturning(int received, int inserted) {
        TickWriter writer = mock(TickWriter.class);
        when(writer.write(any(), anyString())).thenReturn(new TickWriter.Result(received, inserted));
        return writer;
    }

    /**
     * 只实现 {@code getIfAvailable()} 的 ObjectProvider：{@code null} 表示容器里没有这个 bean，
     * 和 {@code dead-letter-enabled=false} / 没有 actuator 时容器里的真实情况一致。
     */
    private static <T> ObjectProvider<T> provider(T value) {
        return new ObjectProvider<>() {
            @Override
            public T getObject() {
                if (value == null) {
                    throw new NoSuchBeanDefinitionException("测试上下文里没有这个 bean");
                }
                return value;
            }

            @Override
            public T getIfAvailable() {
                return value;
            }
        };
    }

    private static ConsumerRecord<String, String> record(String value, long offset) {
        return new ConsumerRecord<>("market.tick.v1", 0, offset, "AAPL", value);
    }

    private static String tick(String symbol, long seq) {
        return TickJsonCodec.encode(new Tick(symbol, TS, seq, new BigDecimal("101.25"), new BigDecimal("300"), "B"));
    }

    private static String header(ProducerRecord<String, String> record, String name) {
        assertThat(record.headers().lastHeader(name)).as("header %s", name).isNotNull();
        return new String(record.headers().lastHeader(name).value(), java.nio.charset.StandardCharsets.UTF_8);
    }

    @SuppressWarnings("unchecked")
    private static KafkaTemplate<String, String> acknowledgedTemplate() {
        KafkaTemplate<String, String> template = mock(KafkaTemplate.class);
        when(template.send(any(ProducerRecord.class))).thenReturn(CompletableFuture.completedFuture(null));
        return template;
    }

    @SuppressWarnings("unchecked")
    private static KafkaTemplate<String, String> failingTemplate(RuntimeException cause) {
        CompletableFuture<org.springframework.kafka.support.SendResult<String, String>> future =
                new CompletableFuture<>();
        future.completeExceptionally(cause);
        KafkaTemplate<String, String> template = mock(KafkaTemplate.class);
        when(template.send(any(ProducerRecord.class))).thenReturn(future);
        return template;
    }

    private static ProducerRecord<String, String> sentRecord(KafkaTemplate<String, String> template) {
        @SuppressWarnings("unchecked")
        ArgumentCaptor<ProducerRecord<String, String>> record = ArgumentCaptor.forClass(ProducerRecord.class);
        verify(template).send(record.capture());
        return record.getValue();
    }
}
