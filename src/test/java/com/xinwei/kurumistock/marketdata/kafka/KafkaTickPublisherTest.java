package com.xinwei.kurumistock.marketdata.kafka;

import com.xinwei.kurumistock.config.TracePropagation;
import com.xinwei.kurumistock.marketdata.Tick;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.support.SendResult;

import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.concurrent.CompletableFuture;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/** 发布端的 JSON 契约、key、数值精度和 traceparent header，不依赖真实 broker。 */
class KafkaTickPublisherTest {

    static final Instant TS = Instant.parse("2026-10-27T13:30:00.123456789Z");
    static final String TOPIC = "market.tick.v1";
    static final String TRACE_PARENT = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01";

    @Test
    void jsonRoundTripKeepsEveryField() {
        Tick tick = new Tick("AAPL", TS, 42L, new BigDecimal("12345.67890123"),
                new BigDecimal("0.00000001"), null);

        String json = TickJsonCodec.encode(tick);

        assertThat(json).contains("\"symbol\":\"AAPL\"")
                .contains("\"ts\":\"2026-10-27T13:30:00.123456789Z\"")
                .contains("\"seq\":42")
                .contains("\"price\":\"12345.67890123\"")
                .contains("\"size\":\"0.00000001\"")
                .contains("\"side\":null");
        assertThat(TickJsonCodec.decode(json)).isEqualTo(tick);
    }

    @Test
    void sideBSurvivesTheRoundTrip() {
        Tick tick = new Tick("600000.SH", TS, 1L, new BigDecimal("10.5"), new BigDecimal("300"), "B");

        assertThat(TickJsonCodec.decode(TickJsonCodec.encode(tick))).isEqualTo(tick);
    }

    @Test
    void publishesWithSymbolAsKeyAndJsonAsValueWithoutTraceParentWhenThereIsNoSpan() throws Exception {
        KafkaTemplate<String, String> template = template();
        Tick tick = new Tick("MSFT", TS, 7L, new BigDecimal("100.00000001"), new BigDecimal("2.5"), "S");

        KafkaTickPublisher publisher = new KafkaTickPublisher(template, mock(TracePropagation.class), TOPIC,
                Duration.ofSeconds(5), Duration.ofSeconds(5));
        publisher.accept(tick);

        ProducerRecord<String, String> record = sentRecord(template);
        assertThat(record.topic()).isEqualTo(TOPIC);
        assertThat(record.key()).isEqualTo("MSFT");
        assertThat(TickJsonCodec.decode(record.value())).isEqualTo(tick);
        assertThat(record.headers().lastHeader(TracePropagation.TRACEPARENT))
                .as("没有当前 span 时不写 traceparent header").isNull();
        assertThat(publisher.stats().sent()).isEqualTo(1);
        assertThat(publisher.stats().failed()).isZero();
        assertThat(publisher.stats().pending()).isZero();

        publisher.close();
        assertThat(publisher.stats().sent()).isEqualTo(1);
    }

    @Test
    void writesCurrentTraceParentIntoHeader() throws Exception {
        KafkaTemplate<String, String> template = template();
        TracePropagation tracePropagation = mock(TracePropagation.class);
        when(tracePropagation.currentTraceParent()).thenReturn(TRACE_PARENT);
        Tick tick = new Tick("MSFT", TS, 8L, new BigDecimal("100.00000001"), new BigDecimal("2.5"), "S");

        new KafkaTickPublisher(template, tracePropagation, TOPIC, Duration.ofSeconds(5), Duration.ofSeconds(5))
                .accept(tick);

        ProducerRecord<String, String> record = sentRecord(template);
        assertThat(record.headers().lastHeader(TracePropagation.TRACEPARENT)).isNotNull();
        assertThat(new String(record.headers().lastHeader(TracePropagation.TRACEPARENT).value(),
                StandardCharsets.UTF_8)).isEqualTo(TRACE_PARENT);
    }

    private static KafkaTemplate<String, String> template() {
        @SuppressWarnings("unchecked")
        KafkaTemplate<String, String> template = mock(KafkaTemplate.class);
        CompletableFuture<SendResult<String, String>> completed = CompletableFuture.completedFuture(null);
        when(template.send(any(ProducerRecord.class))).thenReturn(completed);
        return template;
    }

    private static ProducerRecord<String, String> sentRecord(KafkaTemplate<String, String> template) {
        @SuppressWarnings("unchecked")
        ArgumentCaptor<ProducerRecord<String, String>> record = ArgumentCaptor.forClass(ProducerRecord.class);
        verify(template).send(record.capture());
        return record.getValue();
    }
}
