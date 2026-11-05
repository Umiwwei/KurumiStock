package com.xinwei.kurumistock.config;

import io.micrometer.tracing.Span;
import io.micrometer.tracing.Tracer;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.util.Collections;
import java.util.List;
import java.util.UUID;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.slf4j.MDC;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * 请求关联（ADR 0020）：把这次请求的 Trace ID 写进日志的 MDC（键名 trace_id，和 Agent、nginx 一致）和响应头 X-Trace-Id。
 *
 * <p>ID 取自当前 span，这样日志、响应头和导出的 Trace 是同一个。所以要排在 Spring 的观测过滤器
 * （HIGHEST_PRECEDENCE + 1）之后，在 Spring Security 之前，被拒绝的请求（401/403）和 CORS 预检也带上 ID。
 *
 * <p>没有 span 时才自己解析 traceparent。这个头可能来自浏览器，不可信：格式不对就生成新的，原值不进日志。
 */
@Component
@Order(Ordered.HIGHEST_PRECEDENCE + 2)
public class TraceContextFilter extends OncePerRequestFilter {

    private static final Logger log = LoggerFactory.getLogger(TraceContextFilter.class);

    public static final String TRACE_ID_HEADER = "X-Trace-Id";
    static final String TRACEPARENT_HEADER = "traceparent";
    static final String MDC_KEY = "trace_id";

    private static final Pattern TRACEPARENT = Pattern.compile("00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}");
    private static final String INVALID_TRACE_ID = "0".repeat(32);
    private static final String INVALID_PARENT_ID = "0".repeat(16);

    private final ObjectProvider<Tracer> tracer;

    public TraceContextFilter(ObjectProvider<Tracer> tracer) {
        this.tracer = tracer;
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        String traceId = currentTraceId();
        if (traceId == null) {
            traceId = resolveTraceId(Collections.list(request.getHeaders(TRACEPARENT_HEADER)));
        }
        response.setHeader(TRACE_ID_HEADER, traceId);
        long startNanos = System.nanoTime();
        try (MDC.MDCCloseable ignored = MDC.putCloseable(MDC_KEY, traceId)) {
            try {
                chain.doFilter(request, response);
            } finally {
                // 普通请求不打别的日志，没有这一行就查不到一个 Trace ID 经过了 Java。不记查询参数和请求头
                log.info("请求结束 method={} path={} status={} duration_ms={}", request.getMethod(),
                        request.getRequestURI(), response.getStatus(), (System.nanoTime() - startNanos) / 1_000_000);
            }
        }
    }

    private String currentTraceId() {
        Tracer available = tracer.getIfAvailable();
        Span span = available == null ? null : available.currentSpan();
        String traceId = span == null ? null : span.context().traceId();
        return traceId == null || traceId.isEmpty() ? null : traceId;
    }

    /** 重复的 traceparent 按规范无效，当作没有。 */
    static String resolveTraceId(List<String> headers) {
        if (headers.size() == 1) {
            Matcher matcher = TRACEPARENT.matcher(headers.get(0));
            if (matcher.matches()
                    && !INVALID_TRACE_ID.equals(matcher.group(1))
                    && !INVALID_PARENT_ID.equals(matcher.group(2))) {
                return matcher.group(1);
            }
        }
        return UUID.randomUUID().toString().replace("-", "");
    }
}
