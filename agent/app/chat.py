"""一轮对话：装配提示词、会话记忆和状态图，产出给前端的事件流。

事件（SSE 的 event 名 → data 的 JSON）：

| event | data | 说明 |
|---|---|---|
| meta | conversationId, prompt | 第一条事件。prompt 是「名称@版本」 |
| delta | text | 回答的一段文字，按顺序拼起来就是完整回答 |
| tool_call | name, args | 开始调用一个工具 |
| tool_result | name, ok, error | 工具调用结束；error 是错误码 |
| done | answer, stop, usage, toolCalls | 最后一条事件。stop: answered / output_limit / filtered |
| error | code | 出错时代替 done 作为最后一条事件。给用户看的文案由前端按 code 映射 |

error 的 code：model_error（模型调用失败，已重试一次）、agent_unavailable（熔断中）、
budget_daily_exhausted / budget_monthly_exhausted（全站额度用尽，见 app/budget.py）、
task_budget_exhausted / task_timeout（配置了任务级 token/墙钟预算且用尽，M2 任务接口用）、internal。

模型因 finish_reason=length 被截断、且任务输出预算还有剩余时，会在状态图里自动续写同一回答
（见 app/graph/turn.py）；对前端仍然只有一个 done/error 终结事件，delta 依次拼接就是完整回答。
"""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from .auth import CurrentUser
from .budget import BudgetExhausted
from .graph.turn import TaskLimitExceeded, TurnContext, TurnLimits, TurnState, build_graph, recursion_limit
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
        span = self.tracer.turn(user_id=user.user_id, conversation_id=cid, prompt_ref=self.prompt.ref, input=text)
        # 追踪记录在 finally 里结束：出错、客户端中途断开（GeneratorExit）时也不会留下没结束的记录
        outcome: dict[str, Any] = {"level": "WARNING", "status_message": "client_disconnected"}
        meter = ModelUsage()
        try:
            history = self.memory.history(user.user_id, cid, max_chars=HISTORY_MAX_CHARS)
            messages = [{"role": "system", "content": self.prompt.text},
                        *({"role": m.role, "content": m.content} for m in history),
                        {"role": "user", "content": text}]
            deadline = (time.monotonic() + self.limits.wall_clock_s
                        if self.limits.wall_clock_s is not None else None)
            ctx = TurnContext(self.model, self.tools, self._specs, user, self.limits, span, meter,
                              deadline=deadline)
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
                self.memory.append_turn(user.user_id, cid, text, answer)
            outcome = {"output": answer}
            done = {
                "type": "done",
                "answer": answer,
                "stop": final.get("stop", "answered"),
                "usage": {"inputTokens": usage.input_tokens, "outputTokens": usage.output_tokens,
                          "cachedTokens": usage.cached_tokens},
                "toolCalls": final.get("tool_calls", []),
            }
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
