"""请求关联（ADR 0020 第 1 步）：同一个 Trace ID 从浏览器传到 Agent、Java，并写进日志。

只传 W3C traceparent，还没有 span。接入 OTel（第 2 步）时由它的传播器替换这里。

请求头来自浏览器，不可信：格式不对就生成新的，绝不把原值写进日志或转发出去。
ID 放在 contextvar 里：asyncio.create_task 和 LangGraph 的节点创建时会复制上下文，
所以后台任务（/v1/tasks 的 worker、长期记忆抽取）在请求结束后仍然带着这个 ID。
"""

from __future__ import annotations

import logging
import re
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from starlette.datastructures import MutableHeaders
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

log = logging.getLogger(__name__)

TRACEPARENT_HEADER = "traceparent"
TRACE_ID_HEADER = "X-Trace-Id"

_TRACEPARENT = re.compile(r"00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}")
_INVALID_TRACE_ID = "0" * 32
_INVALID_PARENT_ID = "0" * 16


@dataclass(frozen=True)
class TraceContext:
    trace_id: str
    # 这个服务发给下游时用的 parent-id
    parent_id: str

    @property
    def traceparent(self) -> str:
        return f"00-{self.trace_id}-{self.parent_id}-01"


_current: ContextVar[TraceContext | None] = ContextVar("trace_context", default=None)


def from_traceparent(value: str | None) -> TraceContext:
    """沿用请求头里合法的 Trace ID；缺失或不合法时生成新的。parent-id 总是新生成。"""
    match = _TRACEPARENT.fullmatch(value) if value else None
    if match and match[1] != _INVALID_TRACE_ID and match[2] != _INVALID_PARENT_ID:
        trace_id = match[1]
    else:
        trace_id = secrets.token_hex(16)
    return TraceContext(trace_id, secrets.token_hex(8))


def current_trace_id() -> str | None:
    context = _current.get()
    return context.trace_id if context else None


def current_traceparent() -> str | None:
    context = _current.get()
    return context.traceparent if context else None


@contextmanager
def use_parent(parent_id: str | None) -> Iterator[None]:
    """这段代码发给下游的 traceparent 以 parent_id 为父 span，下游的 span 才能挂在它下面。

    没有 span（没开 OTel）时不变。
    """
    context = _current.get()
    if context is None or parent_id is None:
        yield
        return
    token = _current.set(TraceContext(context.trace_id, parent_id))
    try:
        yield
    finally:
        _current.reset(token)


class TraceContextMiddleware:
    """纯 ASGI 中间件：BaseHTTPMiddleware 会把流式响应放进另一个任务，不适合 SSE。"""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        values = [value for name, value in scope["headers"] if name == TRACEPARENT_HEADER.encode()]
        # 重复的 traceparent 按规范无效，当作没有
        header = values[0].decode("latin-1") if len(values) == 1 else None
        context = from_traceparent(header)

        response_started = False

        async def send_with_trace_id(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                MutableHeaders(scope=message)[TRACE_ID_HEADER] = context.trace_id
            await send(message)

        token = _current.set(context)
        try:
            await self.app(scope, receive, send_with_trace_id)
        except Exception as exc:
            # ServerErrorMiddleware 和 uvicorn 都在这层外面，到那里 ID 已经没了，所以在这里记录和回 500。
            # 只记异常类型，完整堆栈由 uvicorn 输出。回了 500 之后外层不会重复发送，只继续往上抛
            log.error("请求未处理的异常 error=%s", type(exc).__name__)
            if not response_started:
                await PlainTextResponse("Internal Server Error", status_code=500)(scope, receive, send_with_trace_id)
            raise
        finally:
            _current.reset(token)
