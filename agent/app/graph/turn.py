"""一轮对话的状态图（LangGraph 只用在这一层，ADR 0002）。

    START → model ──有工具调用──→ tools ──→ model ……
                  └──没有──→ END

单轮上限（docs/agent/design.md「配额与降级」）：
- 工具调用最多 max_tool_calls 次。用完后不再给模型工具，让它用已有结果作答；超出的调用不执行，返回 tool_limit_reached；
- 输出 token 最多 max_output_tokens：每次调模型时 max_tokens 取剩余额度，用完就结束这一轮。

流式输出通过 LangGraph 的 custom stream 发出，事件格式见 app/chat.py。
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal, TypedDict

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from ..auth import CurrentUser
from ..model import ChatModel, ModelResponse, ModelUsage, TextDelta
from ..tools.registry import ToolExecutor, ToolResult, ToolSpec
from ..tracing import Span


@dataclass(frozen=True)
class TurnLimits:
    """一轮对话（M1 起按「任务」理解）的限额。

    max_output_tokens 是**单次模型响应**上限；max_task_output_tokens 是整轮输出合计上限（默认与单次相同，
    保持 P1 行为）；max_total_tokens / wall_clock_s 默认不设，M2 的任务接口按任务配置打开。
    """

    max_tool_calls: int = 8
    max_output_tokens: int = 4096
    max_task_output_tokens: int | None = 4096
    max_total_tokens: int | None = None
    wall_clock_s: float | None = None


@dataclass(frozen=True)
class TurnContext:
    """一轮对话用到的依赖，不进状态（状态里只有对话内容）。"""

    model: ChatModel
    tools: ToolExecutor
    specs: list[ToolSpec]
    user: CurrentUser
    limits: TurnLimits
    span: Span
    # 本轮所有模型调用的 token 累计。出错时状态图拿不到最终状态，靠它给每日额度记账
    meter: ModelUsage
    # 本轮任务的单调时钟截止时间（time.monotonic()）；None = 不限
    deadline: float | None = None


# answered：正常答完；output_limit：输出 token 用完被截断；filtered：被模型服务的内容过滤拦下
StopReason = Literal["answered", "output_limit", "filtered"]
_FINISH_TO_STOP: dict[str | None, StopReason] = {"length": "output_limit", "content_filter": "filtered"}

# 任务级限额（M1）用尽时的 SSE error 错误码。/v1/chat 默认不配置 token/墙钟预算，行为不变；
# 配置后以 error 结束（不是 done.stop，保持 /v1/chat 的 answered/output_limit/filtered 三个 stop）。
TASK_BUDGET_EXHAUSTED = "task_budget_exhausted"
TASK_TIMEOUT = "task_timeout"
# 剩余总 token 少于这个数时不再发起新的模型调用：新一轮请求的输入本身就不止这么多，发出去也必然超预算
MIN_MODEL_CALL_TOKENS = 128


class TaskLimitExceeded(Exception):
    """任务级 token/墙钟预算用尽。不是模型故障：不重试、不熔断。"""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _check_task_timeout(ctx: TurnContext) -> None:
    if ctx.deadline is not None and time.monotonic() >= ctx.deadline:
        raise TaskLimitExceeded(TASK_TIMEOUT)


def _check_task_tokens(ctx: TurnContext, usage: ModelUsage) -> None:
    """下一次模型/工具调用前检查总 token；已经到上限就不再调用。"""
    if ctx.limits.max_total_tokens is not None and usage.total >= ctx.limits.max_total_tokens:
        raise TaskLimitExceeded(TASK_BUDGET_EXHAUSTED)


async def _model_events(ctx: TurnContext, messages: list[dict[str, Any]], tools: list[ToolSpec] | None,
                        max_tokens: int) -> AsyncIterator[TextDelta | ModelResponse]:
    """模型流；配置了墙钟时，整个流式调用都受 deadline 约束，不只在边界检查。"""
    if ctx.deadline is None:
        async for event in ctx.model.stream(messages, tools, max_tokens):
            yield event
        return
    remaining = ctx.deadline - time.monotonic()
    if remaining <= 0:
        raise TaskLimitExceeded(TASK_TIMEOUT)
    try:
        async with asyncio.timeout(remaining):
            async for event in ctx.model.stream(messages, tools, max_tokens):
                yield event
    except TimeoutError:
        raise TaskLimitExceeded(TASK_TIMEOUT) from None


async def _run_tool(ctx: TurnContext, name: str, args: dict[str, Any]) -> ToolResult:
    """单次工具调用；配置了墙钟时，工具执行本身也受 deadline 约束。"""
    if ctx.deadline is None:
        return await ctx.tools.execute(name, args, ctx.user)
    remaining = ctx.deadline - time.monotonic()
    if remaining <= 0:
        raise TaskLimitExceeded(TASK_TIMEOUT)
    try:
        async with asyncio.timeout(remaining):
            return await ctx.tools.execute(name, args, ctx.user)
    except TimeoutError:
        raise TaskLimitExceeded(TASK_TIMEOUT) from None


class TurnState(TypedDict, total=False):
    messages: list[dict[str, Any]]  # OpenAI 格式：system、历史、本轮用户消息、本轮的工具调用和结果
    answer: str                      # 本轮发给用户的全部文字
    tool_calls: list[dict[str, Any]]  # 本轮每次工具调用：name、args、ok、error
    usage: ModelUsage
    stop: StopReason
    pending: list[dict[str, Any]]    # 上一次模型响应里待执行的工具调用


TOOL_RESULT_PLACEHOLDER = "[工具结果不写进追踪]"


def redact_tool_results(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """写进追踪前去掉工具结果（持仓、余额等业务数据），只留工具调用的 id。"""
    return [{**m, "content": TOOL_RESULT_PLACEHOLDER} if m.get("role") == "tool" else m for m in messages]


async def model_node(state: TurnState, runtime: Runtime[TurnContext]) -> TurnState:
    ctx = runtime.context
    write = get_stream_writer()
    usage = state.get("usage") or ModelUsage()
    _check_task_timeout(ctx)
    _check_task_tokens(ctx, usage)
    # 单次响应上限是 max_output_tokens；任务级输出/总 token 预算再往下压
    remaining = ctx.limits.max_output_tokens
    if ctx.limits.max_task_output_tokens is not None:
        task_left = ctx.limits.max_task_output_tokens - usage.output_tokens
        if task_left <= 0:
            return {"stop": "output_limit", "pending": []}
        remaining = min(remaining, task_left)
    if ctx.limits.max_total_tokens is not None:
        total_left = ctx.limits.max_total_tokens - usage.total
        # 剩余预算连一次像样的模型调用都不够时直接结束，不发注定超预算的请求
        if total_left <= 0 or total_left < MIN_MODEL_CALL_TOKENS:
            raise TaskLimitExceeded(TASK_BUDGET_EXHAUSTED)
        remaining = min(remaining, total_left)
    if remaining <= 0:
        return {"stop": "output_limit", "pending": []}
    offer_tools = len(state.get("tool_calls", [])) < ctx.limits.max_tool_calls
    generation = ctx.span.child("model", "generation", model=ctx.model.name,
                                input=redact_tool_results(state["messages"]),
                                model_parameters={"max_tokens": remaining})
    response = ModelResponse()
    try:
        async for event in _model_events(ctx, state["messages"], ctx.specs if offer_tools else None, remaining):
            if isinstance(event, TextDelta):
                write({"type": "delta", "text": event.text})
            else:
                response = event
    except BaseException as e:
        generation.end(level="ERROR", status_message=type(e).__name__)
        raise
    ctx.meter.add(response.usage)
    generation.end(output=response.text or None,
                   usage_details={"input": response.usage.input_tokens, "output": response.usage.output_tokens})
    total = ModelUsage()
    total.add(usage)
    total.add(response.usage)
    message: dict[str, Any] = {"role": "assistant", "content": response.text or None}
    pending = []
    # 没给工具时模型仍然返回了工具调用：忽略，免得在上限之后继续循环
    if response.tool_calls and offer_tools:
        message["tool_calls"] = [{"id": c.id, "type": "function",
                                  "function": {"name": c.name, "arguments": c.arguments}} for c in response.tool_calls]
        pending = [{"id": c.id, "name": c.name, "args": c.parsed_args(), "raw": c.arguments}
                   for c in response.tool_calls]
    stop: StopReason = _FINISH_TO_STOP.get(response.finish_reason, "answered")
    return {"messages": [*state["messages"], message], "answer": state.get("answer", "") + response.text,
            "usage": total, "pending": pending, "stop": stop}


async def tools_node(state: TurnState, runtime: Runtime[TurnContext]) -> TurnState:
    ctx = runtime.context
    write = get_stream_writer()
    _check_task_timeout(ctx)
    _check_task_tokens(ctx, state.get("usage") or ModelUsage())
    messages = list(state["messages"])
    calls = list(state.get("tool_calls", []))
    for call in state.get("pending", []):
        _check_task_timeout(ctx)
        name, args = call["name"], call["args"]
        if len(calls) >= ctx.limits.max_tool_calls:
            content, ok, error = json.dumps({"error": "tool_limit_reached"}), False, "tool_limit_reached"
            write({"type": "tool_result", "name": name, "ok": False, "error": error})
        elif args is None:
            content = json.dumps({"error": "invalid_arguments", "problems": [{"msg": "参数不是 JSON 对象"}]},
                                 ensure_ascii=False)
            ok, error = False, "invalid_arguments"
        else:
            write({"type": "tool_call", "name": name, "args": args})
            span = ctx.span.child(name, "tool", input=args)
            try:
                result = await _run_tool(ctx, name, args)
            except BaseException as e:
                span.end(level="ERROR", status_message=type(e).__name__)
                raise
            span.end(metadata={"ok": result.ok, "error": result.error})
            content, ok, error = result.content, result.ok, result.error
            write({"type": "tool_result", "name": name, "ok": ok, "error": error})
        if error != "tool_limit_reached":
            calls.append({"name": name, "args": args or {}, "ok": ok, "error": error})
        messages.append({"role": "tool", "tool_call_id": call["id"], "content": content})
    return {"messages": messages, "tool_calls": calls, "pending": []}


def _after_model(state: TurnState) -> str:
    if state.get("pending") and state.get("stop") == "answered":
        return "tools"
    return END


def build_graph():
    graph = StateGraph(TurnState, context_schema=TurnContext)
    graph.add_node("model", model_node)
    graph.add_node("tools", tools_node)
    graph.add_edge(START, "model")
    graph.add_conditional_edges("model", _after_model, ["tools", END])
    graph.add_edge("tools", "model")
    return graph.compile()


def recursion_limit(limits: TurnLimits) -> int:
    # 每次工具往返是 model + tools 两步；工具用完后还要一次 model 作答，再留一点余量
    return 2 * limits.max_tool_calls + 6
