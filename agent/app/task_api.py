"""任务接口（M2）：把进程内任务注册表（app/tasks.py）暴露成 HTTP/SSE。

    POST   /v1/tasks                      {"message", "conversationId"?} + Idempotency-Key? → 202
    GET    /v1/tasks/{taskId}            任务快照
    GET    /v1/tasks                     status/limit/cursor 列表（默认只列 active）
    GET    /v1/tasks/{taskId}/events     SSE：snapshot + seq > after 的事件 + 实时（Last-Event-ID 重连）
    DELETE /v1/tasks/{taskId}            请求取消

详细契约见 agent/README.md 的「任务接口（M2）」。这一层只做鉴权、准入、参数校验、错误映射和
SSE 回放/实时衔接；任务状态机、事件 seq、取消和身份过期都在 app/tasks.py + app/runner.py 里。

错误体统一 `{"code": "..."}`，与现有 /v1/* 一致。任务总开关关闭时所有接口 404 tasks_disabled；
任务不存在或不属于当前用户时一律 404 task_not_found，不泄露存在性。
"""

from __future__ import annotations

import asyncio
import math
import re
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.types import Receive, Scope, Send

from .api import reject
from .auth import CurrentUser, current_user
from .budget import MonthlyBudget
from .metrics import AgentMetrics, instrument_sse
from .quota import AGENT_UNAVAILABLE, CircuitBreaker, DailyTokenBudget, RateLimiter, Rejection
from .sse import PING, format_sse, sse_with_id
from .tasks import (
    ACTIVE_STATUSES,
    TERMINAL_STATUSES,
    Task,
    TaskNotCancellable,
    TaskNotFound,
    TaskRegistry,
    TaskRejected,
)

router = APIRouter(prefix="/v1")
CONVERSATION_ID = r"^[0-9a-f]{32}$"
TASK_ID = re.compile(r"^[0-9a-f]{32}$")
IDEMPOTENCY_KEY_MAX = 128
TASK_STATUSES = frozenset({"queued", "running", "completed", "failed", "cancelled", "interrupted"})
TERMINAL_EVENTS = frozenset({"done", "error"})
User = Annotated[CurrentUser, Depends(current_user)]


class TaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    message: str = Field(min_length=1, max_length=2000)
    conversationId: str | None = Field(default=None, pattern=CONVERSATION_ID)


def _code_error(status_code: int, code: str) -> HTTPException:
    """带错误码的 HTTP 错误；main.py 的异常处理会输出成 `{"code": ...}`。"""
    return HTTPException(status_code, detail={"code": code})


def _registry(request: Request) -> TaskRegistry:
    """取任务注册表；总开关关闭时所有任务接口都是 404。"""
    registry: TaskRegistry = request.app.state.tasks
    if not registry.enabled:
        raise _code_error(status.HTTP_404_NOT_FOUND, "tasks_disabled")
    return registry


def _task(registry: TaskRegistry, user_id: int, task_id: str) -> Task:
    task = registry.get(user_id, task_id)
    if task is None:
        raise _code_error(status.HTTP_404_NOT_FOUND, "task_not_found")
    return task


def _admission(request: Request, user: CurrentUser) -> JSONResponse | None:
    """与 /v1/chat 相同的准入顺序：熔断 → 全站月预算 → 频率/日额度。不通过时返回带 Retry-After 的响应。"""
    breaker: CircuitBreaker = request.app.state.breaker
    if breaker.is_open:
        return reject(status.HTTP_503_SERVICE_UNAVAILABLE, Rejection(AGENT_UNAVAILABLE, breaker.retry_after_s()))
    monthly_budget: MonthlyBudget = request.app.state.monthly_budget
    exhausted = monthly_budget.check()
    if exhausted:
        return reject(status.HTTP_503_SERVICE_UNAVAILABLE, exhausted)
    limiter: RateLimiter = request.app.state.limiter
    budget: DailyTokenBudget = request.app.state.budget
    rejection = limiter.acquire(user.user_id) or budget.check(user.user_id, user.admin)
    if rejection:
        return reject(status.HTTP_429_TOO_MANY_REQUESTS, rejection)
    return None


def _valid_cursor(cursor: str) -> bool:
    """游标是不透明串 `<createdAt>:<taskId>`（tasks.py 生成）；这里先校验，非法直接 400。"""
    created_at, _, task_id = cursor.partition(":")
    if TASK_ID.match(task_id) is None:
        return False
    try:
        created = float(created_at)
    except ValueError:
        return False
    # nan/inf 也能被 float() 接受，但会让比较恒为 False（返回空页而不是 400），必须拒绝
    return math.isfinite(created)


def _cursor_of(task: Task) -> str:
    return f"{task.created_at}:{task.id}"


def _active_page(registry: TaskRegistry, user_id: int, limit: int,
                 cursor: str | None) -> tuple[list[Task], str | None]:
    """默认/active 列表：注册表只支持单状态过滤，这里按全局创建时间顺序翻页并过滤出 queued/running。

    游标仍是注册表的 `<createdAt>:<taskId>` 全序边界，所以不会跳过任何 active 任务。
    """
    collected: list[Task] = []
    current = cursor
    while True:
        page, next_cursor = registry.list(user_id, status=None, limit=100, cursor=current)
        collected.extend(task for task in page if task.status in ACTIVE_STATUSES)
        if len(collected) > limit:
            return collected[:limit], _cursor_of(collected[limit - 1])
        if next_cursor is None:
            return collected, None
        current = next_cursor


def _parse_after(after: str | None, last_event_id: str | None) -> int:
    """after query 优先，其次 Last-Event-ID；非法/负数/非整数一律从 0 开始回放。"""
    raw = after if after is not None else last_event_id
    if not raw:
        return 0
    try:
        seq = int(raw.strip())
    except (TypeError, ValueError):
        return 0
    return seq if seq >= 0 else 0


class _EventStreamingResponse(StreamingResponse):
    """关掉事件流时显式 aclose 生成器，并兜底释放每用户连接名额。

    Starlette 的 StreamingResponse 在客户端断开时只取消消费任务，不会 aclose body_iterator；
    如果生成器正好停在 yield 上，我们的 finally（unsubscribe / close_stream）要等异步生成器被 GC
    回收才执行，每用户 SSE 连接数会短暂虚高（重连被误判 too_many_streams）。这里在响应结束时补一次
    aclose，保证清理及时。

    还有一种更窄的窗口：客户端在响应开始前就断开，生成器一次都没迭代，finally 根本不会执行
    （未开始的异步生成器 aclose 不抛 GeneratorExit）。此时用 ``started`` 标记判断，由这里补做 close_stream，
    否则这个用户会永久少一个连接名额。
    """

    def __init__(self, *args: Any, registry: TaskRegistry, user_id: int, started: dict[str, bool],
                 **kwargs: Any):
        super().__init__(*args, **kwargs)
        self._registry = registry
        self._user_id = user_id
        self._started = started

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            aclose = getattr(self.body_iterator, "aclose", None)
            if aclose is not None:
                await aclose()
            if not self._started["value"]:
                self._registry.close_stream(self._user_id)


def _snapshot_payload(task: Task, last_event_seq: int) -> dict[str, Any]:
    """SSE 第一条事件的数据。lastEventSeq 是回放边界的精确值。"""
    return {
        "taskId": task.id,
        "conversationId": task.conversation_id,
        "status": task.status,
        "partialAnswer": task.answer,
        "lastEventSeq": last_event_seq,
        "usage": dict(task.usage),
        "toolCalls": [dict(call) for call in task.tool_calls],
        "error": {"code": task.error_code} if task.error_code else None,
    }


async def _event_stream(registry: TaskRegistry, user_id: int, task: Task, after: int,
                        heartbeat_s: float, started: dict[str, bool], metrics: AgentMetrics) -> AsyncIterator[str]:
    """先发 snapshot，再回放 seq > after 的已存事件，最后接实时；终态事件发出后关闭。

    snapshot 边界、subscribe、replay 三步在同一个事件循环 tick 内完成（中间没有 await），所以
    boundary 之后的事件一定进订阅队列、boundary 之前的一定在回放里；再用 last_sent 去重，
    重放与实时之间不丢不重。

    ``started`` 在生成器真正开始迭代时置真：客户端在响应开始前就断开时生成器不会执行，
    ``_EventStreamingResponse`` 靠它判断要不要兜底 close_stream。
    """
    started["value"] = True
    queue: asyncio.Queue | None = None
    try:
        boundary = task.last_event_seq
        queue = registry.subscribe(task)
        history = registry.replay(task, after)
        yield format_sse("snapshot", _snapshot_payload(task, boundary))
        last_sent = after
        for event in history:
            if event["seq"] <= last_sent:
                continue
            last_sent = event["seq"]
            yield sse_with_id(event)
        if task.status in TERMINAL_STATUSES and last_sent >= task.last_event_seq:
            # 已终态且回放已经包含全部事件：snapshot + 回放后立即关闭
            return
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=heartbeat_s)
            except TimeoutError:
                yield PING
                continue
            metrics.record_sse_queue_backlog(queue.qsize())
            if item is None:
                # 终态哨兵；终态事件在这之前已经入队，顺序由 tasks.py 保证
                break
            if item["seq"] <= last_sent:
                continue
            last_sent = item["seq"]
            yield sse_with_id(item)
            if item["type"] in TERMINAL_EVENTS:
                break
    finally:
        if queue is not None:
            registry.unsubscribe(task, queue)
        registry.close_stream(user_id)


@router.post("/tasks", status_code=status.HTTP_202_ACCEPTED, response_model=None)
async def create_task(body: TaskRequest, request: Request, user: User,
                      idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None
                      ) -> JSONResponse:
    registry = _registry(request)
    key = (idempotency_key or "").strip() or None
    if key is not None and len(key) > IDEMPOTENCY_KEY_MAX:
        raise _code_error(status.HTTP_400_BAD_REQUEST, "invalid_idempotency_key")
    rejected = _admission(request, user)
    if rejected is not None:
        return rejected
    try:
        task, _ = await registry.create(user, body.message, body.conversationId, idempotency_key=key)
    except TaskRejected as exc:
        if exc.code in ("conversation_busy", "idempotency_conflict"):
            return JSONResponse({"code": exc.code}, status_code=status.HTTP_409_CONFLICT)
        if exc.code == "task_limit_exceeded":
            return JSONResponse({"code": exc.code}, status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                                headers={"Retry-After": "60"})
        if exc.code == "tasks_disabled":  # 防御：正常路径已经在 _registry 里返回 404
            return JSONResponse({"code": exc.code}, status_code=status.HTTP_404_NOT_FOUND)
        raise  # 未约定的拒绝码是程序错误，交给 500，不要静默吞掉
    return JSONResponse({"taskId": task.id, "conversationId": task.conversation_id, "status": task.status},
                        status_code=status.HTTP_202_ACCEPTED)


@router.get("/tasks")
async def list_tasks(request: Request, user: User,
                     task_status: Annotated[str | None, Query(alias="status")] = None,
                     limit: Annotated[int, Query(ge=1, le=50)] = 20,
                     cursor: Annotated[str | None, Query()] = None) -> dict[str, Any]:
    registry = _registry(request)
    if cursor is not None and not _valid_cursor(cursor):
        raise _code_error(status.HTTP_400_BAD_REQUEST, "invalid_cursor")
    if task_status is None or task_status == "active":
        items, next_cursor = _active_page(registry, user.user_id, limit, cursor)
    elif task_status == "all":
        items, next_cursor = registry.list(user.user_id, status=None, limit=limit, cursor=cursor)
    elif task_status in TASK_STATUSES:
        items, next_cursor = registry.list(user.user_id, status=task_status, limit=limit, cursor=cursor)
    else:
        raise _code_error(status.HTTP_400_BAD_REQUEST, "invalid_status")
    return {"items": [task.summary() for task in items], "nextCursor": next_cursor}


@router.get("/tasks/{task_id}")
async def get_task(task_id: str, request: Request, user: User) -> dict[str, Any]:
    return _task(_registry(request), user.user_id, task_id).snapshot()


@router.get("/tasks/{task_id}/events", response_model=None)
async def task_events(task_id: str, request: Request, user: User,
                      after: Annotated[str | None, Query()] = None,
                      last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None
                      ) -> StreamingResponse | JSONResponse:
    registry = _registry(request)
    task = _task(registry, user.user_id, task_id)
    # 每用户并发的事件流上限；超了在建立流之前返回 429
    try:
        registry.open_stream(user.user_id)
    except TaskRejected as exc:
        return JSONResponse({"code": exc.code}, status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            headers={"Retry-After": "60"})
    heartbeat_s: float = request.app.state.settings.heartbeat_s
    started = {"value": False}
    metrics: AgentMetrics = request.app.state.metrics
    start_after = _parse_after(after, last_event_id)
    if start_after > 0:
        metrics.record_sse_resume("tasks")
    stream = instrument_sse(_event_stream(registry, user.user_id, task, start_after, heartbeat_s, started, metrics),
                            metrics, "tasks")
    return _EventStreamingResponse(stream, media_type="text/event-stream",
                                   headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
                                   registry=registry, user_id=user.user_id, started=started)


@router.delete("/tasks/{task_id}", response_model=None)
async def cancel_task(task_id: str, request: Request, user: User) -> JSONResponse:
    registry = _registry(request)
    try:
        task = await registry.cancel(user.user_id, task_id)
    except TaskNotFound:
        raise _code_error(status.HTTP_404_NOT_FOUND, "task_not_found") from None
    except TaskNotCancellable:
        raise _code_error(status.HTTP_409_CONFLICT, "task_not_cancellable") from None
    if task.status in ACTIVE_STATUSES:
        # 请求已受理，worker 会在下一次模型/工具边界或硬取消时收尾
        return JSONResponse({"taskId": task.id, "status": "cancelling"},
                            status_code=status.HTTP_202_ACCEPTED)
    return JSONResponse({"taskId": task.id, "status": task.status}, status_code=status.HTTP_200_OK)
