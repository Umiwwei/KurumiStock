"""外部调用的 attempt 标识（ADR 0029 第 5 条）。

每次外部调用（模型、Java 工具、检索）发起前生成 attempt_id，`attempt_open` 事件落库；返回时写 `attempt_close`。
进程在两者之间死掉，恢复时这个 attempt 仍是 open：用量未知，按预留上限计费，重试和恢复一律用新的 attempt。
调用 Java 时 attempt_id 放进 `X-Agent-Attempt` 头，便于和 Java 的日志对账。

这个模块只放上下文变量，不依赖别的 app 模块：journal（写事件）和 kurumi 客户端（带请求头）都要读它。
"""

from __future__ import annotations

from contextvars import ContextVar

# 只有带 checkpoint 的任务（有任务授权、能恢复）才记 attempt 事件，其他任务和 /v1/chat 的事件量不变
attempts_enabled: ContextVar[bool] = ContextVar("attempts_enabled", default=False)
# 正在进行的外部调用；调 Java 时当请求头发出，checkpoint_committed 也引用它
current_attempt: ContextVar[str | None] = ContextVar("current_attempt", default=None)
