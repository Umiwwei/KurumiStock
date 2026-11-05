"""模型客户端：OpenAI 兼容的流式 Chat Completions（DeepSeek 用的就是这个格式）。

地址、模型 ID、Key 都走配置（app/config.py）。这一层只负责「发一次请求、把流式结果拼好」，
不做重试和熔断（那是 app/quota.py 的事），也不依赖 LangGraph。
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol

from openai import AsyncOpenAI

from .tools.registry import ToolSpec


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

    def add(self, other: ModelUsage) -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cached_tokens += other.cached_tokens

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
    """

    def __init__(self, message: str, *, transient: bool = True):
        super().__init__(message)
        self.transient = transient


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
    def __init__(self, base_url: str, api_key: str, name: str, timeout_s: float = 60.0):
        # 重试由调用方控制（重试一次后熔断），这里关掉 SDK 自带的重试
        self._client = AsyncOpenAI(base_url=base_url, api_key=api_key, timeout=timeout_s, max_retries=0)
        self.name = name

    async def aclose(self) -> None:
        await self._client.close()

    async def stream(self, messages: list[dict[str, Any]], tools: list[ToolSpec] | None,
                     max_tokens: int) -> AsyncIterator[TextDelta | ModelResponse]:
        kwargs: dict[str, Any] = {"model": self.name, "messages": messages, "max_tokens": max_tokens,
                                  "stream": True, "stream_options": {"include_usage": True}}
        if tools:
            kwargs["tools"] = tools_param(tools)
        result = ModelResponse()
        calls: dict[int, ModelToolCall] = {}
        started = time.perf_counter()
        try:
            stream = await self._client.chat.completions.create(**kwargs)
            async for chunk in stream:
                if chunk.usage is not None:
                    details = getattr(chunk.usage, "prompt_tokens_details", None)
                    result.usage = ModelUsage(chunk.usage.prompt_tokens or 0, chunk.usage.completion_tokens or 0,
                                              (getattr(details, "cached_tokens", None) or 0) if details else 0)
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
            raise ModelError(f"{type(e).__name__}{f' status={status}' if status else ''}", transient=transient) from e
        result.tool_calls = [calls[i] for i in sorted(calls)]
        yield result
