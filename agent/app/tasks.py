"""M2 进程内后台任务注册表（docs/agent/long-horizon-plan.md §5/§6 M2、ADR 0013）。

任务与 HTTP 生命周期解耦：每个任务一个 asyncio worker，事件按 seq 存在进程内存里；客户端断开后任务继续
执行，进程存活期内可以用 `after` 游标重连回放。**不落库、不引入 checkpointer、不改表结构**；进程重启后
所有任务都没有了（MVP 明确不跨重启恢复），优雅关闭时把 running/queued 标成 interrupted。

身份：任务运行期间在内存里持有本次请求的 CurrentUser（JWT 在 CurrentUser 里 repr=False），**不落盘、
不写日志、不进 snapshot/summary**。任务 deadline 不得超过 JWT 剩余有效期：到点后不再发起新的模型/工具
调用，任务以 failed + error_code=auth_expired 结束。任务进入终态后立即丢弃 JWT 引用。

和 HTTP 层（app/task_api.py，task-3）的约定：

- 事件：`task.events` 里每条是 `{"seq": int, "type": str, ...payload}`，seq 从 1 严格递增；事件超过
  `event_max` 时丢弃最老的，但 `last_event_seq` 不回退。`replay(task, after)` 返回 seq > after 的事件，
  after 小于最老可用 seq 时从最老可用的开始。
- 重连：先 `snapshot()` 取边界，再 `replay(task, after)` 补历史，然后 `subscribe(task)` 接实时。
  `replay` 与 `subscribe` 都是同步方法；**在同一事件循环 tick 内（中间不 await）先 replay 再 subscribe
  就不会漏事件**。如果调用方在两步之间 await 了，订阅者要按 seq 去重（丢弃 seq <= 已发出的最大 seq）。
- `subscribe` 返回的队列只放事件和终态哨兵 `None`；已终态时立刻放入 `None`。队列无上限（慢订阅者由
  HTTP 层自己限制连接数，见 `open_stream`）。
- worker 停止的两种方式：协作式取消（`is_cancelled`，只在模型/工具边界生效）与硬取消（`_worker.cancel()`，
  关闭进行中的上游流）。写终态只发生一次：`_finish` 幂等。

观测（M3-1）：每个任务一个 Langfuse trace（Tracer.task），在任务开始执行时创建、终态时结束，记录排队/
执行时长、取消延迟、token 费用、工具调用数和失败原因。只记内存态，不写日志；trace 里不放 JWT/token。
tracer/prices 为 None 时不记录、不算费用。

本模块不依赖 FastAPI。
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from .auth import CurrentUser
from .budget import Prices
from .graph.turn import CANCELLED
from .model import ModelUsage
from .runner import TurnRunner
from .tracing import Span, Tracer

log = logging.getLogger(__name__)

TaskStatus = Literal["queued", "running", "completed", "failed", "cancelled", "interrupted"]
ACTIVE_STATUSES = frozenset({"queued", "running"})
TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled", "interrupted"})

# 事件里的错误码。cancelled 与 app/graph/turn.py 一致；interrupted 只由本模块在优雅退出时写。
INTERRUPTED = "interrupted"
INTERNAL = "internal"

# 幂等键缓存：按 (userId, key) 隔离，24h 过期，最多这么多条
IDEMPOTENCY_TTL_S = 24 * 3600
MAX_IDEMPOTENCY_ENTRIES = 4096
# 进程内最多保留多少个任务；超了先淘汰最老的终态任务
MAX_TASKS = 1000
# 优雅退出时最多等 worker 收尾多久（秒）
SHUTDOWN_GRACE_S = 2.0
# 写进任务 trace 的最终/部分回答最多保留多少字符（Langfuse 不适合存整篇长报告）
OUTPUT_MAX_CHARS = 2000


class TaskNotFound(Exception):
    """任务不存在，或不属于当前用户（HTTP 层统一映射 404，不暴露「存在但不属于你」）。"""


class TaskNotCancellable(Exception):
    """任务已进入 completed/failed 终态，不能再取消。"""


class TaskRejected(Exception):
    """创建任务被拒绝或订阅连接超限；code 由 HTTP 层映射成状态码（见 app/task_api.py）。"""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _new_usage() -> dict[str, int]:
    return {"inputTokens": 0, "outputTokens": 0, "cachedTokens": 0}


@dataclass
class Task:
    """一个后台任务的内存状态。``snapshot()`` / ``summary()`` 是可以直接给 HTTP 层的 JSON。"""

    id: str
    user_id: int
    conversation_id: str
    message: str
    status: TaskStatus = "queued"
    # 已产生的部分回答（delta 拼接）；done 之后是最终回答
    answer: str = ""
    stop: str | None = None
    error_code: str | None = None
    usage: dict[str, int] = field(default_factory=_new_usage)
    # done 事件的 toolCalls；任务没正常结束前由 tool_call 事件累积（ok/error 可能还是 None）
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    last_event_seq: int = 0
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    cancel_requested: bool = False
    # 第一次收到取消请求的 epoch 秒；用来算取消延迟（cancel_latency）。没取消过是 None
    cancel_requested_at: float | None = None
    idempotency_key: str | None = None
    # ---- 私有字段：不参与比较/显示，绝不出现在 snapshot/summary/日志里 ----
    # 运行期间才持有用户身份（含 JWT）；终态/取消后立即清空，不持久化
    _user: CurrentUser | None = field(default=None, repr=False, compare=False)
    _worker: asyncio.Task[None] | None = field(default=None, repr=False, compare=False)
    # 协作式取消标志：worker 在模型/工具调用边界检查它
    _cancel_event: asyncio.Event = field(default_factory=asyncio.Event, repr=False, compare=False)
    # 订阅者队列；终态时放入 None 哨兵
    _subscribers: list[asyncio.Queue] = field(default_factory=list, repr=False, compare=False)
    # 进入终态时的可注入时钟读数（保留期清理用；finished_at 是 epoch 秒，不能和单调时钟混用）
    _finished_tick: float | None = field(default=None, repr=False, compare=False)
    # 任务 trace（M3-1）：running 开始时创建，终态 _finish 时结束；tracer 未配置时一直是 None
    _span: Span | None = field(default=None, repr=False, compare=False)

    def snapshot(self) -> dict[str, Any]:
        """GET /v1/tasks/{id} 的响应体（不含任何身份信息）。"""
        return {
            "taskId": self.id,
            "conversationId": self.conversation_id,
            "status": self.status,
            "answer": self.answer,
            "stop": self.stop,
            "errorCode": self.error_code,
            "usage": dict(self.usage),
            "toolCalls": [dict(call) for call in self.tool_calls],
            "lastEventSeq": self.last_event_seq,
            "createdAt": self.created_at,
            "startedAt": self.started_at,
            "finishedAt": self.finished_at,
            "cancelRequested": self.cancel_requested,
        }

    def summary(self) -> dict[str, Any]:
        """GET /v1/tasks 列表项（不含答案正文，避免列表响应过大）。"""
        return {
            "taskId": self.id,
            "conversationId": self.conversation_id,
            "status": self.status,
            "createdAt": self.created_at,
            "startedAt": self.started_at,
            "finishedAt": self.finished_at,
            "lastEventSeq": self.last_event_seq,
        }


@dataclass
class _IdempotencyEntry:
    """(userId, Idempotency-Key) → 已创建的任务 + 原始请求体指纹（用于检测同 key 不同请求）。"""

    task: Task
    message: str
    conversation_id: str | None
    expires_at: float


class TaskRegistry:
    """进程内任务注册表。一个进程一份，跟着 app 生命周期创建/关闭。

    ``clock`` 是单调时钟（保留期、幂等 TTL），``wall_clock`` 是 epoch 秒（createdAt 等对外时间戳），
    两个都只在测试里注入。
    """

    def __init__(self, runner: TurnRunner, *, enabled: bool = False, concurrency: int = 4,
                 max_per_user: int = 2, retention_s: float = 3600.0, event_max: int = 5000,
                 sse_max_per_user: int = 5, tracer: Tracer | None = None, prices: Prices | None = None,
                 clock: Callable[[], float] = time.monotonic, wall_clock: Callable[[], float] = time.time):
        self._runner = runner
        # M3-1：任务级 trace 和费用估算。默认 None = 不记录、不算费用（测试/未启用时）
        self._tracer = tracer
        self._prices = prices
        self._enabled = enabled
        self._concurrency = concurrency
        self._max_per_user = max_per_user
        self._retention_s = retention_s
        self._event_max = event_max
        self._sse_max_per_user = sse_max_per_user
        self._clock = clock
        self._wall_clock = wall_clock
        self._tasks: dict[str, Task] = {}
        self._idempotency: dict[tuple[int, str], _IdempotencyEntry] = {}
        self._streams: dict[int, int] = {}
        # 限制同时执行的 worker 数；排队期间任务状态保持 queued
        self._semaphore = asyncio.Semaphore(concurrency)

    @property
    def enabled(self) -> bool:
        return self._enabled

    # ---- 创建与查询 ----

    async def create(self, user: CurrentUser, text: str, conversation_id: str | None, *,
                     idempotency_key: str | None = None) -> tuple[Task, bool]:
        """创建并启动一个任务，返回 (task, created)。幂等重放时 created=False。"""
        if not self._enabled:
            raise TaskRejected("tasks_disabled")
        self._purge_expired()
        # 幂等重放要在配额/会话校验之前：请求重试不应因为第一次已经占了配额而被拒
        if idempotency_key is not None:
            entry = self._idempotency.get((user.user_id, idempotency_key))
            if entry is not None:
                if entry.message != text or entry.conversation_id != conversation_id:
                    raise TaskRejected("idempotency_conflict")
                return entry.task, False
        cid = conversation_id or uuid.uuid4().hex
        # 同一会话同时只允许一个活动任务：两个任务会争同一个会话的消息序号
        if any(task.user_id == user.user_id and task.conversation_id == cid and task.status in ACTIVE_STATUSES
               for task in self._tasks.values()):
            raise TaskRejected("conversation_busy")
        active = sum(1 for task in self._tasks.values()
                     if task.user_id == user.user_id and task.status in ACTIVE_STATUSES)
        if active >= self._max_per_user:
            raise TaskRejected("task_limit_exceeded")
        task = Task(id=uuid.uuid4().hex, user_id=user.user_id, conversation_id=cid, message=text,
                    created_at=self._wall_clock(), idempotency_key=idempotency_key, _user=user)
        self._tasks[task.id] = task
        self._trim_tasks()
        if idempotency_key is not None:
            self._remember_idempotency(task, text, conversation_id)
        task._worker = asyncio.create_task(self._run(task))
        task._worker.add_done_callback(lambda worker, t=task: self._on_worker_done(t, worker))
        return task, True

    def get(self, user_id: int, task_id: str) -> Task | None:
        """按所有权取任务；不存在或别人的都返回 None（HTTP 层映射 404）。"""
        self._purge_expired()
        task = self._tasks.get(task_id)
        return task if task is not None and task.user_id == user_id else None

    def list(self, user_id: int, *, status: str | None = None, limit: int = 20,
             cursor: str | None = None) -> tuple[list[Task], str | None]:
        """按创建时间倒序列出任务，返回 (本页任务, 下一页游标)。游标非法时从头开始。"""
        self._purge_expired()
        limit = max(1, min(int(limit), 100))
        items = [task for task in self._tasks.values()
                 if task.user_id == user_id and (status is None or task.status == status)]
        items.sort(key=lambda task: (task.created_at, task.id), reverse=True)
        boundary = self._parse_cursor(cursor)
        if boundary is not None:
            items = [task for task in items if (task.created_at, task.id) < boundary]
        page = items[:limit]
        next_cursor = (f"{page[-1].created_at}:{page[-1].id}" if len(items) > limit and page else None)
        return page, next_cursor

    @staticmethod
    def _parse_cursor(cursor: str | None) -> tuple[float, str] | None:
        if not cursor:
            return None
        created_at, _, task_id = cursor.partition(":")
        if not task_id:
            return None
        try:
            return float(created_at), task_id
        except ValueError:
            return None

    # ---- 取消与订阅 ----

    async def cancel(self, user_id: int, task_id: str) -> Task:
        """请求取消任务。已 cancelled/interrupted 时幂等返回；completed/failed 抛 TaskNotCancellable。"""
        task = self.get(user_id, task_id)
        if task is None:
            raise TaskNotFound(task_id)
        if task.status in ("cancelled", "interrupted"):
            return task
        if task.status in TERMINAL_STATUSES:
            raise TaskNotCancellable(task.status)
        task.cancel_requested = True
        if task.cancel_requested_at is None:
            task.cancel_requested_at = self._wall_clock()
        task._cancel_event.set()
        worker = task._worker
        if worker is not None and not worker.done():
            # 硬取消负责关闭进行中的上游流；协作式取消（_cancel_event）保证边界上不再发起新调用。
            # 终态由 worker 的 CancelledError 处理或 worker 结束回调补写。
            worker.cancel()
        else:
            self._finish_cancelled(task)
        return task

    def open_stream(self, user_id: int) -> None:
        """登记一个任务事件 SSE 连接；超过每用户上限抛 TaskRejected("too_many_streams")。"""
        count = self._streams.get(user_id, 0)
        if count >= self._sse_max_per_user:
            raise TaskRejected("too_many_streams")
        self._streams[user_id] = count + 1

    def close_stream(self, user_id: int) -> None:
        count = self._streams.get(user_id, 0)
        if count <= 1:
            self._streams.pop(user_id, None)
        else:
            self._streams[user_id] = count - 1

    def replay(self, task: Task, after: int) -> list[dict[str, Any]]:
        """seq > after 的已存事件（升序）。after 小于最老可用 seq 时从最老可用的开始。"""
        for index, event in enumerate(task.events):
            if event["seq"] > after:
                return task.events[index:]
        return []

    def subscribe(self, task: Task) -> asyncio.Queue:
        """订阅实时事件。已终态时队列里立刻有一个 None 哨兵。"""
        queue: asyncio.Queue = asyncio.Queue()
        task._subscribers.append(queue)
        if task.status in TERMINAL_STATUSES:
            queue.put_nowait(None)
        return queue

    def unsubscribe(self, task: Task, queue: asyncio.Queue) -> None:
        try:
            task._subscribers.remove(queue)
        except ValueError:
            pass

    # ---- 优雅退出 ----

    async def shutdown(self) -> None:
        """优雅退出：queued/running → interrupted，写终态事件、通知订阅者，再短暂等 worker 收尾。"""
        workers: list[asyncio.Task[None]] = []
        for task in self._tasks.values():
            if task.status not in ACTIVE_STATUSES:
                continue
            task.cancel_requested = True
            task._cancel_event.set()
            self._append_event(task, {"type": "error", "code": INTERRUPTED})
            self._finish(task, "interrupted")
            worker = task._worker
            if worker is not None and not worker.done():
                worker.cancel()
                workers.append(worker)
        if workers:
            await asyncio.wait(workers, timeout=SHUTDOWN_GRACE_S)
        for task in self._tasks.values():
            task._user = None

    # ---- worker ----

    async def _run(self, task: Task) -> None:
        try:
            async with self._semaphore:
                if task.status not in ACTIVE_STATUSES:
                    return
                if task._cancel_event.is_set():
                    self._finish_cancelled(task)
                    return
                task.status = "running"
                task.started_at = self._wall_clock()
                # M3-1：每任务一个 trace，记录排队/执行时长、token 费用、工具数和失败原因
                self._task_span(task)
                self._append_event(task, self._progress_event(task))
                await self._drive(task)
        except asyncio.CancelledError:
            # 硬取消（cancel()/shutdown）：补一条终态事件再收尾。这是有意吞掉取消异常：worker 的
            # 结束状态由任务终态表达，shutdown 的等待不应因此抛 CancelledError。
            self._finish_cancelled(task)
        except Exception as exc:  # noqa: BLE001 — 防御路径：任何 worker 异常都要落成 failed 终态
            # 只记异常类型：异常消息可能带用户输入/请求上下文，和 _on_worker_done 的策略保持一致
            log.error("任务执行失败 task=%s error=%s", task.id, type(exc).__name__)
            self._finish_failed(task, INTERNAL)
        else:
            if task.status not in TERMINAL_STATUSES:
                # 防御：runner 正常结束却没给终结事件，不能把任务永远挂在 running
                self._finish_failed(task, INTERNAL)

    async def _drive(self, task: Task) -> None:
        user = task._user
        if user is None:  # 防御：正常路径上 running 的任务一定持有身份
            raise RuntimeError("任务缺少用户身份")
        auth_deadline = None
        if user.expires_at is not None:
            # 状态图里的 _check_auth 用 time.monotonic() 比较，所以这里也换算成真实单调时钟
            # （不用可注入的 self._clock：那个只服务于保留期，混用会让注入时钟的测试误判身份过期）
            auth_deadline = time.monotonic() + (user.expires_at - time.time())
        stream = self._runner.run(user, task.message, task.conversation_id,
                                  is_cancelled=task._cancel_event.is_set, auth_deadline=auth_deadline)
        terminal: tuple[TaskStatus, str | None] | None = None
        try:
            async for event in stream:
                kind = event.get("type")
                self._append_event(task, event)
                if kind == "done":
                    terminal = ("completed", None)
                elif kind == "error":
                    code = event.get("code")
                    if code == CANCELLED:
                        terminal = ("cancelled", None)
                    elif code == INTERRUPTED:
                        terminal = ("interrupted", None)
                    else:
                        terminal = ("failed", code)
                elif kind == "tool_result":
                    # 每次工具调用结束后更新一次进度（M3 再补真实 token 指标）
                    self._append_event(task, self._progress_event(task))
        finally:
            # 硬取消时也要让 runner 的 finally（span.end、budget.charge）立刻执行完
            await stream.aclose()
        if terminal is None:
            raise RuntimeError("runner 没有产出终结事件")
        self._finish(task, *terminal)

    def _on_worker_done(self, task: Task, worker: asyncio.Task[None]) -> None:
        """worker 结束回调：处理「取消发生在 worker 启动前」等没来得及写终态的路径。"""
        if task._worker is worker:
            task._worker = None
        if task.status in TERMINAL_STATUSES:
            return
        if worker.cancelled() or task.cancel_requested:
            self._finish_cancelled(task)
            return
        # 只记异常类型，不把异常消息写进日志（避免意外带出请求上下文）
        exception = worker.exception() if not worker.cancelled() else None
        log.error("任务 worker 异常退出 task=%s error=%s", task.id,
                  type(exception).__name__ if exception is not None else "None")
        self._finish_failed(task, INTERNAL)

    # ---- 事件与状态 ----

    def _append_event(self, task: Task, event: dict[str, Any]) -> dict[str, Any]:
        """分配 seq、存事件、累积状态并推给订阅者。"""
        task.last_event_seq += 1
        stored = {"seq": task.last_event_seq, **event}
        task.events.append(stored)
        overflow = len(task.events) - self._event_max
        if overflow > 0:
            # 只丢最老的已存事件，seq 连续性和 last_event_seq 都不变
            del task.events[:overflow]
        self._apply_event(task, stored)
        for queue in task._subscribers:
            queue.put_nowait(stored)
        return stored

    @staticmethod
    def _apply_event(task: Task, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "delta":
            task.answer += event.get("text", "")
        elif kind == "tool_call":
            task.tool_calls.append({"name": event.get("name"), "args": event.get("args"),
                                    "ok": None, "error": None})
        elif kind == "tool_result":
            # 工具按顺序执行：tool_result 补到最近一个还没有结果的 tool_call 上
            for call in reversed(task.tool_calls):
                if call.get("ok") is None:
                    call["ok"] = event.get("ok")
                    call["error"] = event.get("error")
                    break
        elif kind == "done":
            task.answer = event.get("answer", task.answer)
            task.stop = event.get("stop")
            usage = event.get("usage")
            task.usage = dict(usage) if usage else _new_usage()
            final_calls = event.get("toolCalls")
            if final_calls is not None:
                # done 的 toolCalls 是权威结果（带 ok/error），覆盖之前的累积
                task.tool_calls = [dict(call) for call in final_calls]
        elif kind == "error":
            task.error_code = event.get("code")

    def _progress_event(self, task: Task) -> dict[str, Any]:
        step = len(task.tool_calls)
        elapsed_ms = int((self._wall_clock() - task.started_at) * 1000) if task.started_at is not None else 0
        return {"type": "progress", "status": "running", "step": step, "toolCalls": step,
                "usedTokens": 0, "limitTokens": self._runner.limits.max_total_tokens,
                "elapsedMs": elapsed_ms}

    def _finish(self, task: Task, status: TaskStatus, error_code: str | None = None) -> None:
        """写终态（幂等）。清空身份引用并通知所有订阅者。"""
        if task.status in TERMINAL_STATUSES:
            return
        task.status = status
        task.error_code = error_code
        task.finished_at = self._wall_clock()
        task._finished_tick = self._clock()
        task._user = None
        # M3-1：终态时结束任务 trace（幂等；排队中就被取消/中断的任务在 started_at 为空时补建）
        self._end_task_span(task)
        for queue in task._subscribers:
            queue.put_nowait(None)

    def _finish_cancelled(self, task: Task) -> None:
        """取消收尾：补一条 error(cancelled) 终态事件，再写 cancelled。"""
        if task.status in TERMINAL_STATUSES:
            return
        self._append_event(task, {"type": "error", "code": CANCELLED})
        self._finish(task, "cancelled")

    def _finish_failed(self, task: Task, code: str) -> None:
        """异常路径收尾：先补一条 error(code) 终态事件，再写 failed。

        保证 SSE 契约恒成立：进入终态 ⇒ 最后一条事件是 done/error。直接在异常路径调 `_finish` 会让
        客户端只拿到 None 哨兵、以为断线，然后反复用 Last-Event-ID 重连。
        """
        if task.status in TERMINAL_STATUSES:
            return
        self._append_event(task, {"type": "error", "code": code})
        self._finish(task, "failed", code)

    # ---- 任务级追踪（M3-1） ----

    def _task_span(self, task: Task) -> Span | None:
        """取任务 trace；没有就创建。追踪失败只降级，不能影响任务执行。"""
        if task._span is None and self._tracer is not None:
            try:
                task._span = self._tracer.task(user_id=task.user_id, conversation_id=task.conversation_id,
                                               task_id=task.id, input=task.message)
            except Exception:  # noqa: BLE001 — 追踪是辅助功能
                log.warning("任务追踪创建失败 task=%s", task.id, exc_info=True)
                task._span = None
        return task._span

    def _end_task_span(self, task: Task) -> None:
        """写终态时结束任务 trace。幂等：取走后置空，重复调用不会重复 end。

        正常路径的 span 在 running 开始时创建；排队阶段就被取消/中断的任务没有 started_at，
        这里补建一个再立即结束，这样每个任务都有 trace，queueMs 用 created→finished。
        """
        span = task._span
        if span is None:
            if task.started_at is not None or self._tracer is None:
                return
            span = self._task_span(task)
        if span is None:
            return
        task._span = None
        try:
            span.end(**self._task_span_fields(task))
        except Exception:  # noqa: BLE001 — 追踪是辅助功能，不能把任务收尾搞挂
            log.warning("任务追踪结束失败 task=%s", task.id, exc_info=True)

    def _task_span_fields(self, task: Task) -> dict[str, Any]:
        fields: dict[str, Any] = {
            "metadata": self._task_metrics(task),
            "output": task.answer[:OUTPUT_MAX_CHARS],
        }
        if task.status == "failed":
            fields["level"] = "ERROR"
            fields["status_message"] = task.error_code or INTERNAL
        elif task.status in ("cancelled", "interrupted"):
            fields["level"] = "WARNING"
            fields["status_message"] = task.status
        return fields

    def _task_metrics(self, task: Task) -> dict[str, Any]:
        """写进 trace metadata 的任务指标（只含内存态，不含身份/JWT）。"""
        finished = task.finished_at if task.finished_at is not None else self._wall_clock()
        started = task.started_at
        # 排队时长：正常路径是 created→started；排队阶段就终态时用 created→finished
        queue_ms = max(0, int(((started if started is not None else finished) - task.created_at) * 1000))
        run_ms = max(0, int((finished - started) * 1000)) if started is not None else 0
        cancel_ms = (max(0, int((finished - task.cancel_requested_at) * 1000))
                     if task.cancel_requested_at is not None else None)
        usage = ModelUsage(task.usage.get("inputTokens", 0), task.usage.get("outputTokens", 0),
                           task.usage.get("cachedTokens", 0))
        cost = str(self._prices.cost(usage)) if self._prices is not None else None
        return {
            "taskId": task.id,
            "status": task.status,
            "stop": task.stop,
            "errorCode": task.error_code,
            "toolCalls": len(task.tool_calls),
            "queueMs": queue_ms,
            "runMs": run_ms,
            "cancelLatencyMs": cancel_ms,
            "inputTokens": usage.input_tokens,
            "outputTokens": usage.output_tokens,
            "cachedTokens": usage.cached_tokens,
            "costCny": cost,
        }

    # ---- 保留期与容量 ----

    def _purge_expired(self) -> None:
        now = self._clock()
        for key, entry in list(self._idempotency.items()):
            if now >= entry.expires_at or entry.task.id not in self._tasks:
                del self._idempotency[key]
        for task_id, task in list(self._tasks.items()):
            if (task.status in TERMINAL_STATUSES and task._finished_tick is not None
                    and now - task._finished_tick > self._retention_s):
                self._drop_task(task_id)

    def _trim_tasks(self) -> None:
        """超过 MAX_TASKS 时先淘汰最老的终态任务。"""
        while len(self._tasks) > MAX_TASKS:
            for task_id, task in self._tasks.items():
                if task.status in TERMINAL_STATUSES:
                    self._drop_task(task_id)
                    break
            else:
                # 全是活动任务（正常情况下到不了 1000）：不淘汰，交给并发/每用户上限收敛
                return

    def _drop_task(self, task_id: str) -> None:
        if self._tasks.pop(task_id, None) is None:
            return
        for key, entry in list(self._idempotency.items()):
            if entry.task.id == task_id:
                del self._idempotency[key]

    def _remember_idempotency(self, task: Task, message: str, conversation_id: str | None) -> None:
        key = (task.user_id, task.idempotency_key)
        while len(self._idempotency) >= MAX_IDEMPOTENCY_ENTRIES:
            del self._idempotency[next(iter(self._idempotency))]
        self._idempotency[key] = _IdempotencyEntry(task=task, message=message, conversation_id=conversation_id,
                                                   expires_at=self._clock() + IDEMPOTENCY_TTL_S)
