"""Agent 的指标（ADR 0020 第 4 条）。

指标名和属性名只写在这个文件里：GenAI 语义约定还在 Development 状态，改名时只动这里。

标签必须是有限集合。user_id、conversation_id、股票代码只放在 Trace 属性上，不能进这里。
这些指标由 SDK 直接上报，不从 span 推导，所以不受 Trace 采样影响。
"""

from __future__ import annotations

import asyncio
import functools
import logging
import re
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from opentelemetry.metrics import Meter, NoOpMeter

from .budget import Prices, usage_cost
from .model import ChatModel, ModelError, ModelResponse, ModelUsage, TextDelta
from .tools.registry import ToolSpec

# 默认桶到 10 秒为止，也分不出 TPOT 的毫秒差异，所以每类都显式给桶
_SECONDS = (0.05, 0.1, 0.25, 0.5, 1, 2, 3, 5, 8, 13, 21, 34, 55, 89, 144, 300)
_TOKEN_SECONDS = (0.001, 0.002, 0.005, 0.01, 0.015, 0.02, 0.03, 0.05, 0.075, 0.1, 0.2, 0.5, 1)
_COUNTS = (0, 1, 2, 3, 4, 5, 6, 8, 10, 15, 20, 30, 50, 100)
# 缓存命中率是 0..1 的比例，桶按 10% 一档
_RATIOS = (0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1)

_SSE_EVENT = re.compile(r"^event: (\S+)", re.MULTILINE)
_SSE_KINDS = frozenset({"meta", "delta", "tool_call", "tool_result", "progress", "snapshot", "done", "error"})

_model_operation: ContextVar[str] = ContextVar("model_operation", default="chat")

log = logging.getLogger(__name__)


def _best_effort(record: Callable[..., None]) -> Callable[..., None]:
    """指标是辅助功能：记录失败只写日志。这些方法在预算记账之前、模型流和 SSE 流当中被调用，不能往外抛。"""

    @functools.wraps(record)
    def wrapper(*args: Any, **kwargs: Any) -> None:
        try:
            record(*args, **kwargs)
        except Exception:  # noqa: BLE001
            log.warning("指标记录失败", exc_info=True)

    return wrapper


@contextmanager
def model_operation(name: str) -> Iterator[None]:
    """标记这段代码里的模型调用属于什么操作。记忆抽取在回答结束后才跑，不能和对话混在一起统计。"""
    token = _model_operation.set(name)
    try:
        yield
    finally:
        _model_operation.reset(token)


class AgentMetrics:
    def __init__(self, meter: Meter):
        def seconds(name: str, description: str, buckets: tuple[float, ...] = _SECONDS) -> Any:
            return meter.create_histogram(name, unit="s", description=description,
                                          explicit_bucket_boundaries_advisory=list(buckets))

        def count(name: str, description: str) -> Any:
            return meter.create_histogram(name, description=description,
                                          explicit_bucket_boundaries_advisory=list(_COUNTS))

        self._inference_duration = seconds("gen_ai.client.inference.duration", "一次模型调用的耗时")
        self._time_to_first_chunk = seconds("gen_ai.client.inference.time_to_first_chunk",
                                            "发出模型请求到首个 chunk；工具调用参数也算 chunk")
        # 标准里只有服务端的 TPOT，这是客户端测的自定义指标
        self._time_per_output_token = seconds("kurumi.llm.time_per_output_token",
                                              "（末 chunk − 首 chunk）/（输出 token − 1）", _TOKEN_SECONDS)
        self._input_tokens = meter.create_counter("gen_ai.client.inference.usage.input_tokens", unit="{token}")
        self._output_tokens = meter.create_counter("gen_ai.client.inference.usage.output_tokens", unit="{token}")
        self._cached_tokens = meter.create_counter("gen_ai.client.inference.usage.cache_read.input_tokens",
                                                   unit="{token}")
        # 只看绝对值分不清是请求变长了还是命中变好了，所以另记一个比例
        self._cache_hit_ratio = meter.create_histogram(
            "kurumi.llm.cache_hit_ratio", unit="1",
            description="一次模型调用的缓存命中输入 token / 输入 token（供应商 prompt cache）",
            explicit_bucket_boundaries_advisory=list(_RATIOS))
        self._cost = meter.create_counter("kurumi.llm.cost", unit="{CNY}", description="按配置的单价估算的费用")

        self._turn_time_to_first_delta = seconds("kurumi.agent.turn.time_to_first_delta",
                                                 "本轮开始（检索之前）到首次发出 delta，主要 SLO 指标")
        self._turn_duration = seconds("kurumi.agent.turn.duration", "一轮对话的耗时，到发出终态事件为止")
        self._turn_model_calls = count("kurumi.agent.turn.model_calls", "一轮的模型调用数")
        self._turn_tool_calls = count("kurumi.agent.turn.tool_calls", "一轮的工具调用数")
        self._turn_continuations = count("kurumi.agent.turn.continuations", "一轮的续写次数")
        self._turn_index = count("kurumi.agent.conversation.turn_index", "这一轮是会话的第几轮")

        self._sse_events = meter.create_counter("kurumi.sse.events", description="发出的 SSE 事件数，不含心跳")
        self._sse_streams = meter.create_counter("kurumi.sse.streams", description="结束的事件流，按结果分")
        self._sse_resumes = meter.create_counter("kurumi.sse.resumes", description="断线重连次数")
        self._sse_max_gap = seconds("kurumi.sse.max_gap", "一条事件流里相邻事件的最大间隔，不含心跳")
        self._sse_queue_backlog = count("kurumi.sse.queue_backlog", "任务事件流取事件时队列里还积压多少条")

        self._client_time_to_first_delta = seconds("kurumi.client.time_to_first_delta",
                                                   "前端发出请求到处理首个 delta，由前端上报")

    @_best_effort
    def record_model_call(self, *, model: str, provider: str, duration_s: float, response: ModelResponse | None,
                          cost: float = 0.0, error: str | None = None) -> None:
        attributes = {"gen_ai.operation.name": _model_operation.get(), "gen_ai.request.model": model,
                      "gen_ai.provider.name": provider}
        if error is not None:
            self._inference_duration.record(duration_s, {**attributes, "error.type": error})
            return
        self._inference_duration.record(duration_s, attributes)
        if response is None:
            return
        usage = response.usage
        self._input_tokens.add(usage.input_tokens, attributes)
        self._output_tokens.add(usage.output_tokens, attributes)
        self._cached_tokens.add(usage.cached_tokens, attributes)
        if usage.input_tokens > 0:
            # cached_tokens 是 input_tokens 的子集；供应商返回异常时夹到 0..1，比例才不会越界
            cached = min(usage.cached_tokens, usage.input_tokens)
            self._cache_hit_ratio.record(cached / usage.input_tokens, attributes)
        if cost > 0:
            self._cost.add(cost, attributes)
        first, last = response.first_chunk_s, response.last_chunk_s
        if first is None:
            return
        self._time_to_first_chunk.record(first, attributes)
        # 拿不到 usage 或只有一个 token 时算不出来。纯工具调用打标，它的节奏和正文不同
        if last is not None and usage.output_tokens > 1:
            output_type = "tool_calls" if response.tool_calls and not response.text else "text"
            self._time_per_output_token.record((last - first) / (usage.output_tokens - 1),
                                               {**attributes, "gen_ai.output.type": output_type})

    @_best_effort
    def record_turn(self, *, stop: str, prompt: str, duration_s: float, time_to_first_delta_s: float | None,
                    model_calls: int, tool_calls: int, continuations: int, turn_index: int | None) -> None:
        attributes = {"kurumi.stop": stop, "kurumi.prompt": prompt}
        self._turn_duration.record(duration_s, attributes)
        if time_to_first_delta_s is not None:
            self._turn_time_to_first_delta.record(time_to_first_delta_s, {"kurumi.prompt": prompt})
        self._turn_model_calls.record(model_calls, attributes)
        self._turn_tool_calls.record(tool_calls, attributes)
        self._turn_continuations.record(continuations, attributes)
        if turn_index is not None:
            self._turn_index.record(turn_index)

    @_best_effort
    def record_sse_event(self, route: str, kind: str) -> None:
        self._sse_events.add(1, {"kurumi.route": route, "kurumi.sse.event": kind if kind in _SSE_KINDS else "other"})

    @_best_effort
    def record_sse_stream(self, route: str, outcome: str, max_gap_s: float) -> None:
        attributes = {"kurumi.route": route, "kurumi.sse.outcome": outcome}
        self._sse_streams.add(1, attributes)
        self._sse_max_gap.record(max_gap_s, attributes)

    @_best_effort
    def record_sse_resume(self, route: str) -> None:
        self._sse_resumes.add(1, {"kurumi.route": route})

    @_best_effort
    def record_sse_queue_backlog(self, size: int) -> None:
        self._sse_queue_backlog.record(size)

    @_best_effort
    def record_client_time_to_first_delta(self, seconds: float) -> None:
        self._client_time_to_first_delta.record(seconds)


def noop_metrics() -> AgentMetrics:
    return AgentMetrics(NoOpMeter("kurumi-agent"))


class MeteredModel:
    """记录每次模型调用（包括重试的每一次）。放在 ResilientModel 里面，时间才是单次请求的。"""

    def __init__(self, inner: ChatModel, metrics: AgentMetrics, *, provider: str, prices: Prices | None = None):
        self._inner = inner
        self._metrics = metrics
        self._provider = provider
        self._prices = prices
        self.name = inner.name

    async def stream(self, messages: list[dict[str, Any]], tools: list[ToolSpec] | None,
                     max_tokens: int) -> AsyncIterator[TextDelta | ModelResponse]:
        started = time.perf_counter()
        finished = False
        try:
            async for event in self._inner.stream(messages, tools, max_tokens):
                if isinstance(event, ModelResponse):
                    finished = True
                    self._metrics.record_model_call(model=self.name, provider=self._provider,
                                                    duration_s=time.perf_counter() - started, response=event,
                                                    cost=self._cost(event.usage))
                yield event
        except (GeneratorExit, asyncio.CancelledError):
            # 只有耗时：usage 在流结束时才到，中途断开拿不到，这部分 token 模型服务那边已经算了
            if not finished:
                self._metrics.record_model_call(model=self.name, provider=self._provider,
                                                duration_s=time.perf_counter() - started, response=None,
                                                error="cancelled")
            raise
        except ModelError as e:
            self._metrics.record_model_call(model=self.name, provider=self._provider,
                                            duration_s=time.perf_counter() - started, response=None,
                                            error="transient" if e.transient else "permanent")
            raise

    def _cost(self, usage: ModelUsage) -> float:
        # Go 是包月订阅，不算花费，和月度预算同一套规则
        return float(usage_cost(usage, self._prices)) if self._prices is not None else 0.0


async def instrument_sse(events: AsyncIterator[str], metrics: AgentMetrics, route: str) -> AsyncIterator[str]:
    """包一层事件流，统计事件数、最大停顿和结束方式。关闭时把内层生成器也关掉，它的 finally 负责释放资源。"""
    last: float | None = None
    max_gap = 0.0
    outcome = "closed"
    try:
        async for chunk in events:
            match = _SSE_EVENT.search(chunk)
            # 心跳不算事件：算进去的话，模型卡住时停顿就被心跳盖掉了
            if match:
                now = time.perf_counter()
                if last is not None:
                    max_gap = max(max_gap, now - last)
                last = now
                kind = match[1]
                metrics.record_sse_event(route, kind)
                if kind == "done":
                    outcome = "completed"
                elif kind == "error":
                    outcome = "error"
            yield chunk
    except (GeneratorExit, asyncio.CancelledError):
        # 客户端断开时 Starlette 取消任务，所以是 CancelledError，不能靠异常类型区分。
        # 服务关闭也会走到这里，算进这一类：那时候连接确实断了，数量也很少
        outcome = "client_disconnected"
        raise
    except Exception:
        outcome = "failed"
        raise
    finally:
        metrics.record_sse_stream(route, outcome, max_gap)
        aclose = getattr(events, "aclose", None)
        if aclose is not None:
            await aclose()
