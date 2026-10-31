"""一轮对话的执行核心（TurnRunner）。

从 ChatService 抽出来（M2-A），供同步 /v1/chat（app/chat.py 的 ChatService）和 M2 后台任务共用：
事件格式、错误码、限额、追踪、计费都在这里，调用方只负责消费事件流（SSE / 任务日志）并做装配。

事件格式见 app/chat.py 的模块注释（meta / delta / tool_call / tool_result / done / error）。

取消与身份过期（M2）：调用方可以传 is_cancelled / auth_deadline；状态图在每次模型调用和每次工具调用前
检查，已取消或 JWT 到期时分别抛 TaskCancelled / TaskAuthExpired（见 app/graph/turn.py），这里把它们转成
error(code=cancelled) / error(code=auth_expired) 终结事件，并且照常结束追踪 span、给已经消耗的 token 记账。
/v1/chat 不传这两项，可观察行为与抽出前完全一致。
"""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

from .auth import CurrentUser
from .budget import BudgetExhausted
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
            history = self.memory.history(user.user_id, cid, max_chars=HISTORY_MAX_CHARS)
            messages = [{"role": "system", "content": self.prompt.text},
                        *({"role": m.role, "content": m.content} for m in history),
                        {"role": "user", "content": text}]
            deadline = (time.monotonic() + self.limits.wall_clock_s
                        if self.limits.wall_clock_s is not None else None)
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
