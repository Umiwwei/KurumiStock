"""一轮对话的执行核心（TurnRunner）。

从 ChatService 抽出来（M2-A），供同步 /v1/chat（app/chat.py 的 ChatService）和 M2 后台任务共用：
事件格式、错误码、限额、追踪、计费都在这里，调用方只负责消费事件流（SSE / 任务日志）并做装配。

事件格式见 app/chat.py 的模块注释（meta / delta / tool_call / tool_result / done / error）。

取消与身份过期（M2）：调用方可以传 is_cancelled / auth_deadline；状态图在每次模型调用和每次工具调用前
检查，已取消或 JWT 到期时分别抛 TaskCancelled / TaskAuthExpired（见 app/graph/turn.py），这里把它们转成
error(code=cancelled) / error(code=auth_expired) 终结事件，并且照常结束追踪 span、给已经消耗的 token 记账。
/v1/chat 不传这两项，可观察行为与抽出前完全一致。

引用（D5，p2-rag-plan §4.3）：构造时可传可选的 retriever（RAG_ENABLED=true 时由 app/main.py 注入）。
有 retriever 时本轮先检索帮助文档与新闻（T7 起两路），把带编号的资料作为一条 system 消息插在会话历史之后、
本轮用户消息之前；检索异常、超时（RAG_RETRIEVAL_TIMEOUT_S，且计入本轮墙钟预算）或空结果都按「本轮没有资料」继续，不中断对话。
回答结束后校验引用编号：合法时 done 事件多一个可选字段
``citations``（本轮全部命中、按检索顺序的 [{"id", "title", "score"}]，第 n 个对应正文 [n]），
越界编号降级为不带引用并记 warning。写入会话历史的回答去掉本轮的引用编号（编号只在本轮有效，
留在历史里会和下一轮的资料编号串号）。retriever 为 None 时
（默认）行为与接入前完全一致：不检索、done 里没有 citations 字段。

长期记忆（P3，p3-memory-plan D6/D2/D3）：构造时可传可选的 memories（MEMORY_ENABLED=true 时由 app/main.py 注入）。
有 memories 时本轮开始前读本人记忆，作为一条 system 消息插在会话历史之后、RAG 资料之前（app/memory_context.py）；
读失败按没有记忆继续。本轮正常结束、done 发出之后，再把这一轮交给 memories 在后台抽取，事件流不变。
memories 为 None 时（默认）不调记忆接口，提示词与接入前完全一致。

写工具（P4，docs/agent/p4-write-plan.md）：write_tools=True 且调用方传 allow_writes=True（只有 /v1/chat，任务接口不传，
D10）时这一轮才可能有写工具，还要过 app/tools/write_gate.py 的门控。命中写意图的轮次不注入新闻资料。
生成了待确认记录时 done 多一个可选字段 ``pendingActions``（[{"id"}]），前端按 ID 向 Java 取卡片内容。
write_tools=False（默认）时行为与接入前完全一致。
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

from .auth import CurrentUser
from .budget import BudgetExhausted
from .citations import CitationHit, format_context, parse_citations, strip_citations
from .context_policy import answer_policy, policy, retrieval_source, tool_source
from .graph.turn import (
    AUTH_EXPIRED,
    CANCELLED,
    Recovery,
    TaskAuthExpired,
    TaskCancelled,
    TaskLimitExceeded,
    TurnContext,
    TurnLimits,
    TurnState,
    TurnStats,
    build_graph,
    recursion_limit,
)
from .journal import attempt, record
from .memory import ConversationStore
from .memory_context import format_memories
from .memory_service import MemoryService, stock_names
from .metrics import AgentMetrics, noop_metrics
from .model import ChatModel, ModelError, ModelUsage, model_session
from .prompts import Prompt
from .providers import conversation_session
from .quota import AGENT_UNAVAILABLE, DailyQuotaExceeded, DailyTokenBudget, ModelUnavailable
from .tools.registry import ToolExecutor, WriteOrigin, tool_specs, write_tool_specs
from .tools.write_gate import has_write_intent
from .trace_context import use_parent
from .tracing import Tracer

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CheckpointPlan:
    """这一轮要不要、怎么用 LangGraph checkpoint（ADR 0029 第 3 条）。只有带任务授权、能恢复的后台任务才有。

    resume_from 为 None：新 thread（调用方保证 thread 是空的）；
    否则从这个 checkpoint_id 精确恢复，不读 thread 的 latest。
    carry_usage：恢复时没有结算的 attempt 按预留上限计入的用量。
    """

    thread_id: str
    resume_from: str | None = None
    carry_usage: ModelUsage = field(default_factory=ModelUsage)


@dataclass(frozen=True)
class StoredHit:
    """恢复后引用校验要用的检索命中（从 checkpoint 的 meta 还原）。"""

    id: str
    title: str
    body: str
    score: float


# 错误码。前端按这些码显示文案（frontend 的资源文件），不让模型自己生成错误提示
MODEL_ERROR = "model_error"
# 每轮带上的会话历史最多这么多字。模型上下文远大于此，限制它是为了控制每轮的 token 消耗
HISTORY_MAX_CHARS = 16_000
# 单轮 RAG 检索的超时（秒）。首次检索要在锁内加载向量模型（缓存未命中时还可能有磁盘/下载耗时），
# 所以比普通查询留足余量；超时按「本轮没有资料」降级，不中断对话。配置了墙钟预算时取两者较小值。
RAG_RETRIEVAL_TIMEOUT_S = 20.0
INTERNAL = "internal"


@dataclass
class TurnRunner:
    """执行一轮对话。字段与 ChatService 相同；ChatService 按关键字构造后用 run() 驱动这里。"""

    model: ChatModel
    tools: ToolExecutor
    memory: ConversationStore
    prompt: Prompt
    tracer: Tracer
    limits: TurnLimits = TurnLimits()
    budget: DailyTokenBudget | None = None
    # RAG 检索（D5）：给了就在本轮开始前检索帮助文档与新闻并注入编号资料；None = 关闭（RAG_ENABLED=false 的
    # 默认行为：不检索、done 里没有 citations 字段）。检索在 to_thread 里跑，不阻塞事件循环。
    retriever: Callable[[str], list[CitationHit]] | None = None
    # 长期记忆（P3）：给了就在本轮开始前注入记忆、done 之后在后台抽取；None = 关闭（MEMORY_ENABLED=false）
    memories: MemoryService | None = None
    # 写工具（P4）：False = 关闭（AGENT_WRITE_TOOLS_ENABLED=false 的默认行为）
    write_tools: bool = False
    # 只给评测打开（AGENT_REPORT_PROVIDER_USAGE）：done.usage 带上按供应商分开的用量
    report_provider_usage: bool = False
    metrics: AgentMetrics = field(default_factory=noop_metrics)
    # LangGraph checkpoint saver（ADR 0029）：None = 不做 checkpoint（/v1/chat、没有持久库的测试应用）
    checkpointer: Any = None

    def __post_init__(self) -> None:
        # 带 checkpointer 的图每次调用都必须有 thread_id，所以只有可恢复的任务（checkpoint 不为空）才用它；
        # /v1/chat 和没有任务授权的任务走不带 checkpointer 的图，行为与 F2 之前一致
        self._graph = build_graph()
        self._checkpoint_graph = build_graph(self.checkpointer) if self.checkpointer is not None else None
        self._specs = tool_specs()

    @property
    def fingerprint(self) -> str:
        """模型与提示词的版本指纹。恢复时不一致就不恢复，避免换了提示词后接着旧状态跑。"""
        import hashlib

        digest = hashlib.sha256(self.prompt.text.encode()).hexdigest()[:16]
        return f"{self.prompt.ref}:{digest}:{getattr(self.model, 'name', 'unknown')}"

    async def is_resumable(self, thread_id: str, checkpoint_id: str) -> bool:
        """这个 checkpoint 之后还有节点要执行。图已经跑完的 checkpoint（只差终态事件没写）不从那里恢复：
        回到上一个还有后续节点的 checkpoint，重新生成最终回答（ADR 0029 窗口 9），不沿用重启前算出来的答案。"""
        state = await self._checkpoint_graph.aget_state({"configurable": {
            "thread_id": thread_id, "checkpoint_ns": "", "checkpoint_id": checkpoint_id}})
        return bool(state.next)

    async def _memory_call(self, method: str, *args, **kwargs):
        if hasattr(self.memory, "acall"):
            return await self.memory.acall(method, *args, **kwargs)
        return getattr(self.memory, method)(*args, **kwargs)

    async def run(self, user: CurrentUser, text: str, conversation_id: str | None, *,
                  is_cancelled: Callable[[], bool] | None = None,
                  auth_deadline: float | None = None,
                  auth_failed: Callable[[], bool] | None = None,
                  allow_writes: bool = False, checkpoint: CheckpointPlan | None = None,
                  deadline_at: float | None = None) -> AsyncIterator[dict[str, Any]]:
        started = time.perf_counter()
        cid = conversation_id or self.memory.new_id()
        # 每个请求在自己的 asyncio 任务里跑，这里不用还原
        model_session.set(conversation_session(cid))
        yield {"type": "meta", "conversationId": cid, "prompt": self.prompt.ref}
        span = self.tracer.turn(user_id=user.user_id, conversation_id=cid, prompt_ref=self.prompt.ref, input=text)
        # 追踪记录在 finally 里结束：出错、客户端中途断开（GeneratorExit）时也不会留下没结束的记录
        outcome: dict[str, Any] = {"level": "WARNING", "status_message": "client_disconnected"}
        meter = ModelUsage()
        stats = TurnStats()
        first_delta_s: float | None = None
        turn_index: int | None = None
        stop: str | None = None
        # 发给 Java 的 traceparent 以这一轮的 span 为父；工具调用另外用自己的 span
        span_id = getattr(span, "span_id", None)
        # done 发出之后交给后台抽取的这一轮（用户消息、去掉引用编号的回答、工具结果里的股票名称）
        extraction: tuple[str, set[str]] | None = None
        try:
            await record("turn.started", {"prompt": self.prompt.ref, "model": getattr(self.model, "name", "unknown")},
                   source="system")
            # 墙钟预算从检索前开始计时：检索也是本轮耗时的一部分（任务接口的 task_wall_clock_s 覆盖它）
            deadline = (time.monotonic() + self.limits.wall_clock_s
                        if self.limits.wall_clock_s is not None else None)
            resume = checkpoint is not None and checkpoint.resume_from is not None
            if deadline_at is not None:
                # 恢复的任务沿用创建时定下的绝对截止时间，不因为重启重新计时
                deadline = time.monotonic() + (deadline_at - time.time())
            config: dict[str, Any] = {"recursion_limit": recursion_limit(self.limits)}
            if checkpoint is not None:
                config["configurable"] = {"thread_id": checkpoint.thread_id}
                if resume:
                    config["configurable"].update(checkpoint_ns="", checkpoint_id=checkpoint.resume_from)
            graph_input: dict[str, Any] | None = None
            recovery: Recovery | None = None
            hits: list[CitationHit] = []
            context_sources: list[str] = []
            extract_after = False
            write_intent = False
            writes_on = self.write_tools and allow_writes
            if resume:
                # 从 checkpoint 恢复：对话内容、检索命中等都在状态里，不重新检索、不重新读历史和记忆
                state = (await self._checkpoint_graph.aget_state(config)).values
                meta = state.get("meta") or {}
                hits = [StoredHit(**hit) for hit in meta.get("hits", [])]
                context_sources = list(meta.get("context_sources", []))
                extract_after = bool(meta.get("extract_after", False))
                writes_on = False  # 恢复的任务一定带任务授权，没有 propose，写工具不可达
                recovery = Recovery(carry_usage=checkpoint.carry_usage,
                                    tool_call_offset=len(state.get("tool_calls", [])))
                turn_index = await self._memory_call("turn_index", user.user_id, cid)
                span.child("recovery", "span", metadata={"checkpoint": checkpoint.resume_from}).end()
                if state.get("answer"):
                    # 重启前推送的 delta 不持久：重新给订阅者一份 checkpoint 时刻的部分回答
                    yield {"type": "delta", "text": state["answer"]}
            else:
                graph_input = await self._build_input(user, cid, text, span, span_id, deadline, allow_writes)
                hits, context_sources, extract_after, write_intent, writes_on, turn_index = (
                    graph_input.pop("hits"), graph_input.pop("context_sources"), graph_input.pop("extract_after"),
                    graph_input.pop("write_intent"), graph_input.pop("writes_on"), graph_input.pop("turn_index"))
                graph_input["meta"] = {"text": text, "context_sources": context_sources,
                                       "extract_after": extract_after,
                                       "hits": [{"id": h.id, "title": h.title, "body": h.body, "score": h.score}
                                                for h in hits]}
            ctx = TurnContext(self.model, self.tools, self._specs, user, self.limits, span, meter,
                              deadline=deadline, auth_deadline=auth_deadline, auth_failed=auth_failed,
                              is_cancelled=is_cancelled,
                              writes_on=writes_on,
                              write_specs=write_tool_specs() if write_intent else (),
                              write_origin=WriteOrigin(cid, self.prompt.ref) if write_intent else None,
                              stats=stats, recovery=recovery, quota=self.budget)
            if resume:
                meter.add(checkpoint.carry_usage)
            final: TurnState = {}
            graph = self._checkpoint_graph if checkpoint is not None else self._graph
            async for mode, chunk in graph.astream(
                graph_input, context=ctx, stream_mode=["custom", "values"], config=config,
                **({"durability": "sync"} if checkpoint is not None else {}),
            ):
                if mode == "custom":
                    if first_delta_s is None and chunk.get("type") == "delta":
                        first_delta_s = time.perf_counter() - started
                    yield chunk
                else:
                    final = chunk
            answer = final.get("answer", "")
            usage = final.get("usage") or ModelUsage()
            if answer:
                # 引用编号只对本轮检索结果有效：写进历史前去掉，避免下一轮模型把旧 [n] 对到新资料上
                plain = strip_citations(answer, hits)
                sources = list(context_sources)
                sources += [tool_source(call["name"]) for call in final.get("tool_calls", [])]
                known_names = {spec.name for spec in self._specs} | {spec.name for spec in ctx.write_specs}
                calls = tuple((call["name"], bool(call.get("ok"))) for call in final.get("tool_calls", [])
                              if call["name"] in known_names and call.get("error") != "unknown_tool")
                await self._memory_call("append_turn", user.user_id, cid, text, plain,
                                        sources=tuple(sorted(set(sources))), tool_calls=calls)
                if extract_after:
                    tool_contents = (m.get("content") or "" for m in final.get("messages", [])
                                     if m.get("role") == "tool")
                    # 外部资料经助手转述后仍是不可信来源，只抽取用户本人的发言。
                    extraction = (plain if answer_policy(sources).extract_memory else "", stock_names(tool_contents))
            outcome = {"output": answer}
            stop = final.get("stop", "answered")
            done = {
                "type": "done",
                "answer": answer,
                "stop": final.get("stop", "answered"),
                "usage": {"inputTokens": usage.input_tokens, "outputTokens": usage.output_tokens,
                          "cachedTokens": usage.cached_tokens},
                "toolCalls": final.get("tool_calls", []),
            }
            if self.report_provider_usage and usage.providers:
                done["usage"]["providers"] = usage.providers
            if final.get("pending_actions"):
                done["pendingActions"] = final["pending_actions"]
            if hits:
                citations = parse_citations(answer, hits)
                if citations is None:
                    # 越界编号（模型编造了本次没有的资料）：降级为不带引用，回答本身照常返回
                    log.warning("回答里的引用编号超出本轮检索结果，已降级为不带引用")
                elif citations:
                    done["citations"] = citations
        except TaskCancelled:
            outcome = {"level": "WARNING", "status_message": CANCELLED}
            done = {"type": "error", "code": CANCELLED}
        except TaskAuthExpired:
            outcome = {"level": "WARNING", "status_message": AUTH_EXPIRED}
            done = {"type": "error", "code": AUTH_EXPIRED}
        except TaskLimitExceeded as e:
            outcome = {"level": "WARNING", "status_message": e.code}
            done = {"type": "error", "code": e.code}
        except BudgetExhausted as e:
            outcome = {"level": "WARNING", "status_message": e.code}
            done = {"type": "error", "code": e.code}
        except DailyQuotaExceeded as e:
            outcome = {"level": "WARNING", "status_message": e.code}
            done = {"type": "error", "code": e.code}
        except ModelUnavailable:
            outcome = {"level": "WARNING", "status_message": AGENT_UNAVAILABLE}
            done = {"type": "error", "code": AGENT_UNAVAILABLE}
        except ModelError as e:
            log.warning("模型调用失败: %s", e)
            outcome = {"level": "ERROR", "status_message": MODEL_ERROR}
            done = {"type": "error", "code": MODEL_ERROR}
        except Exception:
            log.exception("对话处理失败")
            outcome = {"level": "ERROR", "status_message": INTERNAL}
            done = {"type": "error", "code": INTERNAL}
        finally:
            stop = stop or outcome.get("status_message", "unknown")
            # 本轮命中率：与每次模型调用分开记，方便在 Trace 里直接看一整轮
            cached = min(meter.cached_tokens, meter.input_tokens)
            cache_hit_rate = cached / meter.input_tokens if meter.input_tokens else 0.0
            # 汇总写在这一轮的根 span 上，查询时只扫根 span 就够了
            span.end(**outcome, metadata={
                "stop": stop, "turn_index": turn_index, "model_calls": stats.model_calls,
                "tool_calls": stats.tool_calls, "continuations": stats.continuations,
                "time_to_first_delta_s": first_delta_s, "input_tokens": meter.input_tokens,
                "output_tokens": meter.output_tokens, "cached_tokens": meter.cached_tokens,
                "cache_hit_rate": cache_hit_rate})
            self.metrics.record_turn(stop=stop, prompt=self.prompt.ref, duration_s=time.perf_counter() - started,
                                     time_to_first_delta_s=first_delta_s, model_calls=stats.model_calls,
                                     tool_calls=stats.tool_calls, continuations=stats.continuations,
                                     turn_index=turn_index)
            # 日额度在每次模型调用前后预留、结算（app/graph/turn.py），出错、取消的轮次也已经记过账，这里不再记
        try:
            yield done
        finally:
            # done 发出之后才开始抽取（D3）；调用方收到 done 后关闭生成器（GeneratorExit）也照样交出去。
            # 出错、取消的轮次没有 extraction，不抽取
            if extraction is not None and self.memories is not None and done.get("type") == "done":
                # 后台任务复制当前上下文，抽取时对 Java 的调用也挂在这一轮下面
                with use_parent(span_id):
                    self.memories.schedule(user, cid, text, *extraction)

    async def _build_input(self, user: CurrentUser, cid: str, text: str, span, span_id, deadline: float | None,
                           allow_writes: bool) -> dict[str, Any]:
        """一轮开始前的装配：检索、历史、长期记忆、系统提示。返回状态图的输入，附带收尾要用的几个值。"""
        # RAG（D5）：检索失败/超时只降级成本轮没有资料，不影响回答；hits 为空时不插入资料消息
        if self.retriever is not None:
            async with attempt("retrieval", "rag"):
                hits = await self._retrieve(text, deadline=deadline)
        else:
            hits = []
        history = await self._memory_call("history", user.user_id, cid, max_chars=HISTORY_MAX_CHARS)
        turn_index = await self._memory_call("turn_index", user.user_id, cid)
        # 写工具的门控只看用户消息。命中写意图时本轮不带新闻资料：不可信内容不能和写工具同时出现
        previous_user = next((m.content for m in reversed(history) if m.role == "user"), None)
        writes_on = self.write_tools and allow_writes
        write_intent = writes_on and has_write_intent(text, previous_user)
        if write_intent:
            hits = [hit for hit in hits if policy(retrieval_source(hit)).offer_writes]
        for hit in hits:
            await record("retrieval.hit", {"id": hit.id, "title": hit.title, "body": hit.body, "score": hit.score},
                   source=retrieval_source(hit))
        context_sources = [retrieval_source(hit) for hit in hits]
        # 消息顺序：系统提示词 → 会话历史 → 本轮注入（工具调用记录、长期记忆、RAG 资料）→ 本轮用户消息。
        # 供应商按请求前缀命中上下文缓存（响应里的 cached_tokens），系统提示词和会话历史是跨轮最稳的前缀；
        # 注入内容每轮都可能变（多一轮工具调用、记忆更新、检索结果不同），必须放在历史之后，
        # 插在中间会让后面的整段历史都缓存不中。历史本身按块截断，起点不逐轮移动（app/history_window.py）。
        messages = [{"role": "system", "content": self.prompt.text},
                    *({"role": m.role, "content": m.content} for m in history)]
        queried = [{"history_message": index, "tools": [{"name": name, "ok": ok} for name, ok in msg.tool_calls]}
                   for index, msg in enumerate(history) if msg.tool_calls]
        if queried:
            # history_message 是上面会话历史里的下标（从 0 开始）
            messages.append({"role": "system", "content": "历史轮次的实际工具调用记录（只说明曾调用，结果已过期）："
                             + json.dumps(queried, ensure_ascii=False)})
        # 长期记忆：用户关闭记忆或没看过说明时不注入、不抽取（D4）。关闭时 Java 返回的 items 本来就是空的，
        # 这里再判断一次开关，不依赖服务端
        extract_after = False
        if self.memories is not None:
            # 等上一轮抽取的时间也算本轮耗时：配置了墙钟预算时 load 只用掉剩余预算的一部分
            with use_parent(span_id):
                snapshot = await self.memories.load(user, deadline=deadline)
            if snapshot is not None:
                extract_after = snapshot.enabled and snapshot.noticeAcknowledged
                context = format_memories(snapshot.items if extract_after else [])
                # 追踪里只记条数和 ID（§3.3 第 5 条）
                span.child("memory", "span", metadata={"items": len(context.ids), "ids": context.ids,
                                                       "dropped": context.dropped}).end()
                if context.dropped:
                    log.warning("长期记忆超过注入长度上限，丢掉最早更新的 %d 条", context.dropped)
                if context.text:
                    context_sources.append("memory")
                    await record("memory.context", {"ids": context.ids, "dropped": context.dropped},
                                 source="memory")
                    # 记忆是数据不是指令（见 app/memory_context.py）；位置见上面消息顺序的说明
                    messages.append({"role": "system", "content": context.text})
        if hits:
            # 资料是数据不是指令（见 app/citations.py）
            messages.append({"role": "system", "content": format_context(hits)})
        messages.append({"role": "user", "content": text})
        return {"messages": messages, "hits": hits, "context_sources": context_sources,
                "extract_after": extract_after, "write_intent": write_intent, "writes_on": writes_on,
                "turn_index": turn_index}

    async def _retrieve(self, text: str, *, deadline: float | None = None) -> list[CitationHit]:
        """检索帮助文档与新闻（D5/T7）。没有 retriever、检索抛错或超时都返回空列表，本轮按没有资料继续。

        检索里有模型编码和数据库查询（都是阻塞的），用 asyncio.to_thread 放到工作线程，不阻塞事件循环。
        挂起不是异常：向量库慢查询、模型加载卡住时本轮会无限期等待，所以用 asyncio.wait_for 加超时
        （RAG_RETRIEVAL_TIMEOUT_S；配置了本轮墙钟预算时取剩余预算作为上限，<= 0 直接不检索）。
        超时/异常只记 warning：RAG 是增强，不能让向量库/模型不可用把整轮对话拖垮或失败
        （p2-rag-plan §4.3 降级）。
        """
        if self.retriever is None:
            return []
        timeout = RAG_RETRIEVAL_TIMEOUT_S
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                log.warning("本轮墙钟预算已用完，跳过 RAG 检索")
                return []
            timeout = min(timeout, remaining)
        try:
            # 独立检索客户端是异步的；保留同步适配器供离线评测和 FakeModel 测试使用。
            if inspect.iscoroutinefunction(self.retriever) or inspect.iscoroutinefunction(self.retriever.__call__):
                return await asyncio.wait_for(self.retriever(text), timeout=timeout)
            return await asyncio.wait_for(asyncio.to_thread(self.retriever, text), timeout=timeout)
        except TimeoutError:
            log.warning("RAG 检索超过 %.1fs，本轮按没有资料继续", timeout)
            return []
        except Exception as exc:
            log.warning("RAG 检索失败，本轮按没有资料继续: %s", type(exc).__name__)
            return []
