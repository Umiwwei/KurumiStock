"""模型客户端：OpenAI 兼容的流式 Chat Completions（DeepSeek 用的就是这个格式）。

地址、模型 ID、Key 都走配置（app/config.py）。这一层只负责「发一次请求、把流式结果拼好」，
不做重试和熔断（那是 app/quota.py 的事），也不依赖 LangGraph。
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Protocol

from openai import AsyncOpenAI

from .tools.registry import ToolSpec

log = logging.getLogger(__name__)

# 当前对话发给供应商的会话标识（x-opencode-session）。runner 在一轮开始时设置，
# 后台抽取任务创建时会复制这个上下文，所以同一会话的调用都带同一个值
model_session: ContextVar[str | None] = ContextVar("model_session", default=None)


def merge_providers(into: dict[str, dict[str, float]], other: dict[str, dict[str, float]]) -> None:
    """把按供应商分开的用量累加进 into。值都是数字，可以直接序列化成 JSON。"""
    for name, entry in other.items():
        target = into.setdefault(name, {})
        for key, value in entry.items():
            target[key] = target.get(key, 0) + value


def quota_usd(raw_usage: Any) -> float:
    """OpenCode Go 在 usage.opencode.allowance 里返回这次调用消耗的额度（美元）；其他供应商没有，算 0。"""
    extra = getattr(raw_usage, "opencode", None)
    value = extra.get("allowance") if isinstance(extra, dict) else None
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else 0.0


@dataclass
class ModelToolCall:
    id: str
    name: str
    arguments: str  # 模型给的原始 JSON 字符串，解析失败时原样当作参数错误交回模型

    def parsed_args(self) -> dict[str, Any] | None:
        try:
            value = json.loads(self.arguments or "{}")
        except json.JSONDecodeError:
            return None
        return value if isinstance(value, dict) else None


@dataclass
class ModelUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    # 按供应商分开的用量：{供应商: {inputTokens, outputTokens, cachedTokens, quotaUsd, calls}}。
    # 不经过供应商配置的模型（测试里的假模型）这里是空的
    providers: dict[str, dict[str, float]] = field(default_factory=dict)
    # 其中有多少输出 token 是「恢复时按预留上限计入的未知用量」（ADR 0029 第 4 条）：计费、日额度、
    # 总 token 预算都按上限算，但不占任务输出预算——否则单次响应上限等于任务输出上限的默认配置下，
    # 恢复后的任务马上就没有输出额度了
    carried_output_tokens: int = 0

    def add(self, other: ModelUsage) -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cached_tokens += other.cached_tokens
        self.carried_output_tokens += other.carried_output_tokens
        merge_providers(self.providers, other.providers)

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass
class TextDelta:
    text: str


@dataclass
class ModelResponse:
    """一次模型调用的最终结果，流结束时产出。"""

    text: str = ""
    tool_calls: list[ModelToolCall] = field(default_factory=list)
    usage: ModelUsage = field(default_factory=ModelUsage)
    finish_reason: str | None = None
    # 从发出请求算起，首个和最后一个带输出的 chunk 的时间（秒）；没有输出时为空
    first_chunk_s: float | None = None
    last_chunk_s: float | None = None


class ModelError(Exception):
    """模型接口出错。

    transient：暂时性故障（网络、超时、429、5xx），值得重试，也说明模型服务可能不可用；
    其他 4xx 多半是这次请求本身的问题，重试没用，也不应该因此熔断、影响所有用户。
    failover：值得换一个供应商。除了暂时性故障，还包括重试没用、但换一家可能就好的情况（401、403、上游不可用）。
    """

    def __init__(self, message: str, *, transient: bool = True, failover: bool | None = None,
                 status: int | None = None):
        super().__init__(message)
        self.transient = transient
        self.failover = transient if failover is None else failover
        self.status = status


class ChatModel(Protocol):
    name: str

    def stream(self, messages: list[dict[str, Any]], tools: list[ToolSpec] | None,
               max_tokens: int) -> AsyncIterator[TextDelta | ModelResponse]: ...


async def close_model(model: Any) -> None:
    """模型有 aclose 时关闭它（释放连接）。"""
    aclose = getattr(model, "aclose", None)
    if aclose is not None:
        await aclose()


def tools_param(tools: list[ToolSpec]) -> list[dict[str, Any]]:
    return [{"type": "function", "function": {"name": t.name, "description": t.description,
                                              "parameters": t.parameters}} for t in tools]


class OpenAICompatibleModel:
    def __init__(self, base_url: str, api_key: str, name: str, timeout_s: float = 60.0, *,
                 provider: str | None = None, headers: dict[str, str] | None = None,
                 send_session: bool = False, fixed_session: str | None = None):
        # 重试由调用方控制（重试一次后熔断），这里关掉 SDK 自带的重试
        self._client = AsyncOpenAI(base_url=base_url, api_key=api_key, timeout=timeout_s, max_retries=0,
                                   default_headers=headers)
        self.name = name
        self.base_url = base_url
        self.provider = provider
        self._send_session = send_session
        # fixed_session（评测的运行 ID）优先；不在对话里的调用用进程内稳定的随机值
        self._fixed_session = fixed_session
        self._process_session = uuid.uuid4().hex

    def _usage(self, raw: Any) -> ModelUsage:
        details = getattr(raw, "prompt_tokens_details", None)
        usage = ModelUsage(raw.prompt_tokens or 0, raw.completion_tokens or 0,
                           (getattr(details, "cached_tokens", None) or 0) if details else 0)
        if self.provider is not None:
            usage.providers[self.provider] = {
                "inputTokens": usage.input_tokens, "outputTokens": usage.output_tokens,
                "cachedTokens": usage.cached_tokens, "quotaUsd": quota_usd(raw), "calls": 1}
        return usage

    async def aclose(self) -> None:
        await self._client.close()

    async def stream(self, messages: list[dict[str, Any]], tools: list[ToolSpec] | None,
                     max_tokens: int) -> AsyncIterator[TextDelta | ModelResponse]:
        kwargs: dict[str, Any] = {"model": self.name, "messages": messages, "max_tokens": max_tokens,
                                  "stream": True, "stream_options": {"include_usage": True}}
        if tools:
            kwargs["tools"] = tools_param(tools)
        if self._send_session:
            session = self._fixed_session or model_session.get() or self._process_session
            kwargs["extra_headers"] = {"x-opencode-session": session}
        result = ModelResponse()
        calls: dict[int, ModelToolCall] = {}
        started = time.perf_counter()
        try:
            stream = await self._client.chat.completions.create(**kwargs)
            async for chunk in stream:
                if chunk.usage is not None:
                    result.usage = self._usage(chunk.usage)
                for choice in chunk.choices:
                    delta = choice.delta
                    if delta.content or delta.tool_calls or getattr(delta, "reasoning_content", None):
                        now = time.perf_counter() - started
                        if result.first_chunk_s is None:
                            result.first_chunk_s = now
                        result.last_chunk_s = now
                    if delta.content:
                        result.text += delta.content
                        yield TextDelta(delta.content)
                    for tc in delta.tool_calls or []:
                        call = calls.setdefault(tc.index, ModelToolCall("", "", ""))
                        if tc.id:
                            call.id = tc.id
                        if tc.function and tc.function.name:
                            call.name += tc.function.name
                        if tc.function and tc.function.arguments:
                            call.arguments += tc.function.arguments
                    if choice.finish_reason:
                        result.finish_reason = choice.finish_reason
        except Exception as e:  # noqa: BLE001 — SDK 的各种异常统一成 ModelError，由上层决定重试和熔断
            # 只记异常类型和 HTTP 状态码（区分限流、鉴权、5xx、超时），不记响应体和请求头
            status = getattr(e, "status_code", None)
            transient = status is None or status == 429 or status >= 500
            # Go 的上游不可用会以 400 返回，错误类型是 server_error：不是这次请求的问题，换一家可能就好
            failover = transient or status in (401, 403) or getattr(e, "type", None) == "server_error"
            raise ModelError(f"{type(e).__name__}{f' status={status}' if status else ''}", transient=transient,
                             failover=failover, status=status) from e
        result.tool_calls = [calls[i] for i in sorted(calls)]
        if self.provider is not None:
            log.info("模型调用 provider=%s model=%s input=%d output=%d cached=%d", self.provider, self.name,
                     result.usage.input_tokens, result.usage.output_tokens, result.usage.cached_tokens)
        yield result
