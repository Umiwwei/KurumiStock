package com.xinwei.kurumistock.marketdata.kafka;

import com.xinwei.kurumistock.marketdata.Tick;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.support.SendResult;

import java.math.BigDecimal;
import java.time.Duration;
import java.time.Instant;
import java.util.concurrent.CompletableFuture;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/** 发布端的 JSON 契约、key 和数值精度，不依赖真实 broker。 */
class KafkaTickPublisherTest {

    static final Instant TS = Instant.parse("2026-10-27T13:30:00.123456789Z");
    static final String TOPIC = "market.tick.v1";

    @Test
    void jsonRoundTripKeepsEveryField() {
        Tick tick = new Tick("AAPL", TS, 42L, new BigDecimal("12345.67890123"),
                new BigDecimal("0.00000001"), null);

        String json = TickJsonCodec.encode(tick);

        assertThat(json).contains("\"symbol\":\"AAPL\"")
                .contains("\"ts\":\"2026-10-27T13:30:00.123456789Z\"")
                .contains("\"seq\":42")
                .contains("\"price\":12345.67890123")
                .contains("\"size\":0.00000001")
                .contains("\"side\":null");
        assertThat(TickJsonCodec.decode(json)).isEqualTo(tick);
    }

    @Test
    void sideBSurvivesTheRoundTrip() {
        Tick tick = new Tick("600000.SH", TS, 1L, new BigDecimal("10.5"), new BigDecimal("300"), "B");

        assertThat(TickJsonCodec.decode(TickJsonCodec.encode(tick))).isEqualTo(tick);
    }

    @Test
    void publishesWithSymbolAsKeyAndJsonAsValue() throws Exception {
        @SuppressWarnings("unchecked")
        KafkaTemplate<String, String> template = mock(KafkaTemplate.class);
        CompletableFuture<SendResult<String, String>> completed = CompletableFuture.completedFuture(null);
        when(template.send(anyString(), anyString(), anyString())).thenReturn(completed);
        Tick tick = new Tick("MSFT", TS, 7L, new BigDecimal("100.00000001"),
                new BigDecimal("2.5"), "S");

        KafkaTickPublisher publisher = new KafkaTickPublisher(template, TOPIC,
                Duration.ofSeconds(5), Duration.ofSeconds(5));
        publisher.accept(tick);

        ArgumentCaptor<String> key = ArgumentCaptor.forClass(String.class);
        ArgumentCaptor<String> value = ArgumentCaptor.forClass(String.class);
        verify(template).send(eq(TOPIC), key.capture(), value.capture());
        assertThat(key.getValue()).isEqualTo("MSFT");
        assertThat(TickJsonCodec.decode(value.getValue())).isEqualTo(tick);
        assertThat(publisher.stats().sent()).isEqualTo(1);
        assertThat(publisher.stats().failed()).isZero();
        assertThat(publisher.stats().pending()).isZero();

        publisher.close();
        assertThat(publisher.stats().sent()).isEqualTo(1);
    }
}
