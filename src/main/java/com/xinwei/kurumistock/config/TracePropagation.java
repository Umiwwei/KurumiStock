package com.xinwei.kurumistock.config;

import io.micrometer.tracing.Span;
import io.micrometer.tracing.Tracer;
import io.micrometer.tracing.propagation.Propagator;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.slf4j.MDC;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;

import java.util.HashMap;
import java.util.Map;

/**
 * W3C Trace Context 的注入与提取（ADR 0020、ADR 0021）：把当前 span 的 {@code traceparent} 带进 Kafka header
 * 和 RocketMQ 用户属性，消费端再按它把 span 接在同一个 trace 上。
 *
 * <p>{@link Tracer} 和 {@link Propagator} 都用 {@link ObjectProvider} 取：没有 tracing 的环境不能因为缺 bean
 * 启动失败，传播功能整体降级成空操作。OTel 桥的 {@code OtelPropagator} 由 Boot 的
 * {@code OpenTelemetryTracingAutoConfiguration} 装配，这里不自己创建。
 *
 * <p>非法 traceparent 不能让业务链路失败：W3C propagator 解析失败时返回没有父上下文的 builder，这里再兜底
 * try/catch，两种情况都按新根 span 处理。
 */
@Component
public class TracePropagation {

    private static final Logger log = LoggerFactory.getLogger(TracePropagation.class);

    /** W3C Trace Context 的字段名，Kafka header 和 RocketMQ 用户属性都用它（RocketMQ 只允许这种字符）。 */
    public static final String TRACEPARENT = "traceparent";

    private final ObjectProvider<Tracer> tracerProvider;
    private final ObjectProvider<Propagator> propagatorProvider;

    public TracePropagation(ObjectProvider<Tracer> tracerProvider, ObjectProvider<Propagator> propagatorProvider) {
        this.tracerProvider = tracerProvider;
        this.propagatorProvider = propagatorProvider;
    }

    /**
     * 当前 span 的 {@code traceparent}，用于写入消息头。
     *
     * @return 没有 tracing、当前没有 span 或注入失败时返回 null（调用方就不写消息头，消费者会开新 trace）
     */
    public String currentTraceParent() {
        Tracer tracer = tracerProvider.getIfAvailable();
        Propagator propagator = propagatorProvider.getIfAvailable();
        if (tracer == null || propagator == null) {
            return null;
        }
        Span span = tracer.currentSpan();
        if (span == null) {
            return null;
        }
        Map<String, String> carrier = new HashMap<>();
        try {
            propagator.inject(span.context(), carrier, (c, key, value) -> c.put(key, value));
        } catch (RuntimeException e) {
            log.debug("注入 traceparent 失败，消息里将不带 trace 上下文：{}", e.getMessage());
            return null;
        }
        String traceParent = carrier.get(TRACEPARENT);
        return traceParent == null || traceParent.isEmpty() ? null : traceParent;
    }

    /**
     * 在消费线程上开一个 CONSUMER span，并让它在当前线程里生效。
     *
     * <p>traceParent 非空时先提取远端父上下文，开出来的 span 沿用消息里的 trace id；为空或非法时开新根 span。
     * 调用方用 try-with-resources 包住处理逻辑，close 时恢复 MDC、关闭作用域、end span。
     *
     * @param traceParent 消息里带的 traceparent，可以为 null 或非法值
     * @param spanName    span 名（一批消息一个，例如 market.tick.write）
     */
    public ConsumerSpan startConsumerSpan(String traceParent, String spanName) {
        Active active = activate(tracerProvider.getIfAvailable(), Span.Kind.CONSUMER, traceParent, spanName);
        return new ConsumerSpan(active);
    }

    /**
     * 在回放发布线程上开一个 PRODUCER span，让 {@code KafkaTickPublisher} 的每一条消息都注入同一个 traceparent。
     * span 数量随回放次数增长，不随 Tick 笔数增长。
     */
    public ProducerSpan startProducerSpan(String spanName) {
        Active active = activate(tracerProvider.getIfAvailable(), Span.Kind.PRODUCER, null, spanName);
        return new ProducerSpan(active);
    }

    /** 开 span 并让它成为当前 span；没有 Tracer 时返回没有 span 的空作用域。 */
    private Active activate(Tracer tracer, Span.Kind kind, String traceParent, String spanName) {
        if (tracer == null) {
            return new Active(null, null, MDC.get(TraceContextFilter.MDC_KEY));
        }
        Span.Builder builder = null;
        Propagator propagator = propagatorProvider.getIfAvailable();
        if (traceParent != null && !traceParent.isBlank() && propagator != null) {
            try {
                builder = propagator.extract(Map.of(TRACEPARENT, traceParent), (carrier, key) -> carrier.get(key));
            } catch (RuntimeException e) {
                log.debug("traceparent 无法解析，按新 trace 处理：{}", e.getMessage());
            }
        }
        if (builder == null) {
            // 没有可用的远端父上下文：按新 span 处理（线程上已有 span 时接在它后面，没有就是新 trace）
            builder = tracer.spanBuilder();
        }
        Span span = builder.name(spanName).kind(kind).start();
        return new Active(span, tracer.withSpan(span), MDC.get(TraceContextFilter.MDC_KEY));
    }

    /** 一次激活需要的三样东西：span、线程作用域、进入前的 MDC trace_id。 */
    private record Active(Span span, Tracer.SpanInScope scope, String previousTraceId) {
    }

    /** 一段激活中的 span：close 时恢复进入前的 MDC、关闭作用域，再 end span。 */
    public static class SpanScope implements AutoCloseable {

        private final Span span;
        private final Tracer.SpanInScope scope;
        private final String previousTraceId;
        private final String traceId;
        private boolean closed;

        private SpanScope(Active active) {
            this.span = active.span();
            this.scope = active.scope();
            this.previousTraceId = active.previousTraceId();
            this.traceId = span == null ? null : span.context().traceId();
            if (traceId != null && !traceId.isEmpty()) {
                MDC.put(TraceContextFilter.MDC_KEY, traceId);
            }
        }

        /** 当前 span 的 trace id；没有 tracing 时为 null。 */
        public String traceId() {
            return traceId;
        }

        /** 当前 span；没有 tracing 时为 null，调用方打属性前先看这里或用 {@link #tag}。 */
        public Span span() {
            return span;
        }

        /** 给 span 加字符串属性；span 不存在时什么也不做。 */
        public void tag(String key, String value) {
            if (span != null && value != null) {
                span.tag(key, value);
            }
        }

        /** 给 span 加数值属性；span 不存在时什么也不做。 */
        public void tag(String key, long value) {
            if (span != null) {
                span.tag(key, value);
            }
        }

        @Override
        public void close() {
            if (closed) {
                return;
            }
            closed = true;
            // 先恢复 MDC，避免把外层（例如 HTTP 请求）的 trace_id 清掉；再关作用域、最后 end span
            if (previousTraceId == null) {
                MDC.remove(TraceContextFilter.MDC_KEY);
            } else {
                MDC.put(TraceContextFilter.MDC_KEY, previousTraceId);
            }
            if (scope != null) {
                scope.close();
            }
            if (span != null) {
                span.end();
            }
        }
    }

    /** 消费端 span 作用域（Kafka 一批、RocketMQ 一条消息）。close 行为见 {@link SpanScope}。 */
    public static final class ConsumerSpan extends SpanScope {

        private ConsumerSpan(Active active) {
            super(active);
        }
    }

    /** 回放发布线程上的 PRODUCER span 作用域。close 行为见 {@link SpanScope}。 */
    public static final class ProducerSpan extends SpanScope {

        private ProducerSpan(Active active) {
            super(active);
        }
    }
}
