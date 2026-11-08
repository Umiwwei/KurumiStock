package com.xinwei.kurumistock.config;

import com.xinwei.kurumistock.support.IntegrationTest;
import io.micrometer.tracing.Span;
import io.micrometer.tracing.Tracer;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.NullSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.slf4j.MDC;
import org.springframework.beans.factory.annotation.Autowired;

import java.util.regex.Matcher;
import java.util.regex.Pattern;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * {@link TracePropagation} 接的是 Boot 自动配置的 Micrometer Tracer 和 OTel 桥的 Propagator（ADR 0020），
 * 验证消息头里的 traceparent 能注入/提取，消费端 span 沿用消息里的 trace id 并把 trace id 写进 MDC。
 */
class TracePropagationIT extends IntegrationTest {

    private static final String TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736";
    private static final String TRACE_PARENT = "00-" + TRACE_ID + "-00f067aa0ba902b7-01";
    private static final Pattern TRACEPARENT =
            Pattern.compile("00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}");

    @Autowired Tracer tracer;
    @Autowired TracePropagation tracePropagation;

    @AfterEach
    void clearMdc() {
        MDC.clear();
    }

    @Test
    void currentTraceParentRoundTripsTheCurrentTraceId() {
        Span span = tracer.spanBuilder().name("test.publish").kind(Span.Kind.PRODUCER).start();
        try (Tracer.SpanInScope ignored = tracer.withSpan(span)) {
            String traceParent = tracePropagation.currentTraceParent();

            assertThat(traceParent).isNotNull();
            Matcher matcher = TRACEPARENT.matcher(traceParent);
            assertThat(matcher.matches()).as("是合法的 W3C traceparent：%s", traceParent).isTrue();
            assertThat(matcher.group(1)).isEqualTo(span.context().traceId());
        } finally {
            span.end();
        }
    }

    @Test
    void noCurrentSpanMeansNoTraceParent() {
        assertThat(tracePropagation.currentTraceParent()).isNull();
    }

    @Test
    void consumerSpanContinuesRemoteTraceAndSetsMdc() {
        try (TracePropagation.ConsumerSpan span = tracePropagation.startConsumerSpan(TRACE_PARENT, "message.process")) {
            assertThat(span.span()).isNotNull();
            assertThat(span.traceId()).isEqualTo(TRACE_ID);
            assertThat(span.span().context().traceId()).isEqualTo(TRACE_ID);
            assertThat(MDC.get(TraceContextFilter.MDC_KEY)).isEqualTo(TRACE_ID);
        }

        assertThat(MDC.get(TraceContextFilter.MDC_KEY)).isNull();
    }

    @Test
    void producerTraceParentIsTheParentOfConsumerSpan() {
        Span producer = tracer.spanBuilder().name("test.publish").kind(Span.Kind.PRODUCER).start();
        String traceParent;
        try (Tracer.SpanInScope ignored = tracer.withSpan(producer)) {
            traceParent = tracePropagation.currentTraceParent();
        } finally {
            producer.end();
        }

        try (TracePropagation.ConsumerSpan span =
                     tracePropagation.startConsumerSpan(traceParent, "message.process")) {
            assertThat(span.traceId()).isEqualTo(producer.context().traceId());
            assertThat(MDC.get(TraceContextFilter.MDC_KEY)).isEqualTo(producer.context().traceId());
        }
    }

    @ParameterizedTest
    @NullSource
    @ValueSource(strings = {
        "",
        "garbage",
        "00-00000000000000000000000000000000-00f067aa0ba902b7-01",
        "00-" + TRACE_ID + "-0000000000000000-01",
        "00-4BF92F3577B34DA6A3CE929D0E0E4736-00f067aa0ba902b7-01",
        "00-" + TRACE_ID + "-00f067aa0ba902b7-01-extra",
    })
    void invalidTraceParentStartsNewTrace(String traceParent) {
        try (TracePropagation.ConsumerSpan span = tracePropagation.startConsumerSpan(traceParent, "message.process")) {
            assertThat(span.traceId()).matches("[0-9a-f]{32}").isNotEqualTo(TRACE_ID);
            assertThat(MDC.get(TraceContextFilter.MDC_KEY)).isEqualTo(span.traceId());
        }

        assertThat(MDC.get(TraceContextFilter.MDC_KEY)).isNull();
    }

    @Test
    void restoresOuterMdcTraceIdInsteadOfClearingIt() {
        MDC.put(TraceContextFilter.MDC_KEY, "outer-trace");

        try (TracePropagation.ConsumerSpan span = tracePropagation.startConsumerSpan(TRACE_PARENT, "message.process")) {
            assertThat(MDC.get(TraceContextFilter.MDC_KEY)).isEqualTo(TRACE_ID);
        }

        assertThat(MDC.get(TraceContextFilter.MDC_KEY)).isEqualTo("outer-trace");
    }
}
