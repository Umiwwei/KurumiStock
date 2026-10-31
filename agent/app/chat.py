"""一轮对话：装配提示词、会话记忆和状态图，产出给前端的事件流。

事件（SSE 的 event 名 → data 的 JSON）：

| event | data | 说明 |
|---|---|---|
| meta | conversationId, prompt | 第一条事件。prompt 是「名称@版本」 |
| delta | text | 回答的一段文字，按顺序拼起来就是完整回答 |
| tool_call | name, args | 开始调用一个工具 |
| tool_result | name, ok, error | 工具调用结束；error 是错误码 |
| done | answer, stop, usage, toolCalls | 最后一条事件。stop: answered / output_limit |
| error | code | 出错时代替 done 作为最后一条事件。给用户看的文案由前端按 code 映射 |

error 的 code：model_error（模型调用失败，已重试一次）、agent_unavailable（熔断中）、internal。
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from .auth import CurrentUser
from .graph.turn import TurnContext, TurnLimits, TurnState, build_graph, recursion_limit
from .memory import ConversationStore
from .model import ChatModel, ModelError, ModelUsage
from .prompts import Prompt
from .quota import AGENT_UNAVAILABLE, DailyTokenBudget, ModelUnavailable
from .tools.registry import ToolExecutor, tool_specs
from .tracing import Tracer

log = logging.getLogger(__name__)

# 错误码。前端按这些码显示文案（frontend 的资源文件），不让模型自己生成错误提示
MODEL_ERROR = "model_error"
INTERNAL = "internal"


@dataclass
class ChatService:
    model: ChatModel
    tools: ToolExecutor
    memory: ConversationStore
    prompt: Prompt
    tracer: Tracer
    limits: TurnLimits = TurnLimits()
    budget: DailyTokenBudget | None = None

    def __post_init__(self) -> None:
        self._graph = build_graph()
        self._specs = tool_specs()

    async def turn(self, user: CurrentUser, text: str, conversation_id: str | None) -> AsyncIterator[dict[str, Any]]:
        cid = conversation_id or self.memory.new_id()
        yield {"type": "meta", "conversationId": cid, "prompt": self.prompt.ref}
        history = self.memory.history(user.user_id, cid)
        messages = [{"role": "system", "content": self.prompt.text},
                    *({"role": m.role, "content": m.content} for m in history),
                    {"role": "user", "content": text}]
        span = self.tracer.turn(user_id=user.user_id, conversation_id=cid, prompt_ref=self.prompt.ref, input=text)
        meter = ModelUsage()
        ctx = TurnContext(self.model, self.tools, self._specs, user, self.limits, span, meter)
        final: TurnState = {}
        try:
            async for mode, chunk in self._graph.astream(
                {"messages": messages}, context=ctx, stream_mode=["custom", "values"],
                config={"recursion_limit": recursion_limit(self.limits)},
            ):
                if mode == "custom":
                    yield chunk
                else:
                    final = chunk
        except ModelUnavailable:
            span.end(level="WARNING", status_message=AGENT_UNAVAILABLE)
            yield {"type": "error", "code": AGENT_UNAVAILABLE}
            return
        except ModelError as e:
            log.warning("模型调用失败: %s", e)
            span.end(level="ERROR", status_message=MODEL_ERROR)
            yield {"type": "error", "code": MODEL_ERROR}
            return
        except Exception:
            log.exception("对话处理失败")
            span.end(level="ERROR", status_message=INTERNAL)
            yield {"type": "error", "code": INTERNAL}
            return
        finally:
            # 出错的轮次也要记账：失败前的模型调用已经消耗了 token
            if self.budget is not None:
                self.budget.charge(user.user_id, meter.total)
        answer = final.get("answer", "")
        usage = final.get("usage") or ModelUsage()
        if answer:
            self.memory.append_turn(user.user_id, cid, text, answer)
        span.end(output=answer)
        yield {
            "type": "done",
            "answer": answer,
            "stop": final.get("stop", "answered"),
            "usage": {"inputTokens": usage.input_tokens, "outputTokens": usage.output_tokens,
                      "cachedTokens": usage.cached_tokens},
            "toolCalls": final.get("tool_calls", []),
        }
