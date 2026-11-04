package com.xinwei.kurumistock.config;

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
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * 请求关联（ADR 0020 第 1 步）：沿用请求头 traceparent 里的 Trace ID，写进日志的 MDC 和响应头 X-Trace-Id。
 *
 * <p>请求头可能来自浏览器，不可信：格式不对就生成新的，原值不进日志。优先级最高，
 * Spring Security 拒绝的请求（401/403）和 CORS 预检也带上 ID。接入 OTel（第 2 步）时由它替换。
 */
@Component
@Order(Ordered.HIGHEST_PRECEDENCE)
public class TraceContextFilter extends OncePerRequestFilter {

    private static final Logger log = LoggerFactory.getLogger(TraceContextFilter.class);

    public static final String TRACE_ID_HEADER = "X-Trace-Id";
    static final String TRACEPARENT_HEADER = "traceparent";
    static final String MDC_KEY = "trace_id";

    private static final Pattern TRACEPARENT = Pattern.compile("00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}");
    private static final String INVALID_TRACE_ID = "0".repeat(32);
    private static final String INVALID_PARENT_ID = "0".repeat(16);

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        String traceId = resolveTraceId(Collections.list(request.getHeaders(TRACEPARENT_HEADER)));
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
