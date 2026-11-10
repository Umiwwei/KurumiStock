package com.xinwei.kurumistock.marketdata.kafka;

import com.xinwei.kurumistock.config.TracePropagation;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.support.SendResult;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.concurrent.CompletableFuture;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

/** 死信转发的契约：原样 payload/key、排障 header、traceparent 延续，以及「等不到确认就算失败」。 */
class KafkaTickDeadLetterPublisherTest {

    static final String DLQ_TOPIC = "market.tick.v1.dlq";
    static final String SOURCE_TOPIC = "market.tick.v1";
    static final String TRACE_PARENT = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01";

    @Test
    void forwardsRawPayloadWithOriginalKeyAndOriginHeaders() {
        KafkaTemplate<String, String> template = acknowledgedTemplate();
        KafkaTickDeadLetterPublisher publisher = publisher(template, Duration.ofSeconds(5));
        ConsumerRecord<String, String> original = record("{不是 JSON", TRACE_PARENT);

        publisher.publish(original, new IllegalArgumentException("Kafka 行情消息不是合法的 JSON：boom"));

        ProducerRecord<String, String> dead = sentRecord(template);
        assertThat(dead.topic()).isEqualTo(DLQ_TOPIC);
        assertThat(dead.key()).as("key 原样保留").isEqualTo("AAPL");
        assertThat(dead.value()).as("value 是原始字符串 payload").isEqualTo("{不是 JSON");
        assertThat(header(dead, KafkaTickDeadLetterPublisher.HEADER_ORIGINAL_TOPIC)).isEqualTo(SOURCE_TOPIC);
        assertThat(header(dead, KafkaTickDeadLetterPublisher.HEADER_ORIGINAL_PARTITION)).isEqualTo("3");
        assertThat(header(dead, KafkaTickDeadLetterPublisher.HEADER_ORIGINAL_OFFSET)).isEqualTo("42");
        assertThat(header(dead, KafkaTickDeadLetterPublisher.HEADER_ERROR_CLASS))
                .isEqualTo(IllegalArgumentException.class.getName());
        assertThat(header(dead, KafkaTickDeadLetterPublisher.HEADER_ERROR_MESSAGE)).contains("不是合法的 JSON");
        assertThat(header(dead, TracePropagation.TRACEPARENT)).as("死信接在同一条 trace 上").isEqualTo(TRACE_PARENT);
        Instant failedAt = Instant.parse(header(dead, KafkaTickDeadLetterPublisher.HEADER_FAILED_AT));
        assertThat(failedAt).isBetween(Instant.now().minusSeconds(60), Instant.now().plusSeconds(5));

        assertThat(publisher.topic()).isEqualTo(DLQ_TOPIC);
        assertThat(publisher.stats().published()).isEqualTo(1);
        assertThat(publisher.stats().failed()).isZero();
    }

    @Test
    void missingTraceParentMeansNoTraceHeaderOnTheDeadLetter() {
        KafkaTemplate<String, String> template = acknowledgedTemplate();
        KafkaTickDeadLetterPublisher publisher = publisher(template, Duration.ofSeconds(5));

        publisher.publish(record("坏消息", null), new IllegalArgumentException("坏消息"));

        ProducerRecord<String, String> dead = sentRecord(template);
        assertThat(dead.headers().lastHeader(TracePropagation.TRACEPARENT)).isNull();
    }

    @Test
    void blankErrorMessageFallsBackToTheExceptionClassName() {
        KafkaTemplate<String, String> template = acknowledgedTemplate();
        KafkaTickDeadLetterPublisher publisher = publisher(template, Duration.ofSeconds(5));

        publisher.publish(record("坏消息", null), new IllegalArgumentException());

        ProducerRecord<String, String> dead = sentRecord(template);
        assertThat(header(dead, KafkaTickDeadLetterPublisher.HEADER_ERROR_MESSAGE))
                .isEqualTo(IllegalArgumentException.class.getName());
    }

    @Test
    void brokerRejectedSendThrowsAndDoesNotCountAsPublished() {
        KafkaTemplate<String, String> template = failingTemplate(new RuntimeException("broker down"));
        KafkaTickDeadLetterPublisher publisher = publisher(template, Duration.ofSeconds(5));

        assertThatThrownBy(() -> publisher.publish(record("坏消息", null), new IllegalArgumentException("坏消息")))
                .isInstanceOf(IllegalStateException.class)
                .hasMessageContaining("topic=" + SOURCE_TOPIC + "，partition=3，offset=42")
                .hasMessageContaining("broker down")
                .hasRootCauseMessage("broker down");

        assertThat(publisher.stats().published()).isZero();
        assertThat(publisher.stats().failed()).isEqualTo(1);
    }

    @Test
    void sendThatNeverGetsAcknowledgedFailsAfterTheTimeout() {
        KafkaTemplate<String, String> template = hangingTemplate();
        KafkaTickDeadLetterPublisher publisher = publisher(template, Duration.ofMillis(50));

        assertThatThrownBy(() -> publisher.publish(record("坏消息", null), new IllegalArgumentException("坏消息")))
                .isInstanceOf(IllegalStateException.class)
                .hasMessageContaining("等待上界");

        assertThat(publisher.stats().failed()).isEqualTo(1);
    }

    @Test
    @SuppressWarnings("unchecked")
    void timeBlockedInsideSendCountsAgainstTheSameTimeout() {
        // send() 先阻塞（拉元数据、缓冲区满时受 max.block.ms 约束），之后等确认只能用剩下的时间
        KafkaTemplate<String, String> template = mock(KafkaTemplate.class);
        when(template.send(any(ProducerRecord.class))).thenAnswer(invocation -> {
            Thread.sleep(300);
            return new CompletableFuture<>();
        });
        KafkaTickDeadLetterPublisher publisher = publisher(template, Duration.ofMillis(400));

        long start = System.nanoTime();
        assertThatThrownBy(() -> publisher.publish(record("坏消息", null), new IllegalArgumentException("坏消息")))
                .isInstanceOf(IllegalStateException.class)
                .hasMessageContaining("等待上界");
        long elapsedMillis = Duration.ofNanos(System.nanoTime() - start).toMillis();

        assertThat(elapsedMillis).as("总等待不超过一个 sendTimeout（留一点调度余量），而不是 send 阻塞 + 再等一整个 sendTimeout")
                .isLessThan(650);
    }

    @Test
    void refusesAnEmptyTopicOrANonPositiveTimeout() {
        KafkaTemplate<String, String> template = acknowledgedTemplate();

        assertThatThrownBy(() -> new KafkaTickDeadLetterPublisher(template, "  ", Duration.ofSeconds(5)))
                .isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("死信 topic");
        assertThatThrownBy(() -> new KafkaTickDeadLetterPublisher(template, DLQ_TOPIC, Duration.ZERO))
                .isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("死信发送超时");
        verifyNoInteractions(template);
    }

    private static KafkaTickDeadLetterPublisher publisher(KafkaTemplate<String, String> template, Duration timeout) {
        return new KafkaTickDeadLetterPublisher(template, DLQ_TOPIC, timeout);
    }

    private static ConsumerRecord<String, String> record(String value, String traceParent) {
        ConsumerRecord<String, String> record = new ConsumerRecord<>(SOURCE_TOPIC, 3, 42L, "AAPL", value);
        if (traceParent != null) {
            record.headers().add(TracePropagation.TRACEPARENT, traceParent.getBytes(StandardCharsets.UTF_8));
        }
        return record;
    }

    private static String header(ProducerRecord<String, String> record, String name) {
        assertThat(record.headers().lastHeader(name)).as("header %s", name).isNotNull();
        return new String(record.headers().lastHeader(name).value(), StandardCharsets.UTF_8);
    }

    @SuppressWarnings("unchecked")
    private static KafkaTemplate<String, String> acknowledgedTemplate() {
        KafkaTemplate<String, String> template = mock(KafkaTemplate.class);
        when(template.send(any(ProducerRecord.class))).thenReturn(CompletableFuture.completedFuture(null));
        return template;
    }

    @SuppressWarnings("unchecked")
    private static KafkaTemplate<String, String> failingTemplate(RuntimeException cause) {
        CompletableFuture<SendResult<String, String>> future = new CompletableFuture<>();
        future.completeExceptionally(cause);
        KafkaTemplate<String, String> template = mock(KafkaTemplate.class);
        when(template.send(any(ProducerRecord.class))).thenReturn(future);
        return template;
    }

    /** 永远不完成的 future：只有真正等确认的实现在超时后才会失败。 */
    @SuppressWarnings("unchecked")
    private static KafkaTemplate<String, String> hangingTemplate() {
        KafkaTemplate<String, String> template = mock(KafkaTemplate.class);
        when(template.send(any(ProducerRecord.class))).thenReturn(new CompletableFuture<>());
        return template;
    }

    private static ProducerRecord<String, String> sentRecord(KafkaTemplate<String, String> template) {
        @SuppressWarnings("unchecked")
        ArgumentCaptor<ProducerRecord<String, String>> record = ArgumentCaptor.forClass(ProducerRecord.class);
        verify(template).send(record.capture());
        return record.getValue();
    }
}
