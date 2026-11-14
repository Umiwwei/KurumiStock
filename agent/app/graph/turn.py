"""一轮对话的状态图（LangGraph 只用在这一层，ADR 0002）。

    START → model ──有工具调用──→ tools ──→ model ……
                  └──没有──→ END

单轮上限（docs/agent/design.md「配额与降级」）：
- 工具调用最多 max_tool_calls 次。用完后不再给模型工具，让它用已有结果作答；超出的调用不执行，返回 tool_limit_reached；
- 输出 token 最多 max_output_tokens：每次调模型时 max_tokens 取剩余额度，用完就结束这一轮。
- 自动续写（M1-B）：`finish_reason=length` 的纯文本响应，只要任务输出预算还有剩余就自动继续生成，拼接到同一个回答里；
  被截断的工具调用一律丢弃，绝不执行半截调用；续写指令不写进会话记忆，一次任务只发一个终结事件。
- 取消（M2）：配置了 is_cancelled 时，每次发起模型调用/工具调用前检查；已取消则抛 TaskCancelled，
  由 TurnRunner 转成 error(cancelled) 终结事件。/v1/chat 不配置，行为不变。边界检查只能拦住「下一次
  调用」，不能中断正在流式返回的模型调用；任务接口（M2-B）另外取消 asyncio 任务来关闭进行中的上游流。
- 身份过期（M2）：配置了 auth_deadline（JWT 过期时刻的单调时钟）时，每次发起模型调用/工具调用前检查；
  到点抛 TaskAuthExpired，由 TurnRunner 转成 error(auth_expired)。同样是边界检查，不中断进行中的调用。
  边界检查顺序：取消 → 身份过期 → 任务墙钟 → token 预算。
- 写工具（P4）：只在这一轮打开时才提供，每次调模型前按门控重新判断；工具节点再拦一次，模型编造工具名也执行不了
  （app/tools/write_gate.py）。写工具只生成待确认记录，生成的 ID 放进状态的 pending_actions。

流式输出通过 LangGraph 的 custom stream 发出，事件格式见 app/chat.py。
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from ..auth import CurrentUser
from ..context_policy import policy, tool_source
from ..contract.generated import WRITE_OPERATIONS
from ..journal import attempt, record
from ..memory_context import MEMORY_CONTEXT_HEADER, MEMORY_TRACE_PLACEHOLDER
from ..model import ChatModel, ModelError, ModelResponse, ModelUsage, TextDelta
from ..tools.compact import compact_tool_result
from ..tools.registry import ToolExecutor, ToolResult, ToolSpec, WriteOrigin
from ..tools.write_gate import WRITE_NOT_ALLOWED, writes_open
from ..trace_context import use_parent
from ..tracing import Span

log = logging.getLogger(__name__)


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
    # 单次工具结果交给模型前的字符上限（M1-C）；None = 不限制（默认保持 P1 行为）
    tool_result_max_chars: int | None = None

    def __post_init__(self) -> None:
        # 配置错误在构造/启动期暴露，不要等到用户请求里压缩时才发现
        if self.tool_result_max_chars is not None and self.tool_result_max_chars < 512:
            raise ValueError("tool_result_max_chars 至少为 512（AGENT_TOOL_RESULT_MAX_CHARS 的下限）")


@dataclass
class TurnStats:
    """一轮里的计数。放在上下文里：出错时状态图拿不到最终状态，但这些数还在。"""

    model_calls: int = 0
    tool_calls: int = 0
    continuations: int = 0


# 恢复后替换过期数据用的占位符（ADR 0029 第 3 条）
EXPIRED_RESULT = "[结果已过期：服务重启前取得的数据不能再用，需要重新调用工具查询]"
RECOVERY_NOTICE = ("本任务因服务重启被恢复。重启前取得的业务、行情和长期记忆数据已经过期，已替换成占位符。"
                   "凡是依赖这些数据的结论，必须重新调用工具查询之后再回答，不要沿用重启前的数字。")


@dataclass
class Recovery:
    """从 checkpoint 恢复时的上下文。过期占位和额外用量只在恢复后的第一个节点应用一次，之后随状态一起 checkpoint。"""

    # 恢复时按预留上限计入的未结算 attempt 用量（ADR 0029 第 4 条：宁可多记）
    carry_usage: ModelUsage = field(default_factory=ModelUsage)
    # 恢复时状态里已有的工具调用数：之后允许再调与原上限等量的次数，总 token 预算不放宽
    tool_call_offset: int = 0
    applied: bool = False


def expire_stale_context(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把业务、行情、记忆类的工具结果和长期记忆注入消息换成「已过期」占位，保留调用结构和对话。
    新闻、帮助文档类（保留期 14 天，不是账户数据）原样保留。末尾不追加消息：提示放在系统消息区。"""
    names = {call["id"]: call["function"]["name"] for m in messages for call in m.get("tool_calls") or ()}
    result: list[dict[str, Any]] = []
    for m in messages:
        if m.get("role") == "tool":
            source = tool_source(names.get(m.get("tool_call_id"), ""))
            if source == "memory" or policy(source).retention_days <= 1:
                m = {**m, "content": EXPIRED_RESULT}
        elif _is_memory_context(m):
            m = {**m, "content": EXPIRED_RESULT}
        result.append(m)
    leading = 0
    while leading < len(result) and result[leading].get("role") == "system":
        leading += 1
    if not any(m.get("content") == RECOVERY_NOTICE for m in result[:leading]):
        result.insert(leading, {"role": "system", "content": RECOVERY_NOTICE})
    return result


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
    # M2 后台任务的 JWT 过期时刻（单调时钟，由调用方从 user.expires_at 换算）；到点后不再发起新的
    # 模型/工具调用。None = 不检查（/v1/chat 不传，行为与 M2 之前完全一致）
    auth_deadline: float | None = None
    # 任务级授权（ADR 0029）：Java 明确告知授权已撤销/过期（续签 401）后返回 True，下一个边界按 auth_expired 结束。
    # 和 is_cancelled 一样必须是内存里的非阻塞检查。None = 不检查
    auth_failed: Callable[[], bool] | None = None
    # M2 后台任务的取消检查：每次发起模型调用/工具调用前调用，已取消则抛 TaskCancelled。
    # 必须是内存里的非阻塞检查（读一个标志位即可），不要在这里做 I/O 或等锁——它跑在事件循环里。
    # None = 不检查（/v1/chat 不传，行为与 M2 之前完全一致）
    is_cancelled: Callable[[], bool] | None = None
    # 写工具（P4）。writes_on：这一轮是否走写工具的门控（关闭时写工具名和不存在的工具一样）。
    # write_specs、write_origin 只在命中写意图时才有：没有 origin，ToolExecutor 也执行不了写工具，
    # 所以工具节点之外还有一道门
    writes_on: bool = False
    write_specs: tuple[ToolSpec, ...] = ()
    write_origin: WriteOrigin | None = None
    stats: TurnStats = field(default_factory=TurnStats)
    # 从 checkpoint 恢复的任务才有（见 Recovery）；None = 正常执行
    recovery: Recovery | None = None
    # 用户日额度（app/quota.py DailyTokenBudget）：每次模型调用前预留、调用后结算；None = 不限（测试、评测里的直接调用）
    quota: Any = None


# answered：正常答完；output_limit：输出被截断（token 预算耗尽、续写达到兜底次数或没有新内容、
# 工具调用被截断丢弃）；filtered：被模型服务的内容过滤拦下
StopReason = Literal["answered", "output_limit", "filtered"]

# 任务级限额（M1）用尽时的 SSE error 错误码。/v1/chat 默认不配置 token/墙钟预算，行为不变；
# 配置后以 error 结束（不是 done.stop，保持 /v1/chat 的 answered/output_limit/filtered 三个 stop）。
TASK_BUDGET_EXHAUSTED = "task_budget_exhausted"
TASK_TIMEOUT = "task_timeout"
# 任务被取消（M2 后台任务）时的 SSE error 错误码
CANCELLED = "cancelled"
# 任务运行期间 JWT 过期（M2 后台任务）时的 SSE error 错误码
AUTH_EXPIRED = "auth_expired"
# 剩余总 token 少于这个数时不再发起新的模型调用：新一轮请求的输入本身就不止这么多，发出去也必然超预算
MIN_MODEL_CALL_TOKENS = 128

# M1-B 自动续写（docs/agent/long-horizon-plan.md §6 M1）。续写指令只用来构造下一次模型输入，
# 不写进状态、不写进会话记忆（记忆只存用户消息和最终回答）。
CONTINUE_PROMPT = ("上一条回答因为输出长度上限被截断了。请紧接上面最后一个字继续写，只输出还没输出的剩余内容；"
                   "不要重复已经写过的部分，不要重新开头，也不要调用工具。")
# 续写段开头和已生成文本结尾的重叠至少这么多字符，才当作「模型重抄了上一段结尾」去掉；
# 太短的重叠更可能是正常的上下文衔接，误删会丢字。
MIN_CONTINUATION_OVERLAP = 8
# 兜底上限：即使任务输出不限，也最多续写这么多次，避免供应商行为异常导致无限循环
MAX_CONTINUATIONS = 16
# 可以正常收尾的 finish_reason。其他值（含 None）说明流没有按预期结束，不能当成 answered
_KNOWN_FINISH = frozenset({"stop", "tool_calls"})


class TaskLimitExceeded(Exception):
    """任务级 token/墙钟预算用尽。不是模型故障：不重试、不熔断。"""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class TaskCancelled(Exception):
    """任务已被取消（M2 后台任务）。在模型/工具调用边界抛出，不是模型故障：不重试、不熔断。"""

    code = CANCELLED


class TaskAuthExpired(Exception):
    """任务运行期间用户身份（JWT）过期。在模型/工具调用边界抛出，不是模型故障：不重试、不熔断。"""

    code = AUTH_EXPIRED


def _check_cancelled(ctx: TurnContext) -> None:
    if ctx.is_cancelled is not None and ctx.is_cancelled():
        raise TaskCancelled()


def _check_auth(ctx: TurnContext) -> None:
    if ctx.auth_deadline is not None and time.monotonic() >= ctx.auth_deadline:
        raise TaskAuthExpired()
    if ctx.auth_failed is not None and ctx.auth_failed():
        raise TaskAuthExpired()


def _check_task_timeout(ctx: TurnContext) -> None:
    if ctx.deadline is not None and time.monotonic() >= ctx.deadline:
        raise TaskLimitExceeded(TASK_TIMEOUT)


def _check_task_tokens(ctx: TurnContext, usage: ModelUsage) -> None:
    """下一次模型/工具调用前检查总 token；已经到上限就不再调用。"""
    if ctx.limits.max_total_tokens is not None and usage.total >= ctx.limits.max_total_tokens:
        raise TaskLimitExceeded(TASK_BUDGET_EXHAUSTED)


def _output_remaining(ctx: TurnContext, usage: ModelUsage) -> int | None:
    """下一次模型调用可用的输出 token；None = 任务输出预算已经用完，不能再调用。"""
    remaining = ctx.limits.max_output_tokens
    if ctx.limits.max_task_output_tokens is not None:
        task_left = ctx.limits.max_task_output_tokens - (usage.output_tokens - usage.carried_output_tokens)
        if task_left <= 0:
            return None
        remaining = min(remaining, task_left)
    if ctx.limits.max_total_tokens is not None:
        total_left = ctx.limits.max_total_tokens - usage.total
        # 剩余预算连一次像样的模型调用都不够时直接结束，不发注定超预算的请求
        if total_left <= 0 or total_left < MIN_MODEL_CALL_TOKENS:
            raise TaskLimitExceeded(TASK_BUDGET_EXHAUSTED)
        remaining = min(remaining, total_left)
    return remaining if remaining > 0 else None


def _carry(ctx: TurnContext, state: TurnState) -> tuple[list[dict[str, Any]], ModelUsage]:
    """节点的输入：恢复后的第一个节点先应用一次过期占位和额外用量，之后这些改动随节点输出一起进 checkpoint。"""
    messages = list(state["messages"])
    usage = state.get("usage") or ModelUsage()
    recovery = ctx.recovery
    if recovery is not None and not recovery.applied:
        recovery.applied = True
        messages = expire_stale_context(messages)
        total = ModelUsage()
        total.add(usage)
        total.add(recovery.carry_usage)
        usage = total
    return messages, usage


def _usage_payload(usage: ModelUsage) -> dict[str, Any]:
    return {"inputTokens": usage.input_tokens, "outputTokens": usage.output_tokens,
            "cachedTokens": usage.cached_tokens, "providers": usage.providers}


def _tool_calls_used(ctx: TurnContext, calls: list[dict[str, Any]]) -> int:
    return len(calls) - (ctx.recovery.tool_call_offset if ctx.recovery else 0)


def _continuation_allowed(ctx: TurnContext) -> bool:
    """只有把任务输出预算显式设得比单次响应大，才启用自动续写。

    默认配置两者都是 4096，即不续写，`/v1/chat` 的行为和成本与 P1 一致；max_task_output_tokens=None
    （不限）在兜底次数内允许续写。
    """
    limit = ctx.limits.max_task_output_tokens
    return limit is None or limit > ctx.limits.max_output_tokens


def _longest_overlap(previous: str, segment: str) -> int:
    """segment 的最长前缀同时是 previous 的后缀的长度（KMP 前缀函数，线性时间）。"""
    if not previous or not segment:
        return 0
    text = segment + "\x00" + previous
    prefix = [0] * len(text)
    for i in range(1, len(text)):
        j = prefix[i - 1]
        while j and text[i] != text[j]:
            j = prefix[j - 1]
        if text[i] == text[j]:
            j += 1
        prefix[i] = j
    return min(prefix[-1], len(segment))


def _strip_repeated_prefix(previous: str, segment: str) -> str:
    """去掉续写段开头重复抄写已生成文本结尾的部分；重叠太短时不动，避免误删正常衔接。"""
    overlap = _longest_overlap(previous, segment)
    if overlap < MIN_CONTINUATION_OVERLAP:
        return segment
    return segment[overlap:]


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


async def _settle_quota(ctx: TurnContext, reservation: Any, actual: int | None) -> None:
    """日额度结算。actual=None 表示调用被取消、有没有计费未知：按预留上限计入（宁可多记，ADR 0029 第 4 条）；
    模型报错、超时等失败没有用量，按 0 结算（释放预留）。结算本身失败不能盖住原来的异常，
    没结算成功的预留留在库里，下次启动按上限转成用量。"""
    if reservation is None:
        return
    try:
        await ctx.quota.settle(reservation, reservation.tokens if actual is None else actual)
    except Exception:  # noqa: BLE001
        log.exception("日额度结算失败，预留留到下次启动按上限计入")


async def _run_tool(ctx: TurnContext, name: str, args: dict[str, Any]) -> ToolResult:
    """单次工具调用；配置了墙钟时，工具执行本身也受 deadline 约束。"""
    if ctx.deadline is None:
        return await ctx.tools.execute(name, args, ctx.user, ctx.write_origin)
    remaining = ctx.deadline - time.monotonic()
    if remaining <= 0:
        raise TaskLimitExceeded(TASK_TIMEOUT)
    try:
        async with asyncio.timeout(remaining):
            return await ctx.tools.execute(name, args, ctx.user, ctx.write_origin)
    except TimeoutError:
        raise TaskLimitExceeded(TASK_TIMEOUT) from None


class TurnState(TypedDict, total=False):
    messages: list[dict[str, Any]]  # OpenAI 格式：system、历史、本轮用户消息、本轮的工具调用和结果
    answer: str                      # 本轮发给用户的全部文字
    tool_calls: list[dict[str, Any]]  # 本轮每次工具调用：name、args、ok、error
    usage: ModelUsage
    stop: StopReason
    pending: list[dict[str, Any]]    # 上一次模型响应里待执行的工具调用
    pending_actions: list[dict[str, Any]]  # 本轮生成的待确认记录（P4）：[{"id": ...}]
    # 收尾要用、但不在 messages 里的东西（恢复后状态图拿不到 runner 的局部变量）：
    # hits（检索命中，引用校验要用）、context_sources、extract_after、text（用户原文）
    meta: dict[str, Any]


TOOL_RESULT_PLACEHOLDER = "[工具结果不写进追踪]"


def redact_tool_results(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """写进追踪前去掉工具结果（持仓、余额等业务数据），只留工具调用的 id；长期记忆的注入消息也去掉原文
    （p3-memory-plan §3.3 第 5 条：Langfuse 不保留记忆原文，条数和 ID 记在 memory span 上）。"""
    return [{**m, "content": TOOL_RESULT_PLACEHOLDER} if m.get("role") == "tool"
            else {**m, "content": MEMORY_TRACE_PLACEHOLDER} if _is_memory_context(m)
            else m for m in messages]


def _is_memory_context(message: dict[str, Any]) -> bool:
    content = message.get("content")
    return message.get("role") == "system" and isinstance(content, str) \
        and content.startswith(MEMORY_CONTEXT_HEADER)


def _result(messages: list[dict[str, Any]], answer: str, usage: ModelUsage, stop: StopReason,
            assistant_text: str = "") -> TurnState:
    """构造提前结束时的最终状态；本轮有文字时补一条 assistant 消息，保持状态自洽。"""
    if assistant_text:
        messages = [*messages, {"role": "assistant", "content": assistant_text}]
    return {"messages": messages, "answer": answer, "usage": usage, "pending": [], "stop": stop}


async def model_node(state: TurnState, runtime: Runtime[TurnContext]) -> TurnState:
    ctx = runtime.context
    write = get_stream_writer()
    base_messages, usage = _carry(ctx, state)
    answer = state.get("answer", "")
    call_messages = base_messages
    # 工具调用达到上限后不再提供工具，让模型用已有结果作答
    offer_tools = _tool_calls_used(ctx, state.get("tool_calls", [])) < ctx.limits.max_tool_calls
    # 本次 model_node 自己产出的文字（可能跨多个续写段）；state 里的 answer 还包含之前工具循环的文字
    call_text = ""
    # 续写只会在本次 model_node 内发生：续写请求不提供工具，续写响应里的工具调用不会进入 tools 节点，
    # 所以这个上限就是任务级上限（工具循环之后的续写都在最后一个 model_node 里）。
    continuations = 0

    while True:
        _check_cancelled(ctx)
        _check_auth(ctx)
        _check_task_timeout(ctx)
        _check_task_tokens(ctx, usage)
        remaining = _output_remaining(ctx, usage)
        if remaining is None:
            return _result(base_messages, answer, usage, "output_limit", call_text)
        # 日额度：调用前预留单次响应上限，没有余量就在这里结束（不发请求）。放在统计和追踪之前，
        # 没发出去的调用不算一次模型调用
        reservation = (await ctx.quota.reserve(ctx.user.user_id, ctx.user.admin, remaining)
                       if ctx.quota is not None else None)
        ctx.stats.model_calls += 1
        generation = ctx.span.child("model", "generation", model=ctx.model.name,
                                    input=redact_tool_results(call_messages),
                                    model_parameters={"max_tokens": remaining})
        response = ModelResponse()
        first = continuations == 0
        streamed = False
        # 续写请求不再提供工具：和 CONTINUE_PROMPT 的「只输出剩余文字」一致，也避免在续写中途执行工具
        tools = _offered_tools(ctx, state) if offer_tools and first else None
        # 第一段边收边发；续写段先收完整段，和已生成文本做重叠去重后再发，避免重复内容。
        # attempt：调用前落 attempt_open，返回后落 attempt_close（含用量）；中途进程死掉就停在 open，
        # 恢复时按预留的 remaining 计费（ADR 0029 第 4、5 条）
        try:
            async with attempt("model", getattr(ctx.model, "name", ""), reserved_tokens=remaining) as att:
                async for event in _model_events(ctx, call_messages, tools, remaining):
                    if isinstance(event, TextDelta):
                        if first:
                            streamed = True
                            write({"type": "delta", "text": event.text})
                    else:
                        response = event
                att.close(usage=_usage_payload(response.usage), finish_reason=response.finish_reason)
        except BaseException as e:
            generation.end(level="ERROR", status_message=type(e).__name__)
            await _settle_quota(ctx, reservation, None if isinstance(e, asyncio.CancelledError) else 0)
            raise
        # attempt_close 已经落库，月预算才记账；这个顺序让「用量已落库、预算文件没更新」的崩溃窗口可以靠事件对账
        settle = getattr(ctx.model, "settle", None)
        if settle is not None and att.id is not None:
            settle(att.id, response.usage)
        ctx.meter.add(response.usage)
        await _settle_quota(ctx, reservation, response.usage.total)
        # 发生过切换时，开始这段时记的 model 是主模型，实际的供应商以这里为准
        generation.end(output=response.text or None,
                       usage_details={"input": response.usage.input_tokens, "output": response.usage.output_tokens,
                                      "cache_read": response.usage.cached_tokens},
                       metadata={"finish_reason": response.finish_reason,
                                 "time_to_first_chunk_s": response.first_chunk_s,
                                 "providers": list(response.usage.providers)})
        total = ModelUsage()
        total.add(usage)
        total.add(response.usage)
        usage = total
        piece = response.text if first else _strip_repeated_prefix(answer, response.text)
        if piece and (not first or not streamed):
            write({"type": "delta", "text": piece})
        call_text += piece
        answer += piece
        reason = response.finish_reason

        if reason == "content_filter":
            return _result(base_messages, answer, usage, "filtered", call_text)
        if reason in _KNOWN_FINISH:
            message: dict[str, Any] = {"role": "assistant", "content": call_text or None}
            pending = []
            # 没给工具时模型仍然返回了工具调用：忽略，免得在上限之后继续循环
            if response.tool_calls and tools is not None:
                message["tool_calls"] = [{"id": c.id, "type": "function",
                                          "function": {"name": c.name, "arguments": c.arguments}}
                                         for c in response.tool_calls]
                pending = [{"id": c.id, "name": c.name, "args": c.parsed_args(), "raw": c.arguments}
                           for c in response.tool_calls]
            if not pending and not call_text:
                # 空流（没有可执行的工具调用、也没有文字）不能当成正常回答。续写段空返回时
                # 前面已经有文字，按被截断收尾；否则是这一轮没有产出，按模型错误处理。
                if answer:
                    return _result(base_messages, answer, usage, "output_limit", call_text)
                raise ModelError("empty model response", transient=True)
            if not first and not pending and not piece:
                # 续写段没有产出任何新文字（空返回或整段重复）：回答仍然是被截断的
                return _result(base_messages, answer, usage, "output_limit", call_text)
            return {"messages": [*base_messages, message], "answer": answer, "usage": usage,
                    "pending": pending, "stop": "answered"}
        if reason != "length":
            # 未知 finish reason（含 None）：流没有按预期结束，不能默认 answered
            raise ModelError(f"unknown finish_reason={reason!r}", transient=True)
        # finish_reason=length
        if response.tool_calls:
            # 工具调用（或参数）被截断：一律丢弃，绝不执行半截调用
            return _result(base_messages, answer, usage, "output_limit", call_text)
        if not piece or not _continuation_allowed(ctx) or continuations >= MAX_CONTINUATIONS:
            # 没有续写预算、续写没有产生新内容，或达到兜底次数：收尾（仍是被截断的语义）
            return _result(base_messages, answer, usage, "output_limit", call_text)
        # 只对纯文本续写；续写指令只出现在本次模型输入里，不写进状态和会话记忆
        call_messages = [*base_messages, {"role": "assistant", "content": call_text},
                         {"role": "user", "content": CONTINUE_PROMPT}]
        continuations += 1
        ctx.stats.continuations += 1


async def tools_node(state: TurnState, runtime: Runtime[TurnContext]) -> TurnState:
    ctx = runtime.context
    write = get_stream_writer()
    _check_task_timeout(ctx)
    messages, usage = _carry(ctx, state)
    _check_task_tokens(ctx, usage)
    calls = list(state.get("tool_calls", []))
    actions = list(state.get("pending_actions", []))
    write_names = {spec.name for spec in ctx.write_specs}
    for call in state.get("pending", []):
        _check_cancelled(ctx)
        _check_auth(ctx)
        _check_task_timeout(ctx)
        name, args = call["name"], call["args"]
        await record("tool.requested", {"name": name, "args": args, "call_id": call["id"]}, source=tool_source(name))
        if _tool_calls_used(ctx, calls) >= ctx.limits.max_tool_calls:
            content, ok, error = json.dumps({"error": "tool_limit_reached"}), False, "tool_limit_reached"
            write({"type": "tool_result", "name": name, "ok": False, "error": error})
        elif args is None:
            content = json.dumps({"error": "invalid_arguments", "problems": [{"msg": "参数不是 JSON 对象"}]},
                                 ensure_ascii=False)
            ok, error = False, "invalid_arguments"
        elif _write_blocked(ctx, name, calls):
            # 这一轮不该生成：工具表里没提供，或者一次响应里有多个调用、前面的已经关上了这道门。
            # 模型在越界，线上要看得到。只记工具名，不记参数
            log.warning("写工具 %s 被门控拦下", name)
            ctx.span.child(name, "tool", input=None).end(level="WARNING", status_message=WRITE_NOT_ALLOWED)
            write({"type": "tool_call", "name": name, "args": args})
            await record("tool.call", {"name": name, "args": args}, source=tool_source(name))
            content, ok, error = json.dumps({"error": WRITE_NOT_ALLOWED}), False, WRITE_NOT_ALLOWED
            write({"type": "tool_result", "name": name, "ok": False, "error": error})
        else:
            write({"type": "tool_call", "name": name, "args": args})
            await record("tool.call", {"name": name, "args": args}, source=tool_source(name))
            ctx.stats.tool_calls += 1
            span = ctx.span.child(name, "tool", input=args)
            if name in WRITE_OPERATIONS:
                # 写工具：请求发出前先落库。恢复时有请求没有结果就是「写入未决」，永远不重放（ADR 0029 第 6 条）
                await record("tool_write_requested", {"name": name, "call_id": call["id"]}, source=tool_source(name))
            try:
                # Langfuse 和 Noop 的 span 没有 span_id，这时 traceparent 不变
                async with attempt("tool", name) as att:
                    with use_parent(getattr(span, "span_id", None)):
                        result = await _run_tool(ctx, name, args)
                    att.close(ok=result.ok)
            except BaseException as e:
                span.end(level="ERROR", status_message=type(e).__name__)
                raise
            if name in WRITE_OPERATIONS:
                await record("tool_write_result", {"call_id": call["id"], "ok": result.ok}, source=tool_source(name))
            content = result.content
            await record("tool.result", {"name": name, "content": content, "ok": result.ok, "error": result.error},
                   source=tool_source(name))
            if result.ok and name in write_names:
                actions.append({"id": json.loads(result.content)["id"]})
            # 工具结果只在这里压缩（有界投影，不是硬截断）；tool_message 与 tool_call 的配对不变
            if ctx.limits.tool_result_max_chars is not None:
                content = compact_tool_result(content, ctx.limits.tool_result_max_chars, tool=name)
            metadata: dict[str, Any] = {"ok": result.ok, "error": result.error, "resultChars": len(content)}
            if len(content) != len(result.content):
                metadata["originalChars"] = len(result.content)
            span.end(metadata=metadata)
            content, ok, error = content, result.ok, result.error
            write({"type": "tool_result", "name": name, "ok": ok, "error": error})
        await record("tool.outcome", {"name": name, "ok": ok, "error": error}, source=tool_source(name))
        if error != "tool_limit_reached":
            calls.append({"name": name, "args": args or {}, "ok": ok, "error": error})
        messages.append({"role": "tool", "tool_call_id": call["id"], "content": content})
    return {"messages": messages, "tool_calls": calls, "pending": [], "pending_actions": actions, "usage": usage}


def _offered_tools(ctx: TurnContext, state: TurnState) -> list[ToolSpec]:
    """这次模型调用提供的工具。门控每次都重新判断：读过新闻、已经生成过一条之后，写工具就不再提供。"""
    names = [spec.name for spec in ctx.write_specs]
    if ctx.write_specs and writes_open(state.get("tool_calls", []), names):
        return [*ctx.specs, *ctx.write_specs]
    return ctx.specs


def _write_blocked(ctx: TurnContext, name: str, calls: list[dict[str, Any]]) -> bool:
    """这一轮打开了写工具时，写工具名要过门控；没打开时不在这里判断，由 ToolExecutor 返回 unknown_tool。"""
    if not ctx.writes_on or name not in WRITE_OPERATIONS:
        return False
    names = [spec.name for spec in ctx.write_specs]
    return name not in names or not writes_open(calls, names)


def _after_model(state: TurnState) -> str:
    if state.get("pending") and state.get("stop") == "answered":
        return "tools"
    return END


def build_graph(checkpointer=None):
    graph = StateGraph(TurnState, context_schema=TurnContext)
    graph.add_node("model", model_node)
    graph.add_node("tools", tools_node)
    graph.add_edge(START, "model")
    graph.add_conditional_edges("model", _after_model, ["tools", END])
    graph.add_edge("tools", "model")
    return graph.compile(checkpointer=checkpointer)


def recursion_limit(limits: TurnLimits) -> int:
    # 每次工具往返是 model + tools 两步；工具用完后还要一次 model 作答，再留一点余量
    return 2 * limits.max_tool_calls + 6
