package com.xinwei.kurumistock.config;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import io.micrometer.tracing.Span;
import io.micrometer.tracing.TraceContext;
import io.micrometer.tracing.Tracer;
import jakarta.servlet.ServletException;
import java.util.List;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.slf4j.MDC;
import org.springframework.beans.factory.support.StaticListableBeanFactory;
import org.springframework.boot.test.system.CapturedOutput;
import org.springframework.boot.test.system.OutputCaptureExtension;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;

@ExtendWith(OutputCaptureExtension.class)
class TraceContextFilterTest {

    private static final String TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736";
    private static final String TRACEPARENT = "00-" + TRACE_ID + "-00f067aa0ba902b7-01";

    private final TraceContextFilter filter =
            new TraceContextFilter(new StaticListableBeanFactory().getBeanProvider(Tracer.class));

    @AfterEach
    void clearMdc() {
        MDC.clear();
    }

    @Test
    void keepsValidTraceIdInMdcAndResponseHeader() throws Exception {
        MockHttpServletRequest request = new MockHttpServletRequest();
        request.addHeader("traceparent", TRACEPARENT);
        MockHttpServletResponse response = new MockHttpServletResponse();
        AtomicReference<String> seen = new AtomicReference<>();

        filter.doFilter(request, response, (req, res) -> seen.set(MDC.get("trace_id")));

        assertThat(seen.get()).isEqualTo(TRACE_ID);
        assertThat(response.getHeader("X-Trace-Id")).isEqualTo(TRACE_ID);
        assertThat(MDC.get("trace_id")).isNull();
    }

    @Test
    void prefersCurrentSpanSoLogsAndExportedTracesMatch() throws Exception {
        Tracer tracer = mock(Tracer.class);
        Span span = mock(Span.class);
        TraceContext context = mock(TraceContext.class);
        when(tracer.currentSpan()).thenReturn(span);
        when(span.context()).thenReturn(context);
        when(context.traceId()).thenReturn("aaaabbbbccccddddeeeeffff00001111");
        StaticListableBeanFactory beans = new StaticListableBeanFactory();
        beans.addBean("tracer", tracer);
        MockHttpServletRequest request = new MockHttpServletRequest();
        request.addHeader("traceparent", TRACEPARENT);
        MockHttpServletResponse response = new MockHttpServletResponse();
        AtomicReference<String> seen = new AtomicReference<>();

        new TraceContextFilter(beans.getBeanProvider(Tracer.class))
                .doFilter(request, response, (req, res) -> seen.set(MDC.get("trace_id")));

        assertThat(seen.get()).isEqualTo("aaaabbbbccccddddeeeeffff00001111");
        assertThat(response.getHeader("X-Trace-Id")).isEqualTo("aaaabbbbccccddddeeeeffff00001111");
    }

    @Test
    void generatesTraceIdWhenHeaderIsMissing() throws Exception {
        MockHttpServletResponse first = new MockHttpServletResponse();
        MockHttpServletResponse second = new MockHttpServletResponse();

        filter.doFilter(new MockHttpServletRequest(), first, (req, res) -> { });
        filter.doFilter(new MockHttpServletRequest(), second, (req, res) -> { });

        assertThat(first.getHeader("X-Trace-Id")).matches("[0-9a-f]{32}");
        assertThat(first.getHeader("X-Trace-Id")).isNotEqualTo(second.getHeader("X-Trace-Id"));
    }

    @ParameterizedTest
    @ValueSource(strings = {
        "",
        "garbage",
        "00-4BF92F3577B34DA6A3CE929D0E0E4736-00f067aa0ba902b7-01",
        "01-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01",
        "00-00000000000000000000000000000000-00f067aa0ba902b7-01",
        "00-4bf92f3577b34da6a3ce929d0e0e4736-0000000000000000-01",
        "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01-extra",
        "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01\n{\"level\":\"ERROR\"}",
    })
    void replacesInvalidHeader(String header) {
        String traceId = TraceContextFilter.resolveTraceId(List.of(header));
        assertThat(traceId).matches("[0-9a-f]{32}").isNotEqualTo(TRACE_ID);
    }

    @Test
    void treatsRepeatedHeaderAsMissing() {
        String traceId = TraceContextFilter.resolveTraceId(List.of(TRACEPARENT, TRACEPARENT));
        assertThat(traceId).isNotEqualTo(TRACE_ID);
    }

    @Test
    void logsRequestWithoutQueryString(CapturedOutput output) throws Exception {
        MockHttpServletRequest request = new MockHttpServletRequest("GET", "/api/orders");
        request.setQueryString("secret=abc123");
        MockHttpServletResponse response = new MockHttpServletResponse();
        response.setStatus(404);

        filter.doFilter(request, response, (req, res) -> { });

        assertThat(output).contains("method=GET path=/api/orders status=404");
        assertThat(output).doesNotContain("abc123");
    }

    @Test
    void clearsMdcWhenChainThrows() {
        MockHttpServletRequest request = new MockHttpServletRequest();
        request.addHeader("traceparent", TRACEPARENT);

        assertThatThrownBy(() -> filter.doFilter(request, new MockHttpServletResponse(), (req, res) -> {
            throw new ServletException("boom");
        })).isInstanceOf(ServletException.class);

        assertThat(MDC.get("trace_id")).isNull();
    }
}
