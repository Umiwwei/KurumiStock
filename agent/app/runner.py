"""一轮对话的执行核心（TurnRunner）。

从 ChatService 抽出来（M2-A），供同步 /v1/chat（app/chat.py 的 ChatService）和 M2 后台任务共用：
事件格式、错误码、限额、追踪、计费都在这里，调用方只负责消费事件流（SSE / 任务日志）并做装配。

事件格式见 app/chat.py 的模块注释（meta / delta / tool_call / tool_result / done / error）。

取消与身份过期（M2）：调用方可以传 is_cancelled / auth_deadline；状态图在每次模型调用和每次工具调用前
检查，已取消或 JWT 到期时分别抛 TaskCancelled / TaskAuthExpired（见 app/graph/turn.py），这里把它们转成
error(code=cancelled) / error(code=auth_expired) 终结事件，并且照常结束追踪 span、给已经消耗的 token 记账。
/v1/chat 不传这两项，可观察行为与抽出前完全一致。

引用（D5，p2-rag-plan §4.3）：构造时可传可选的 retriever（RAG_ENABLED=true 时由 app/main.py 注入）。
有 retriever 时本轮先检索帮助文档与新闻（T7 起两路），把带编号的资料作为一条 system 消息插在系统提示词
之后；检索异常、超时（RAG_RETRIEVAL_TIMEOUT_S，且计入本轮墙钟预算）或空结果都按「本轮没有资料」继续，不中断对话。
回答结束后校验引用编号：合法时 done 事件多一个可选字段
``citations``（本轮全部命中、按检索顺序的 [{"id", "title", "score"}]，第 n 个对应正文 [n]），
越界编号降级为不带引用并记 warning。写入会话历史的回答去掉本轮的引用编号（编号只在本轮有效，
留在历史里会和下一轮的资料编号串号）。retriever 为 None 时
（默认）行为与接入前完全一致：不检索、done 里没有 citations 字段。
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

from .auth import CurrentUser
from .budget import BudgetExhausted
from .citations import CitationHit, format_context, parse_citations, strip_citations
from .graph.turn import (
    AUTH_EXPIRED,
    CANCELLED,
    TaskAuthExpired,
    TaskCancelled,
    TaskLimitExceeded,
    TurnContext,
    TurnLimits,
    TurnState,
    build_graph,
    recursion_limit,
)
from .memory import ConversationStore
from .model import ChatModel, ModelError, ModelUsage
from .prompts import Prompt
from .quota import AGENT_UNAVAILABLE, DailyTokenBudget, ModelUnavailable
from .tools.registry import ToolExecutor, tool_specs
from .tracing import Tracer

log = logging.getLogger(__name__)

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

    def __post_init__(self) -> None:
        self._graph = build_graph()
        self._specs = tool_specs()

    async def run(self, user: CurrentUser, text: str, conversation_id: str | None, *,
                  is_cancelled: Callable[[], bool] | None = None,
                  auth_deadline: float | None = None) -> AsyncIterator[dict[str, Any]]:
        cid = conversation_id or self.memory.new_id()
        yield {"type": "meta", "conversationId": cid, "prompt": self.prompt.ref}
        span = self.tracer.turn(user_id=user.user_id, conversation_id=cid, prompt_ref=self.prompt.ref, input=text)
        # 追踪记录在 finally 里结束：出错、客户端中途断开（GeneratorExit）时也不会留下没结束的记录
        outcome: dict[str, Any] = {"level": "WARNING", "status_message": "client_disconnected"}
        meter = ModelUsage()
        try:
            # 墙钟预算从检索前开始计时：检索也是本轮耗时的一部分（任务接口的 task_wall_clock_s 覆盖它）
            deadline = (time.monotonic() + self.limits.wall_clock_s
                        if self.limits.wall_clock_s is not None else None)
            # RAG（D5）：检索失败/超时只降级成本轮没有资料，不影响回答；hits 为空时不插入资料消息
            hits = await self._retrieve(text, deadline=deadline)
            history = self.memory.history(user.user_id, cid, max_chars=HISTORY_MAX_CHARS)
            messages = [{"role": "system", "content": self.prompt.text}]
            if hits:
                # 插在系统提示词之后、会话历史与用户消息之前；资料是数据不是指令（见 app/citations.py）
                messages.append({"role": "system", "content": format_context(hits)})
            messages += [*({"role": m.role, "content": m.content} for m in history),
                         {"role": "user", "content": text}]
            ctx = TurnContext(self.model, self.tools, self._specs, user, self.limits, span, meter,
                              deadline=deadline, auth_deadline=auth_deadline, is_cancelled=is_cancelled)
            final: TurnState = {}
            async for mode, chunk in self._graph.astream(
                {"messages": messages}, context=ctx, stream_mode=["custom", "values"],
                config={"recursion_limit": recursion_limit(self.limits)},
            ):
                if mode == "custom":
                    yield chunk
                else:
                    final = chunk
            answer = final.get("answer", "")
            usage = final.get("usage") or ModelUsage()
            if answer:
                # 引用编号只对本轮检索结果有效：写进历史前去掉，避免下一轮模型把旧 [n] 对到新资料上
                self.memory.append_turn(user.user_id, cid, text, strip_citations(answer, hits))
            outcome = {"output": answer}
            done = {
                "type": "done",
                "answer": answer,
                "stop": final.get("stop", "answered"),
                "usage": {"inputTokens": usage.input_tokens, "outputTokens": usage.output_tokens,
                          "cachedTokens": usage.cached_tokens},
                "toolCalls": final.get("tool_calls", []),
            }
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
            span.end(**outcome)
            # 出错的轮次也要记账：失败前的模型调用已经消耗了 token
            if self.budget is not None:
                self.budget.charge(user.user_id, meter.total)
        yield done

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
            return await asyncio.wait_for(asyncio.to_thread(self.retriever, text), timeout=timeout)
        except TimeoutError:
            log.warning("RAG 检索超过 %.1fs，本轮按没有资料继续", timeout)
            return []
        except Exception:
            log.warning("RAG 检索失败，本轮按没有资料继续", exc_info=True)
            return []
