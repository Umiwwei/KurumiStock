"""共享任务注册表（ADR 0024）。

任务与 HTTP 生命周期解耦；正式服务通过 TurnJournal 持久记录事件，内存仅是投影和订阅缓存。
重启后可以回放，未完成任务明确中断，不自动恢复执行。显式构造的测试应用仍可使用进程内后端。

身份：任务运行期间在内存里持有本次请求的 CurrentUser（JWT 在 CurrentUser 里 repr=False），**不落盘、
不写日志、不进 snapshot/summary**。任务 deadline 不得超过 JWT 剩余有效期：到点后不再发起新的模型/工具
调用，任务以 failed + error_code=auth_expired 结束。任务进入终态后立即丢弃 JWT 引用。

任务级授权（ADR 0029，只用于 /v1/tasks 创建的后台任务；/v1/chat 是交互式短轮次，仍用请求带来的委托）：
创建任务时用委托向 Java 换 grant，之后任务只持有任务令牌（内存）和 grant_id（任务行，只存引用）。
令牌临近过期时由续签协程自动续签；Java 对续签返回 401（授权撤销/过期）时任务以 failed + auth_expired
结束且不重试，5xx 之类的临时故障按退避重试。任务进入终态、被取消、会话删除时撤销 grant，创建事务失败时
撤销刚换来的孤儿 grant。授权的 not_after 就是登录 JWT 的到期时间，所以任务 deadline 不会超过它。

和 HTTP 层（app/task_api.py，task-3）的约定：

- 事件：`task.events` 里每条是 `{"seq": int, "type": str, ...payload}`，seq 从 1 严格递增；事件超过
  `event_max` 时丢弃最老的，但 `last_event_seq` 不回退。`replay(task, after)` 返回 seq > after 的事件，
  after 小于最老可用 seq 时从最老可用的开始。
- 重连：先同步取 snapshot 边界并 subscribe，再 await areplay 读取持久历史；按 seq 去重。
- `subscribe` 返回的队列只放事件和终态哨兵 `None`；已终态时立刻放入 `None`。队列无上限（慢订阅者由
  HTTP 层自己限制连接数，见 `open_stream`）。
- worker 停止的两种方式：协作式取消（`is_cancelled`，只在模型/工具边界生效）与硬取消（`_worker.cancel()`，
  关闭进行中的上游流）。写终态只发生一次：`_finish` 幂等。

本模块不依赖 FastAPI。
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from .auth import CurrentUser, TaskCredentials
from .budget import RECONCILE_SKEW_S
from .checkpointing import CheckpointUntrusted
from .context_policy import tool_source
from .graph.turn import AUTH_EXPIRED, CANCELLED
from .journal import EpochLost, TurnJournal, recording
from .model import ModelUsage
from .runner import CheckpointPlan, TurnRunner
from .task_grants import GrantInactive, GrantRejected, GrantUnavailable, TaskGrantClient, credentials_of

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

# 任务 ID 的 uuid5 命名空间：带 Idempotency-Key 的任务，task_id 由 (user_id, key) 确定性派生，
# 创建失败后用同一个键重试会命中同一个 task_id（ADR 0029 第 2 条）
TASK_ID_NAMESPACE = uuid.UUID("6f1c7d4e-2a5b-4c63-9b88-5d6d1f0f7a21")
# 授权已经到期（not_after 不晚于现在）就不创建任务；没到期时任务 deadline 由 auth_deadline 卡在 not_after
MIN_GRANT_REMAINING_S = 0.0
# 令牌离过期不足这么多秒时续签（令牌有效期 ≤30 分钟）
RENEW_MARGIN_S = 300.0
# 续签遇到临时故障（5xx、超时）时的退避：起始、上限（秒）
RENEW_BACKOFF_START_S = 1.0
RENEW_BACKOFF_MAX_S = 30.0
# 任务正常结束后撤销授权前最多等多久，让后台的记忆抽取（用任务令牌写记忆）做完
MEMORY_DRAIN_S = 20.0
# 续签协程两次续签之间至少隔这么久，避免两边时钟偏差、令牌有效期比续签余量还短时空转
RENEW_MIN_INTERVAL_S = 5.0
# 重启恢复（ADR 0029 第 5 条）
# 同一个任务最多自动恢复这么多次，防止崩溃循环
MAX_RECOVERIES = 2
# 业务快照保留期：任务年龄超过它就不再恢复（checkpoint 里的业务数据也在这时到期）
RECOVERY_MAX_AGE_S = 24 * 3600.0
# 恢复时续签遇到 Java 5xx/超时：按退避重试，最多这么久，仍失败标 interrupted(auth_unavailable)
RECOVERY_AUTH_RETRY_S = 300.0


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
    idempotency_key: str | None = None
    # interrupted 的原因码（write_in_doubt、recover_limit、expired ……）；其他状态为 None
    reason: str | None = None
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
    # 任务级授权：只有引用（grant_id）和 not_after 的副本会落库；凭据（令牌）只在内存里，终态后丢弃
    _grant_id: str | None = field(default=None, repr=False, compare=False)
    _grant_not_after: float | None = field(default=None, repr=False, compare=False)
    _credentials: TaskCredentials | None = field(default=None, repr=False, compare=False)
    # 恢复协议用：模型与提示词指纹、绝对截止时间（epoch 秒）、是否带 checkpoint（有授权、能跨重启恢复）
    _fingerprint: str | None = field(default=None, repr=False, compare=False)
    _deadline_at: float | None = field(default=None, repr=False, compare=False)
    _checkpointed: bool = field(default=False, repr=False, compare=False)
    # 停机时让出（不写终态、不撤销授权，留给下次启动恢复）
    _released: bool = field(default=False, repr=False, compare=False)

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
            "reason": self.reason,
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
class _RecoveryPlan:
    """判定通过之后的恢复方案：从哪个 checkpoint 接着跑（None = 从头）、未结算 attempt 的计入用量、用户原文。"""

    checkpoint_id: str | None
    carry_usage: ModelUsage
    text: str | None


@dataclass
class _IdempotencyEntry:
    """(userId, Idempotency-Key) → 已创建的任务 + 原始请求体指纹（用于检测同 key 不同请求）。"""

    task: Task
    message: str
    conversation_id: str | None
    expires_at: float


class TaskRegistry:
    """worker 与订阅注册表；正式服务的历史和投影来自持久事件。

    ``clock`` 是单调时钟（保留期、幂等 TTL），``wall_clock`` 是 epoch 秒（createdAt 等对外时间戳），
    两个都只在测试里注入。
    """

    def __init__(self, runner: TurnRunner, *, enabled: bool = False, concurrency: int = 4,
                 max_per_user: int = 2, retention_s: float = 3600.0, event_max: int = 5000,
                 sse_max_per_user: int = 5, clock: Callable[[], float] = time.monotonic,
                 wall_clock: Callable[[], float] = time.time, journal: TurnJournal | None = None,
                 grants: TaskGrantClient | None = None, renew_margin_s: float = RENEW_MARGIN_S,
                 renew_backoff_s: float = RENEW_BACKOFF_START_S,
                 renew_min_interval_s: float = RENEW_MIN_INTERVAL_S, recovery_enabled: bool = True,
                 recovery_auth_retry_s: float = RECOVERY_AUTH_RETRY_S):
        self._runner = runner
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
        self._finalizers: set[asyncio.Task] = set()
        self._shutting_down = False
        # 限制同时执行的 worker 数；排队期间任务状态保持 queued
        self._semaphore = asyncio.Semaphore(concurrency)
        self._journal = journal
        self._grants = grants
        # 正在进程内撤销授权的任务（可能还在等记忆抽取）：清扫任务不能抢在前面撤销
        self._revoking: set[str] = set()
        self._renew_margin_s = renew_margin_s
        self._renew_backoff_s = renew_backoff_s
        self._renew_min_interval_s = renew_min_interval_s
        self._recovery_enabled = recovery_enabled
        self._recovery_auth_retry_s = recovery_auth_retry_s
        # 启动判定为「可以恢复」的任务，等 start_recovery() 在事件循环里逐个拉起
        self._to_recover: list[tuple[Task, dict, dict]] = []
        self._carry: dict[str, ModelUsage] = {}
        if journal is not None:
            self._startup(journal)

    # ---- 启动：对账、短路、判定 ----

    @property
    def _checkpointer(self):
        return getattr(self._runner, "checkpointer", None)

    def _startup(self, journal: TurnJournal) -> None:
        """获得租约后扫描未终态任务（ADR 0029 第 5 条）。同步判定里能定的先定：已有 final 的只补终态；
        不满足恢复条件的按原因结束；其余等 start_recovery() 续签、加载 checkpoint 之后恢复。"""
        try:
            self.reconcile_budget()
        except Exception as exc:  # noqa: BLE001 — 对账失败不能让服务起不来
            log.warning("月预算对账失败 error=%s", type(exc).__name__)
        rows = {row["task_id"]: row for row in journal.recovery_rows()}
        for user_id, snapshot in journal.snapshots(active_only=True):
            task = self._restore(user_id, snapshot)
            if task.status not in ACTIVE_STATUSES:
                continue
            row = rows.get(task.id)
            if row is not None:
                task._grant_id, task._grant_not_after = row["grant_id"], row["grant_not_after"]
                task._fingerprint, task._deadline_at = row["fingerprint"], row["deadline_at"]
                task._checkpointed = row["grant_id"] is not None and self._checkpointer is not None
            view = journal.recovery_view(task.id)
            # 第 0 步：短路。已有 final 的不续签、不查 checkpoint、不查预算，只补终态（窗口 10）
            final = view["final"]
            if final is None:
                # V3 之前写下的任务没有 final，但流里的终结事件还在
                terminal = journal.last_terminal(user_id, task.id)
                final = terminal
            if final is not None:
                if final["type"] == "done":
                    self._finish(task, "completed")
                else:
                    code = final.get("code", INTERNAL)
                    if code == INTERRUPTED:
                        self._finish(task, "interrupted", INTERRUPTED, final.get("reason"))
                    else:
                        self._finish(task, "cancelled" if code == CANCELLED else "failed", code)
                continue
            # 未结算的模型调用不管任务能不能恢复都要结算：用量未知，按预留上限计入（宁可多记），
            # 否则不能恢复的任务（中断、授权失效……）里已经发出的调用会永远漏记月预算
            carry = self._settle_open_attempts(task, view)
            verdict = self._verdict(task, row, view)
            if verdict is None:
                self._carry[task.id] = carry
                self._to_recover.append((task, row, view))
                continue
            status, code, reason = verdict
            daily = getattr(self._runner, "budget", None)
            if daily is not None and carry.total:
                # 不恢复的任务没有后续的 runner 来记日额度（恢复的任务由 runner 结束时按 meter 记）
                daily.charge(task.user_id, carry.total)
            error = {"type": "error", "code": code or CANCELLED}
            if reason:
                error["reason"] = reason
            self._append_event(task, error)
            self._finish(task, status, code, reason)

    def _settle_open_attempts(self, task: Task, view: dict) -> ModelUsage:
        """把没有 close 的模型 attempt 作废：先落带预留用量的 attempt_close，再记月预算（按 attempt 幂等）。
        返回按上限计入的用量，任务恢复时一并计入任务预算。"""
        carry = ModelUsage()
        budget = getattr(getattr(self._runner, "model", None), "budget", None)
        for opened in view["open_attempts"]:
            if opened.get("type") != "model":
                continue
            reserved = int(opened.get("reserved_tokens", 0))
            usage = ModelUsage(output_tokens=reserved, carried_output_tokens=reserved)
            self._journal.append(
                task.id, "attempt_close",
                {"attempt_id": opened["attempt_id"], "ok": False, "error": "voided_on_recovery",
                 "usage": {"inputTokens": 0, "outputTokens": reserved, "cachedTokens": 0, "providers": {}}},
                source="system")
            if budget is not None:
                budget.charge(usage, opened["attempt_id"])
            carry.add(usage)
        return carry

    def _verdict(self, task: Task, row: dict | None, view: dict) -> tuple[TaskStatus, str | None, str | None] | None:
        """不需要 I/O 就能定的恢复条件（ADR 0029 第 5 条的 1、2、3 前半、5、6、7）。
        返回 None 表示这一步都通过了；否则是 (终态, 错误码, 原因码)。"""
        interrupted = lambda reason: ("interrupted", INTERRUPTED, reason)  # noqa: E731
        if row is None:
            return interrupted("no_task_row")
        if row["cancel_requested"]:
            return ("cancelled", None, None)  # 停机期间收到的取消，启动时生效
        now = self._wall_clock()
        if row["deadline_at"] is not None and now >= row["deadline_at"]:
            return interrupted("deadline_passed")
        if now - row["created_at"] > RECOVERY_MAX_AGE_S:
            return interrupted("expired")
        if not self._recovery_enabled or self._checkpointer is None or self._grants is None:
            return interrupted("recovery_disabled")
        if row["grant_id"] is None:
            return interrupted("no_grant")  # /v1/chat 的任务没有任务授权，重启后没有可用身份
        if row["grant_not_after"] is not None and row["grant_not_after"] <= now:
            return ("failed", AUTH_EXPIRED, None)
        if row["fingerprint"] != getattr(self._runner, "fingerprint", None):
            return interrupted("version_mismatch")
        if row["recover_count"] >= MAX_RECOVERIES:
            return interrupted("recover_limit")
        if view["write_in_doubt"]:
            return interrupted("write_in_doubt")  # 写工具请求已记录、结果未知：绝不重放（第 6 条）
        return None

    def reconcile_budget(self) -> int:
        """窗口 15：attempt_close 已落库、月预算文件没来得及记账的，按 attempt 补记（幂等）。"""
        budget = getattr(getattr(self._runner, "model", None), "budget", None)
        if self._journal is None or budget is None or getattr(budget, "saved_at", None) is None:
            return 0
        settled = []
        for _task_id, payload in self._journal.settled_since(budget.saved_at - RECONCILE_SKEW_S):
            raw = payload["usage"]
            settled.append((payload["attempt_id"], ModelUsage(int(raw.get("inputTokens", 0)),
                                                              int(raw.get("outputTokens", 0)),
                                                              int(raw.get("cachedTokens", 0)),
                                                              dict(raw.get("providers") or {}))))
        return budget.reconcile(settled)

    def _restore(self, user_id: int, snapshot: dict) -> Task:
        task = Task(id=snapshot["taskId"], user_id=user_id, conversation_id=snapshot["conversationId"], message="",
                    status=snapshot["status"], answer=snapshot["answer"], stop=snapshot["stop"],
                    error_code=snapshot["errorCode"], usage=snapshot["usage"], tool_calls=snapshot["toolCalls"],
                    last_event_seq=snapshot["lastEventSeq"], created_at=snapshot["createdAt"],
                    started_at=snapshot["startedAt"], finished_at=snapshot["finishedAt"],
                    cancel_requested=snapshot["cancelRequested"], reason=snapshot.get("reason"))
        if task.status in TERMINAL_STATUSES:
            age = max(0.0, self._wall_clock() - task.finished_at) if task.finished_at is not None else 0.0
            task._finished_tick = self._clock() - age
        self._tasks[task.id] = task
        return task

    @property
    def enabled(self) -> bool:
        return self._enabled

    # ---- 创建与查询 ----

    async def create(self, user: CurrentUser, text: str, conversation_id: str | None, *,
                     idempotency_key: str | None = None, internal: bool = False) -> tuple[Task, bool]:
        """创建并启动一个任务，返回 (task, created)。幂等重放时 created=False。"""
        if not self._enabled and not internal:
            raise TaskRejected("tasks_disabled")
        self._purge_expired()
        if self._journal is not None and idempotency_key is not None:
            try:
                old = await self._journal.acall("existing", user.user_id, idempotency_key, text, conversation_id)
            except ValueError as exc:
                raise TaskRejected(str(exc)) from None
            if old is not None:
                return self._tasks.get(old["taskId"]) or self._restore(user.user_id, old), False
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
        # 带 Idempotency-Key 的任务，task_id 由 (user_id, key) 派生：创建失败后同键重试命中同一个 task_id
        task_id = await self._new_task_id(user.user_id, idempotency_key)
        task_user, credentials = user, None
        if self._grants is not None and not internal:
            # 用委托换任务级授权：之后任务只持有任务令牌和 grant_id，不再持有委托
            credentials = await self._exchange_grant(user, task_id)
            credentials.refresh = lambda c=credentials: self._refresh(c)
            task_user = replace(user, token=credentials.token, expires_at=credentials.not_after,
                                credentials=credentials)
        task = Task(id=task_id, user_id=user.user_id, conversation_id=cid, message=text,
                    created_at=self._wall_clock(), idempotency_key=idempotency_key, _user=task_user,
                    _grant_id=credentials.grant_id if credentials else None,
                    _grant_not_after=credentials.not_after if credentials else None, _credentials=credentials)
        # 带授权、有 checkpoint 存储的任务才能跨重启恢复（ADR 0029）；创建事务里就把指纹和绝对截止时间落库
        task._checkpointed = (credentials is not None and self._journal is not None
                              and self._checkpointer is not None and self._recovery_enabled)
        task._fingerprint = getattr(self._runner, "fingerprint", None)
        wall_clock_s = self._runner.limits.wall_clock_s
        task._deadline_at = task.created_at + wall_clock_s if wall_clock_s is not None else None
        if self._journal is not None:
            try:
                existing = await self._journal.acall("create", task, conversation_id, self._max_per_user)
            except ValueError as exc:
                # 创建被拒绝（事务已回滚）：刚换来的授权成了孤儿，马上撤销
                await self._revoke_orphan(credentials)
                raise TaskRejected(str(exc)) from None
            except Exception:
                await self._revoke_orphan(credentials)
                raise
            if existing is not None:
                # 并发重放：两个请求都在对方落库前派生到同一个 task_id，同一个委托换到的是同一份授权。
                # 已经落库的任务正在用它，不能当孤儿撤销
                await self._revoke_orphan(credentials, keep=await self._grant_of(existing["taskId"]))
                return self._tasks.get(existing["taskId"]) or self._restore(user.user_id, existing), False
        elif idempotency_key is not None:
            # 没有持久日志（只有测试用的进程内注册表）时，换授权期间可能已经有同键的任务登记了
            entry = self._idempotency.get((user.user_id, idempotency_key))
            if entry is not None and entry.message == text and entry.conversation_id == conversation_id:
                await self._revoke_orphan(credentials, keep=entry.task._grant_id)
                return entry.task, False
        self._tasks[task.id] = task
        self._trim_tasks()
        if idempotency_key is not None:
            self._remember_idempotency(task, text, conversation_id)
        task._worker = asyncio.create_task(self._run(task))
        task._worker.add_done_callback(lambda worker, t=task: self._on_worker_done(t, worker))
        return task, True

    async def _new_task_id(self, user_id: int, idempotency_key: str | None) -> str:
        if idempotency_key is None:
            return uuid.uuid4().hex
        derived = uuid.uuid5(TASK_ID_NAMESPACE, f"{user_id}:{idempotency_key}").hex
        # 幂等键 24 小时后过期可以复用，但旧任务（保留期更长）还占着派生出来的 ID：这时退回随机 ID
        taken = derived in self._tasks or (
            self._journal is not None and await self._journal.acall("task_exists", derived))
        return uuid.uuid4().hex if taken else derived

    async def _exchange_grant(self, user: CurrentUser, task_id: str) -> TaskCredentials:
        try:
            credentials = await self._grants.exchange(user.token, task_id)
        except GrantRejected as exc:
            if exc.status == 401 and exc.code == "unauthenticated":
                raise TaskRejected("auth_expired") from None
            raise TaskRejected("task_grant_conflict" if exc.status == 409 else "task_grant_rejected") from None
        except (GrantInactive, GrantUnavailable):
            raise TaskRejected("backend_unavailable") from None
        if credentials.not_after - self._wall_clock() <= MIN_GRANT_REMAINING_S:
            # 授权已经到期：任务 deadline 不得超过 not_after，创建时就拒绝
            await self._revoke_orphan(credentials)
            raise TaskRejected("auth_expired")
        return credentials

    async def _grant_of(self, task_id: str) -> str | None:
        task = self._tasks.get(task_id)
        if task is not None and task._grant_id is not None:
            return task._grant_id
        return await self._journal.acall("grant_of", task_id) if self._journal is not None else None

    async def _revoke_orphan(self, credentials: TaskCredentials | None, *, keep: str | None = None) -> None:
        """创建没有成功时撤销刚换来的授权。撤销失败也不影响返回：授权会在 not_after 到期后由 Java 清理。
        keep：已落库的任务正在用的授权（和刚换来的是同一份）不撤销。"""
        if credentials is None or self._grants is None or credentials.grant_id == keep:
            return
        try:
            await self._grants.revoke(credentials.grant_id)
        except Exception as exc:  # noqa: BLE001 — 清理是尽力而为，只记类型，不带异常消息
            log.warning("撤销孤儿任务授权失败，等 Java 到期清理 error=%s", type(exc).__name__)

    def get(self, user_id: int, task_id: str) -> Task | None:
        """按所有权取任务；不存在或别人的都返回 None（HTTP 层映射 404）。"""
        self._purge_expired()
        task = self._tasks.get(task_id)
        if self._journal is not None:
            snapshot = self._journal.snapshot(user_id, task_id)
            if snapshot is None:
                return None
            if task is None:
                task = self._restore(user_id, snapshot)
        return task if task is not None and task.user_id == user_id else None

    def list(self, user_id: int, *, status: str | None = None, limit: int = 20,
             cursor: str | None = None) -> tuple[list[Task], str | None]:
        """按创建时间倒序列出任务，返回 (本页任务, 下一页游标)。游标非法时从头开始。"""
        self._purge_expired()
        limit = max(1, min(int(limit), 100))
        if self._journal is not None:
            snapshots = self._journal.page(user_id, status, limit + 1, self._parse_cursor(cursor))
            page = [self._tasks.get(s["taskId"]) or self._restore(user_id, s) for s in snapshots[:limit]]
            self._trim_tasks()
            next_cursor = (f"{page[-1].created_at}:{page[-1].id}" if len(snapshots) > limit and page else None)
            return page, next_cursor
        items = [task for task in self._tasks.values()
                 if task.user_id == user_id and (status is None or task.status == status)]
        items.sort(key=lambda task: (task.created_at, task.id), reverse=True)
        boundary = self._parse_cursor(cursor)
        if boundary is not None:
            items = [task for task in items if (task.created_at, task.id) < boundary]
        page = items[:limit]
        next_cursor = (f"{page[-1].created_at}:{page[-1].id}" if len(items) > limit and page else None)
        return page, next_cursor

    async def aget(self, user_id: int, task_id: str) -> Task | None:
        if self._journal is None:
            return self.get(user_id, task_id)
        self._purge_expired()
        snapshot = await self._journal.acall("snapshot", user_id, task_id)
        return (self._tasks.get(task_id) or self._restore(user_id, snapshot)) if snapshot else None

    async def alist(self, user_id: int, *, status: str | None = None, limit: int = 20,
                    cursor: str | None = None) -> tuple[list[Task], str | None]:
        if self._journal is None:
            return self.list(user_id, status=status, limit=limit, cursor=cursor)
        self._purge_expired()
        limit = max(1, min(int(limit), 100))
        snapshots = await self._journal.acall("page", user_id, status, limit + 1, self._parse_cursor(cursor))
        page = [self._tasks.get(s["taskId"]) or self._restore(user_id, s) for s in snapshots[:limit]]
        self._trim_tasks()
        cursor = f"{page[-1].created_at}:{page[-1].id}" if len(snapshots) > limit and page else None
        return page, cursor

    async def areplay(self, task: Task, after: int) -> list[dict[str, Any]]:
        if self._journal is None:
            return self.replay(task, after)
        events = await self._journal.acall("events", task.user_id, task.id, wire=True)
        return [event for event in events if event["seq"] > after]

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
        task = await self.aget(user_id, task_id)
        if task is None:
            raise TaskNotFound(task_id)
        if task.status in ("cancelled", "interrupted"):
            return task
        if task.status in TERMINAL_STATUSES:
            raise TaskNotCancellable(task.status)
        task.cancel_requested = True
        task._cancel_event.set()
        if self._journal is not None:
            # 取消标志落库：停机期间/重启后的启动判定看它（ADR 0029 窗口 12）
            await self._journal.acall("set_cancel_requested", task.id)
        worker = task._worker
        if worker is not None and not worker.done():
            # 硬取消负责关闭进行中的上游流；协作式取消（_cancel_event）保证边界上不再发起新调用。
            # 终态由 worker 的 CancelledError 处理或 worker 结束回调补写。
            worker.cancel()
        else:
            await self._afinish_cancelled(task)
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
        if self._journal is not None:
            return [event for event in self._journal.events(task.user_id, task.id, wire=True) if event["seq"] > after]
        for index, event in enumerate(task.events):
            if event["seq"] > after:
                return task.events[index:]
        return []

    async def stream(self, task: Task):
        """兼容 /v1/chat 的订阅，断开连接只退订，任务继续执行。"""
        queue = self.subscribe(task)
        last = 0
        try:
            for event in await self.areplay(task, 0):
                last = event["seq"]
                yield event
            if task.status in TERMINAL_STATUSES:
                return
            while (event := await queue.get()) is not None:
                if event["seq"] <= last:
                    continue
                last = event["seq"]
                yield event
                if event["type"] in ("done", "error"):
                    return
        finally:
            self.unsubscribe(task, queue)

    async def cancel_conversation(self, user_id: int, conversation_id: str) -> None:
        tasks = [task for task in self._tasks.values()
                 if task.user_id == user_id and task.conversation_id == conversation_id]
        for task in tasks:
            if task.status in ACTIVE_STATUSES:
                await self.cancel(user_id, task.id)
        workers = [task._worker for task in tasks if task._worker is not None]
        if workers:
            await asyncio.gather(*workers, return_exceptions=True)
        if self._finalizers:
            await asyncio.gather(*self._finalizers, return_exceptions=True)
        await self._revoke_conversation_grants(user_id, conversation_id, tasks)
        for task in tasks:
            self._drop_task(task.id)

    async def _revoke_conversation_grants(self, user_id: int, conversation_id: str, tasks: list[Task]) -> None:
        """会话删除：这个会话下所有任务的授权都撤销（含终态后撤销失败、还留着引用的）。"""
        if self._grants is None:
            return
        grants = {task._grant_id for task in tasks if task._grant_id}
        if self._journal is not None:
            rows = await self._journal.acall("conversation_grants", user_id, conversation_id)
            grants.update(grant_id for _, grant_id in rows)
        for grant_id in grants:
            try:
                await self._grants.revoke(grant_id)
            except Exception as exc:  # noqa: BLE001
                log.warning("会话删除时撤销任务授权失败，等 Java 到期清理 error=%s", type(exc).__name__)

    async def sweep_grants(self) -> None:
        """补撤销：终态任务的授权引用还在，说明撤销没成功（Java 不可用）或进程在撤销前退出。
        启动时和每分钟跑一次；撤销幂等，和正在进行的撤销重复也没关系。"""
        if self._grants is None or self._journal is None:
            return
        for task_id, grant_id in await self._journal.acall("unrevoked_grants"):
            if task_id in self._revoking:
                continue  # 刚进入终态，正在等后台的记忆抽取做完，由 _revoke_grant 自己撤销
            try:
                await self._grants.revoke(grant_id)
            except GrantUnavailable:
                # Java 不可用：后面的也会失败（每个还要重试几次、等超时），这一轮到此为止
                log.warning("清扫任务授权时 Java 不可用，稍后重试")
                return
            except Exception as exc:  # noqa: BLE001
                log.warning("清扫任务授权失败，稍后重试 error=%s", type(exc).__name__)
                continue
            await self._journal.acall("clear_grant", task_id)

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
        """停止 worker 后再关闭日志连接；取消中的数据库事务先完成，避免终态后重新追加。"""
        self._shutting_down = True
        workers = []
        for task in list(self._tasks.values()):
            if task.status not in ACTIVE_STATUSES:
                continue
            if task._checkpointed and not task.cancel_requested:
                # 能恢复的任务：停止 worker 但不写终态，状态留在 running，下次启动按恢复协议接着做
                if task._worker is not None and not task._worker.done():
                    task._worker.cancel()
                    workers.append(task._worker)
                else:
                    self._release(task)
                continue
            task.cancel_requested = True
            task._cancel_event.set()
            if task._worker is not None and not task._worker.done():
                task._worker.cancel()
                workers.append(task._worker)
            else:
                await self._afinish_cancelled(task)
        if workers:
            await asyncio.gather(*workers, return_exceptions=True)
        if self._finalizers:
            await asyncio.gather(*self._finalizers, return_exceptions=True)
        for task in self._tasks.values():
            task._user = None

    # ---- worker ----

    async def _run(self, task: Task, recover: tuple[dict, dict] | None = None) -> None:
        """worker 主体。recover 不为 None 时是重启后的恢复：(任务行, 事件视图)，先续签、选 checkpoint 再执行。"""
        try:
            async with self._semaphore:
                if task.status not in ACTIVE_STATUSES:
                    return
                if task._cancel_event.is_set():
                    await self._afinish_cancelled(task)
                    return
                plan = None
                if recover is not None:
                    plan = await self._prepare_recovery(task, *recover)
                    if plan is None:
                        return  # 已按原因结束
                task.status = "running"
                if task.started_at is None:
                    task.started_at = self._wall_clock()
                    if self._journal is not None:
                        await self._journal.acall("append", task.id, "task.started",
                                                  {"started_at": task.started_at}, source="system")
                if plan is not None:
                    await self._announce_recovery(task, plan)
                await self._aappend_event(task, self._progress_event(task))
                with recording(self._journal, task.id, attempts=task._checkpointed):
                    await self._drive(task, plan)
        except asyncio.CancelledError:
            if self._shutting_down and task._checkpointed and not task.cancel_requested:
                # 停机：不写终态、不撤销授权，任务留在 running，下次启动按恢复协议接着做
                self._release(task)
                return
            # 硬取消（cancel()/shutdown）：补一条终态事件再收尾。这是有意吞掉取消异常：worker 的
            # 结束状态由任务终态表达，shutdown 的等待不应因此抛 CancelledError。
            await self._afinish_cancelled(task)
        except EpochLost:
            # 新实例已经接管了这个任务：这个进程是旧进程，不能再写任何状态，直接退出执行
            log.error("任务 epoch 已被新实例取走，停止执行 task=%s", task.id)
            self._release(task)
        except Exception as exc:  # noqa: BLE001 — 防御路径：任何 worker 异常都要落成 failed 终态
            # 只记异常类型：异常消息可能带用户输入/请求上下文，和 _on_worker_done 的策略保持一致
            log.error("任务执行失败 task=%s error=%s", task.id, type(exc).__name__)
            await self._afinish_failed(task, INTERNAL)
        else:
            if task.status not in TERMINAL_STATUSES:
                # 防御：runner 正常结束却没给终结事件，不能把任务永远挂在 running
                await self._afinish_failed(task, INTERNAL)

    def _release(self, task: Task) -> None:
        """让出任务：不写任何状态。订阅者收到结束哨兵，客户端按事件游标重连。"""
        task._released = True
        task._user = None
        task._credentials = None
        for queue in task._subscribers:
            queue.put_nowait(None)

    # ---- 重启恢复 ----

    def start_recovery(self) -> None:
        """在事件循环里拉起启动时判定为可恢复的任务（每个任务一个 worker，占用并发名额）。"""
        pending, self._to_recover = self._to_recover, []
        for task, row, view in pending:
            task._worker = asyncio.create_task(self._run(task, (row, view)))
            task._worker.add_done_callback(lambda worker, t=task: self._on_worker_done(t, worker))

    async def _prepare_recovery(self, task: Task, row: dict, view: dict) -> _RecoveryPlan | None:
        """条件 3（续签）、4（checkpoint）、8（额度）；不满足时结束任务并返回 None。"""
        credentials = await self._renew_for_recovery(task, row["grant_id"])
        if credentials is None:
            return None
        task._credentials = credentials
        task._user = CurrentUser(task.user_id, row["username"] or "", bool(row["is_admin"]), credentials.token,
                                 credentials.not_after, credentials)
        credentials.refresh = lambda c=credentials: self._refresh(c)
        checkpoint_id = None
        if view["checkpoints"]:
            checkpoint_id = await self._usable_checkpoint(task, view["checkpoints"])
            if checkpoint_id is None:
                await self._ainterrupt(task, "checkpoint_unusable")
                return None
        elif not view["text"]:
            await self._ainterrupt(task, "input_missing")
            return None
        # 写工具的请求和结果都已落库、但落在所选 checkpoint 之后：从这个 checkpoint 恢复会把写工具再执行一遍，
        # 恢复路径永远不重放写调用（第 6 条），所以同样按写入未决处理
        resume_seq = view["checkpoint_seq"].get(checkpoint_id, 0) if checkpoint_id else 0
        if any(seq > resume_seq for seq in view["write_request_seqs"]):
            await self._ainterrupt(task, "write_in_doubt")
            return None
        rejection = self._admission(task, row)
        if rejection is not None:
            await self._ainterrupt(task, "quota_exhausted")
            return None
        # 未结算的模型调用已经在启动时作废并记了月预算（窗口 3），这里只把同一笔按上限计入任务预算
        carry = self._carry.pop(task.id, None) or ModelUsage()
        if checkpoint_id is None:
            # 从头开始：thread 里可能留着没被引用的 checkpoint（旧进程的迟到写入），清空后再用
            await self._journal.acall("delete_thread", task.id)
        else:
            # 已完成节点留在 checkpoint_writes 里的结果不复用：从 checkpoint 起整个节点重新执行（数据反正要重查）
            await self._journal.acall("drop_pending_writes", task.id, checkpoint_id)
        return _RecoveryPlan(checkpoint_id, carry, view["text"])

    def _admission(self, task: Task, row: dict):
        budget = getattr(self._runner, "budget", None)
        rejection = budget.check(task.user_id, bool(row["is_admin"])) if budget is not None else None
        monthly = getattr(getattr(self._runner, "model", None), "budget", None)
        return rejection or (monthly.check() if monthly is not None else None)

    async def _usable_checkpoint(self, task: Task, candidates: list[str]) -> str | None:
        """从被 checkpoint_committed 引用的 checkpoint 里（新的在前）找第一个能按允许列表读出来的。
        只按 checkpoint_id 精确加载，不读 thread 的 latest（旧进程的迟到写入可能污染它）。"""
        for checkpoint_id in candidates:
            try:
                found = await self._checkpointer.aget_tuple({"configurable": {
                    "thread_id": task.id, "checkpoint_ns": "", "checkpoint_id": checkpoint_id}})
            except CheckpointUntrusted:
                log.warning("checkpoint 含有允许列表之外的类型，跳过 task=%s", task.id)
                continue
            except Exception as exc:  # noqa: BLE001
                log.warning("读取 checkpoint 失败，跳过 task=%s error=%s", task.id, type(exc).__name__)
                continue
            if found is None or found.checkpoint["id"] != checkpoint_id:
                continue
            try:
                if not await self._runner.is_resumable(task.id, checkpoint_id):
                    continue
            except Exception as exc:  # noqa: BLE001
                log.warning("checkpoint 无法还原成状态，跳过 task=%s error=%s", task.id, type(exc).__name__)
                continue
            return checkpoint_id
        return None

    async def _renew_for_recovery(self, task: Task, grant_id: str) -> TaskCredentials | None:
        """续签取得身份。401（授权撤销/过期）才算 failed(auth_expired)；Java 5xx/超时按退避重试，
        最多 recovery_auth_retry_s，仍失败标 interrupted(auth_unavailable)，不当成永久失败。"""
        deadline = time.monotonic() + self._recovery_auth_retry_s
        backoff = self._renew_backoff_s
        while True:
            try:
                grant = await self._grants.renew(grant_id)
            except GrantInactive:
                await self._afinish_failed(task, AUTH_EXPIRED)
                return None
            except (GrantRejected, GrantUnavailable) as exc:
                if time.monotonic() + backoff > deadline:
                    log.warning("恢复时续签任务授权失败，放弃 task=%s error=%s", task.id, type(exc).__name__)
                    await self._ainterrupt(task, "auth_unavailable")
                    return None
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, RENEW_BACKOFF_MAX_S)
                continue
            return credentials_of(grant)

    async def _ainterrupt(self, task: Task, reason: str) -> None:
        if task.status not in TERMINAL_STATUSES:
            await self._aappend_event(task, {"type": "error", "code": INTERRUPTED, "reason": reason})
            await self._afinish(task, "interrupted", INTERRUPTED, reason)

    async def _announce_recovery(self, task: Task, plan: _RecoveryPlan) -> None:
        count = await self._journal.acall("mark_recovered", task.id, plan.checkpoint_id)
        # 重启前推送的 delta 不持久，部分回答作废，最终答案是权威
        task.answer = ""
        await self._aappend_event(task, {"type": "recovered", "count": count,
                                         "fromCheckpoint": plan.checkpoint_id is not None})
        await self._aappend_event(task, {"type": "answer_reset"})

    async def _drive(self, task: Task, plan: _RecoveryPlan | None = None) -> None:
        user = task._user
        if user is None:  # 防御：正常路径上 running 的任务一定持有身份
            raise RuntimeError("任务缺少用户身份")
        auth_deadline = None
        if user.expires_at is not None:
            # 状态图里的 _check_auth 用 time.monotonic() 比较，所以这里也换算成真实单调时钟
            # （不用可注入的 self._clock：那个只服务于保留期，混用会让注入时钟的测试误判身份过期）
            auth_deadline = time.monotonic() + (user.expires_at - time.time())
        credentials = task._credentials
        checkpoint = None
        if task._checkpointed:
            checkpoint = CheckpointPlan(task.id, plan.checkpoint_id if plan else None,
                                        plan.carry_usage if plan else ModelUsage())
        # 任务令牌不含 propose：有授权的后台任务里写工具不可达（ADR 0029 第 6 条），不要把写工具交给模型
        stream = self._runner.run(user, (plan.text if plan and plan.text else task.message), task.conversation_id,
                                  is_cancelled=task._cancel_event.is_set, auth_deadline=auth_deadline,
                                  auth_failed=(lambda: credentials.failed) if credentials is not None else None,
                                  allow_writes=credentials is None, checkpoint=checkpoint,
                                  deadline_at=task._deadline_at if plan is not None else None)
        renewer = (asyncio.create_task(self._renew_loop(credentials))
                   if credentials is not None and self._grants is not None else None)
        terminal: tuple[TaskStatus, str | None] | None = None
        try:
            async for event in stream:
                kind = event.get("type")
                await self._aappend_event(task, event)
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
                    await self._aappend_event(task, self._progress_event(task))
        finally:
            # 硬取消时也要让 runner 的 finally（span.end、budget.charge）立刻执行完
            await stream.aclose()
            if renewer is not None:
                renewer.cancel()
                await asyncio.gather(renewer, return_exceptions=True)
        if terminal is None:
            raise RuntimeError("runner 没有产出终结事件")
        await self._afinish(task, *terminal)

    async def _renew_loop(self, credentials: TaskCredentials) -> None:
        """令牌临近过期时自动续签（ADR 0029）。

        - Java 返回 401 task_grant_inactive（授权撤销/过期）：置 failed，任务在下一个模型/工具边界以
          auth_expired 结束，不重试；
        - 5xx、超时等临时故障：按退避重试（1s 起步翻倍，上限 30s），令牌没过期前任务照常运行；
        - 令牌的 exp 已经等于 not_after 时没有可延长的了，协程结束；
        - 工具调用被 401 拒绝时不等这里，工具层直接调 ``credentials.refresh``（见 ToolExecutor._call）。
        """
        backoff = self._renew_backoff_s
        retrying = False
        while True:
            if retrying:
                wait = backoff
            elif credentials.expires_at >= credentials.not_after:
                return
            else:
                remaining = credentials.expires_at - self._wall_clock()
                wait = max(self._renew_min_interval_s, remaining - self._renew_margin_s)
            await asyncio.sleep(wait)
            try:
                grant = await self._grants.renew(credentials.grant_id)
            except GrantInactive:
                credentials.failed = True
                return
            except (GrantRejected, GrantUnavailable) as exc:
                log.warning("任务令牌续签失败，稍后重试 error=%s", type(exc).__name__)
                if retrying:
                    backoff = min(backoff * 2, RENEW_BACKOFF_MAX_S)
                retrying = True
                continue
            credentials.update(grant.token, float(grant.expiresAt))
            retrying = False
            backoff = self._renew_backoff_s

    async def _refresh(self, credentials: TaskCredentials) -> bool:
        """工具调用被 Java 以 401 拒绝时马上续签一次：还有效返回 True，已撤销/过期置 failed 返回 False。"""
        try:
            grant = await self._grants.renew(credentials.grant_id)
        except GrantInactive:
            credentials.failed = True
            return False
        except (GrantRejected, GrantUnavailable):
            return False
        credentials.update(grant.token, float(grant.expiresAt))
        return True

    def _schedule_revoke(self, task: Task) -> None:
        """进入终态后撤销授权。放到后台：不拖慢终态通知，也不占着并发名额。"""
        if task._grant_id is None or self._grants is None:
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return  # 没有事件循环（同步测试路径）：留给清扫任务
        self._revoking.add(task.id)
        finalizer = asyncio.create_task(self._revoke_grant(task))
        self._finalizers.add(finalizer)
        finalizer.add_done_callback(self._finalizers.discard)

    async def _revoke_grant(self, task: Task) -> None:
        try:
            await self._revoke_grant_now(task)
        finally:
            self._revoking.discard(task.id)

    async def _revoke_grant_now(self, task: Task) -> None:
        grant_id = task._grant_id
        if grant_id is None:
            return
        memories = getattr(self._runner, "memories", None)
        if task.status == "completed" and memories is not None:
            # 正常结束的任务会在后台抽取记忆，抽取用任务令牌写记忆：等它做完（有上限）再撤销
            await memories.wait_idle(task.user_id, timeout=MEMORY_DRAIN_S)
        task._credentials = None
        try:
            await self._grants.revoke(grant_id)
        except Exception as exc:  # noqa: BLE001 — 留着 grant_id，由清扫任务重试；只记类型
            log.warning("任务终态后撤销授权失败，稍后重试 task=%s error=%s", task.id, type(exc).__name__)
            return
        task._grant_id = None
        if self._journal is not None:
            try:
                await self._journal.acall("clear_grant", task.id)
            except Exception as exc:  # noqa: BLE001
                log.warning("清除任务授权引用失败 task=%s error=%s", task.id, type(exc).__name__)

    def _on_worker_done(self, task: Task, worker: asyncio.Task[None]) -> None:
        """也处理 worker 在启动前被取消的情况；异步补写终态。"""
        if task._worker is worker:
            task._worker = None
        if task.status in TERMINAL_STATUSES or task._released:
            return
        if not worker.cancelled() and isinstance(worker.exception(), EpochLost):
            self._release(task)  # 新实例已经接管，这里什么也不写
            return
        if worker.cancelled() or task.cancel_requested:
            work = self._afinish_cancelled(task)
        else:
            exception = worker.exception()
            log.error("任务 worker 异常退出 task=%s error=%s", task.id,
                      type(exception).__name__ if exception is not None else "None")
            work = self._afinish_failed(task, INTERNAL)
        finalizer = asyncio.create_task(work)
        self._finalizers.add(finalizer)
        finalizer.add_done_callback(self._finalizers.discard)

    # ---- 事件与状态 ----

    def _prepare_event(self, task: Task, event: dict[str, Any]) -> dict[str, Any]:
        task.last_event_seq += 1
        stored = {"seq": task.last_event_seq, **event}
        task.events.append(stored)
        overflow = len(task.events) - self._event_max
        if overflow > 0:
            del task.events[:overflow]
        self._apply_event(task, stored)
        return stored

    @staticmethod
    def _event_source(event: dict) -> str:
        kind = event.get("type")
        return (tool_source(event["name"]) if kind in ("tool_call", "tool_result") else
                "assistant" if kind in ("delta", "done") else "system")

    @staticmethod
    def _storage_failed(task: Task) -> None:
        task.status, task.error_code, task._user = "failed", "storage_unavailable", None
        for queue in task._subscribers:
            queue.put_nowait({"seq": task.last_event_seq, "type": "error", "code": "storage_unavailable"})
            queue.put_nowait(None)

    def _append_event(self, task: Task, event: dict[str, Any]) -> dict[str, Any]:
        stored = self._prepare_event(task, event)
        if self._journal is not None:
            try:
                if event.get("type") in ("done", "error"):
                    # 终结事件和 final 同一事务，(task_id,'final') 唯一，重复收尾不会出现第二条
                    if not self._journal.append_final(task.id, stored, source=self._event_source(event),
                                                      snapshot=task.snapshot()):
                        return self._drop_unpersisted(task, stored)
                else:
                    self._journal.append(task.id, "stream.event", stored, source=self._event_source(event),
                                         snapshot=task.snapshot())
            except EpochLost:
                raise
            except Exception:
                self._storage_failed(task)
                raise
        for queue in task._subscribers:
            queue.put_nowait(stored)
        return stored

    @staticmethod
    def _drop_unpersisted(task: Task, stored: dict[str, Any]) -> dict[str, Any]:
        """已经有 final 了（重复收尾）：这条终结事件没有落库，也不广播、不占 seq，实时流和回放保持一致。"""
        task.last_event_seq -= 1
        if task.events and task.events[-1] is stored:
            task.events.pop()
        return stored

    async def _aappend_event(self, task: Task, event: dict[str, Any]) -> dict[str, Any]:
        if self._journal is None:
            return self._append_event(task, event)
        stored = self._prepare_event(task, event)
        try:
            if event.get("type") in ("done", "error"):
                if not await self._journal.acall("append_final", task.id, stored,
                                                 source=self._event_source(event), snapshot=task.snapshot()):
                    return self._drop_unpersisted(task, stored)
            else:
                await self._journal.acall("append", task.id, "stream.event", stored,
                                          source=self._event_source(event), snapshot=task.snapshot())
        except EpochLost:
            raise
        except Exception:
            self._storage_failed(task)
            raise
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

    def _begin_finish(self, task: Task, status: TaskStatus, error_code: str | None,
                      reason: str | None = None) -> dict | None:
        if task.status in TERMINAL_STATUSES:
            return None
        task.status = status
        task.error_code = error_code
        task.reason = reason
        task.finished_at = self._wall_clock()
        task._finished_tick = self._clock()
        task._user = None
        return {"status": status, "error": error_code, "reason": reason, "finished_at": task.finished_at}

    def _notify_finished(self, task: Task) -> None:
        if self._journal is not None:
            task.events.clear()
        for queue in task._subscribers:
            queue.put_nowait(None)
        self._schedule_revoke(task)

    def _finish(self, task: Task, status: TaskStatus, error_code: str | None = None,
                reason: str | None = None) -> None:
        payload = self._begin_finish(task, status, error_code, reason)
        if payload is None:
            return
        try:
            if self._journal is not None:
                self._journal.append(task.id, "task.finished", payload, source="system", snapshot=task.snapshot())
        except EpochLost:
            # 新实例已经接管：这个进程不能通知、更不能撤销新实例还在用的授权
            self._release(task)
            raise
        except BaseException:
            self._notify_finished(task)
            raise
        self._notify_finished(task)

    async def _afinish(self, task: Task, status: TaskStatus, error_code: str | None = None,
                       reason: str | None = None) -> None:
        payload = self._begin_finish(task, status, error_code, reason)
        if payload is None:
            return
        try:
            if self._journal is not None:
                await self._journal.acall("append", task.id, "task.finished", payload,
                                         source="system", snapshot=task.snapshot())
        except EpochLost:
            self._release(task)
            raise
        except BaseException:
            self._notify_finished(task)
            raise
        self._notify_finished(task)

    async def _afinish_cancelled(self, task: Task) -> None:
        if task.status not in TERMINAL_STATUSES:
            code = INTERRUPTED if self._shutting_down else CANCELLED
            await self._aappend_event(task, {"type": "error", "code": code})
            await self._afinish(task, "interrupted" if self._shutting_down else "cancelled")

    async def _afinish_failed(self, task: Task, code: str) -> None:
        if task.status not in TERMINAL_STATUSES:
            await self._aappend_event(task, {"type": "error", "code": code})
            await self._afinish(task, "failed", code)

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
