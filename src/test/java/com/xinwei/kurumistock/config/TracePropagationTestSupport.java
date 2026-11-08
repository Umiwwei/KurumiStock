package com.xinwei.kurumistock.config;

import io.micrometer.tracing.Tracer;
import io.micrometer.tracing.otel.bridge.OtelCurrentTraceContext;
import io.micrometer.tracing.otel.bridge.OtelPropagator;
import io.micrometer.tracing.otel.bridge.OtelTracer;
import io.micrometer.tracing.propagation.Propagator;
import io.opentelemetry.api.trace.propagation.W3CTraceContextPropagator;
import io.opentelemetry.context.propagation.ContextPropagators;
import io.opentelemetry.sdk.trace.SdkTracerProvider;
import io.opentelemetry.sdk.trace.samplers.Sampler;
import org.springframework.beans.factory.support.StaticListableBeanFactory;

/**
 * 不启动 Spring 时用真实的 OTel SDK 对象构造 {@link TracePropagation}（测试用）。
 * <p>
 * 项目没有依赖 micrometer-tracing-test，这里直接拼 OTel 桥的 {@code OtelTracer} / {@code OtelPropagator}，
 * 和 Boot 自动配置装出来的那套是同样两个类。
 */
public final class TracePropagationTestSupport {

    private TracePropagationTestSupport() {
    }

    /** 采样全开的真实 OTel tracer + W3C propagator，套在 {@link TracePropagation} 里。 */
    public static TracePropagation newTracePropagation() {
        SdkTracerProvider tracerProvider = SdkTracerProvider.builder().setSampler(Sampler.alwaysOn()).build();
        io.opentelemetry.api.trace.Tracer otelTracer = tracerProvider.get("trace-propagation-test");
        OtelTracer tracer = new OtelTracer(otelTracer, new OtelCurrentTraceContext(), event -> { });
        OtelPropagator propagator = new OtelPropagator(
                ContextPropagators.create(W3CTraceContextPropagator.getInstance()), otelTracer);
        StaticListableBeanFactory beans = new StaticListableBeanFactory();
        beans.addBean("tracer", tracer);
        beans.addBean("propagator", propagator);
        return new TracePropagation(beans.getBeanProvider(Tracer.class), beans.getBeanProvider(Propagator.class));
    }
}
