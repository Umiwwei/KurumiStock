"""OpenTelemetry（ADR 0020）。配了 OTEL_EXPORTER_OTLP_ENDPOINT 才启用，否则什么也不做。

Trace ID 只有一个来源，就是 trace_context.py：这里的 IdGenerator 沿用它，所以日志、响应头和 Trace 是同一个 ID，
chat_turn 也是真正的根 span。不依赖 OTel 的当前上下文，span 显式传递：它跨不过 SSE 的 yield。

写进 span 的内容和 docs/security.md 的约定一致：工具结果不进来（调用方已经去掉），记忆换成占位符，令牌不进任何通道。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.id_generator import RandomIdGenerator
from opentelemetry.trace import SpanKind, Status, StatusCode

from .metrics import AgentMetrics, noop_metrics
from .trace_context import current_trace_id
from .tracing import Span, Tracer

log = logging.getLogger(__name__)

SERVICE_NAME = "kurumi-agent"
# 超长内容截断并打标，后端对单个属性的长度也有上限
MAX_CONTENT_CHARS = 32_000


class RequestTraceIdGenerator(RandomIdGenerator):
    """根 span 沿用这次请求的 Trace ID；不在请求里（比如启动时）才随机生成。"""

    def generate_trace_id(self) -> int:
        trace_id = current_trace_id()
        return int(trace_id, 16) if trace_id else super().generate_trace_id()


def _attribute(value: Any) -> Any:
    """OTel 属性只接受标量和标量列表，其他的转成 JSON。"""
    if isinstance(value, str | bool | int | float):
        return value
    if isinstance(value, list | tuple) and all(isinstance(v, str) for v in value):
        return list(value)
    if isinstance(value, list | tuple) and all(isinstance(v, int) and not isinstance(v, bool) for v in value):
        return list(value)
    return json.dumps(value, ensure_ascii=False, default=str)


class OtelSpan:
    def __init__(self, tracer: trace.Tracer, span: trace.Span, capture_content: bool):
        self._tracer = tracer
        self._span = span
        self._capture_content = capture_content

    @property
    def span_id(self) -> str:
        """发给下游的 traceparent 用这个作 parent，Java 的 span 才能挂在它下面。"""
        return format(self._span.get_span_context().span_id, "016x")

    def _set_content(self, key: str, value: Any) -> None:
        if not self._capture_content or value is None:
            return
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
        if len(text) > MAX_CONTENT_CHARS:
            text = text[:MAX_CONTENT_CHARS]
            self._span.set_attribute("kurumi.content.truncated", True)
        self._span.set_attribute(key, text)

    def child(self, name: str, kind: str, **fields: Any) -> Span:
        try:
            parent = trace.set_span_in_context(self._span, otel_context.Context())
            attributes: dict[str, Any] = {}
            span_name, span_kind, content_key = name, SpanKind.INTERNAL, None
            if kind == "generation":
                model = fields.get("model") or "unknown"
                span_name, span_kind, content_key = f"chat {model}", SpanKind.CLIENT, "gen_ai.input.messages"
                attributes = {"gen_ai.operation.name": "chat", "gen_ai.request.model": model}
                max_tokens = (fields.get("model_parameters") or {}).get("max_tokens")
                if max_tokens is not None:
                    attributes["gen_ai.request.max_tokens"] = max_tokens
            elif kind == "tool":
                span_name, span_kind = f"execute_tool {name}", SpanKind.CLIENT
                content_key = "gen_ai.tool.call.arguments"
                attributes = {"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": name}
            for key, value in (fields.get("metadata") or {}).items():
                if value is not None:
                    attributes[f"kurumi.{key}"] = _attribute(value)
            span = self._tracer.start_span(span_name, context=parent, kind=span_kind, attributes=attributes)
            child = OtelSpan(self._tracer, span, self._capture_content)
            if content_key is not None:
                child._set_content(content_key, fields.get("input"))
            return child
        except Exception:  # noqa: BLE001 — 追踪出错不影响对话
            log.warning("OTel 记录失败", exc_info=True)
            from .tracing import NoopTracer

            return NoopTracer().turn()

    def end(self, **fields: Any) -> None:
        try:
            operation_output = "gen_ai.output.messages" if "usage_details" in fields else "kurumi.output"
            self._set_content(operation_output, fields.get("output"))
            usage = fields.get("usage_details") or {}
            for field, key in (("input", "gen_ai.usage.input_tokens"), ("output", "gen_ai.usage.output_tokens"),
                               ("cache_read", "gen_ai.usage.cache_read.input_tokens")):
                if field in usage:
                    self._span.set_attribute(key, usage[field])
            for key, value in (fields.get("metadata") or {}).items():
                if value is not None:
                    self._span.set_attribute(f"kurumi.{key}", _attribute(value))
            level, message = fields.get("level"), fields.get("status_message")
            if level is not None:
                self._span.set_attribute("kurumi.level", level)
            if message is not None:
                self._span.set_attribute("kurumi.status_message", message)
            if level == "ERROR":
                self._span.set_status(Status(StatusCode.ERROR, message))
        except Exception:  # noqa: BLE001
            log.warning("OTel 记录失败", exc_info=True)
        finally:
            self._span.end()


class OtelTracer:
    def __init__(self, tracer: trace.Tracer, *, capture_content: bool = True):
        self._tracer = tracer
        self._capture_content = capture_content

    def turn(self, *, user_id: int, conversation_id: str, prompt_ref: str, input: str) -> Span:
        try:
            # 空的 Context：显式不继承任何当前 span，这一轮就是根
            span = self._tracer.start_span(
                "chat_turn", context=otel_context.Context(), kind=SpanKind.INTERNAL,
                attributes={"gen_ai.operation.name": "invoke_agent", "gen_ai.conversation.id": conversation_id,
                            "user.id": str(user_id), "kurumi.prompt": prompt_ref})
            result = OtelSpan(self._tracer, span, self._capture_content)
            result._set_content("kurumi.input", input)
            return result
        except Exception:  # noqa: BLE001
            log.warning("OTel 记录失败", exc_info=True)
            from .tracing import NoopTracer

            return NoopTracer().turn()


@dataclass
class Telemetry:
    tracer: Tracer | None
    metrics: AgentMetrics
    shutdown: Callable[[], None]


def disabled() -> Telemetry:
    return Telemetry(None, noop_metrics(), lambda: None)


def create_telemetry(endpoint: str | None, *, capture_content: bool = True, version: str = "") -> Telemetry:
    """endpoint 是 OTLP/HTTP 的基础地址（Collector）。导出在后台批量进行，后端挂了也不影响对话。"""
    if not endpoint:
        return disabled()
    base = endpoint.rstrip("/")
    tracer_provider = None
    try:
        resource = Resource.create({"service.name": SERVICE_NAME, "service.version": version})
        tracer_provider = TracerProvider(resource=resource, id_generator=RequestTraceIdGenerator())
        tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{base}/v1/traces")))
        meter_provider = MeterProvider(resource=resource, metric_readers=[
            PeriodicExportingMetricReader(OTLPMetricExporter(endpoint=f"{base}/v1/metrics"))])
    except Exception:  # noqa: BLE001 — 观测是辅助功能，初始化失败不能拖垮对话
        log.warning("OTel 初始化失败，不采集", exc_info=True)
        # 先创建的 tracer_provider 已经起了导出线程
        if tracer_provider is not None:
            tracer_provider.shutdown()
        return disabled()

    def shutdown() -> None:
        for provider in (tracer_provider, meter_provider):
            try:
                provider.shutdown()
            except Exception:  # noqa: BLE001
                log.warning("OTel 关闭失败", exc_info=True)

    # 不设成全局 provider：Langfuse 的 SDK 也会用全局的，两边互不影响；第 4 步删掉 Langfuse 后也不需要全局
    return Telemetry(OtelTracer(tracer_provider.get_tracer(SERVICE_NAME), capture_content=capture_content),
                     AgentMetrics(meter_provider.get_meter(SERVICE_NAME)), shutdown)
