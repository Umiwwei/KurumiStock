package com.xinwei.kurumistock.config;

import io.micrometer.tracing.Span;
import io.micrometer.tracing.Tracer;
import io.micrometer.tracing.propagation.Propagator;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.NullSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.slf4j.MDC;
import org.springframework.beans.factory.support.StaticListableBeanFactory;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * {@link TracePropagation} 的降级行为：没有 Tracer / Propagator 时整个传播链路是空操作，
 * 不能因为观测组件缺失让消息收发失败。真实 OTel 对象的行为见 {@link TracePropagationIT}。
 */
class TracePropagationTest {

    private final TracePropagation noTracing = new TracePropagation(
            new StaticListableBeanFactory().getBeanProvider(Tracer.class),
            new StaticListableBeanFactory().getBeanProvider(Propagator.class));

    @AfterEach
    void clearMdc() {
        MDC.clear();
    }

    @Test
    void noTracerMeansNoTraceParent() {
        assertThat(noTracing.currentTraceParent()).isNull();
    }

    @Test
    void noTracerStillReturnsUsableScopeAndKeepsOuterMdc() {
        MDC.put(TraceContextFilter.MDC_KEY, "outer-trace");

        try (TracePropagation.ConsumerSpan span =
                     noTracing.startConsumerSpan("00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01", "message.process")) {
            assertThat(span.span()).isNull();
            assertThat(span.traceId()).isNull();
            assertThat(MDC.get(TraceContextFilter.MDC_KEY)).isEqualTo("outer-trace");
        }

        assertThat(MDC.get(TraceContextFilter.MDC_KEY)).isEqualTo("outer-trace");
    }

    @Test
    void producerSpanWithoutTracerIsNoop() {
        try (TracePropagation.ProducerSpan span = noTracing.startProducerSpan("market.tick.publish")) {
            assertThat(span.span()).isNull();
            assertThat(span.traceId()).isNull();
        }
    }

    @ParameterizedTest
    @NullSource
    @ValueSource(strings = {"", "garbage"})
    void noTracerAcceptsAnyTraceParent(String traceParent) {
        try (TracePropagation.ConsumerSpan span = noTracing.startConsumerSpan(traceParent, "message.process")) {
            assertThat(span.span()).isNull();
        }
        assertThat(MDC.get(TraceContextFilter.MDC_KEY)).isNull();
    }
}
