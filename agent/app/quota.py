"""配额与降级（docs/agent/design.md「配额与降级」）。

| 限制 | 初始值 | 超出时 |
|---|---|---|
| 每用户每日 token（输入 + 输出） | 普通用户 200k，管理员 1M | 429 daily_quota_exceeded |
| 每用户请求频率 | 10 次/分钟 | 429 rate_limited |
| 单轮上限 | 8 次工具调用、4k 输出 token | 见 app/graph/turn.py |
| 模型故障 | 重试一次后熔断 60 秒 | 503 / SSE error agent_unavailable |

用户日额度持久化在 agent_runtime.usage_daily（ADR 0029 F3）：调用前预留、调用后结算，重启后不清零；
没有持久库的测试应用用进程内计数。频率限制（RateLimiter）和熔断（CircuitBreaker）仍在进程内存里：
窗口只有几十秒，重启归零可以接受，ADR 没有要求持久化。
「每日」按北京时间（Asia/Shanghai）的自然日计算。
"""

from __future__ import annotations

import logging
import time
from collections import deque
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from datetime import time as dtime
from typing import Any

from .model import ChatModel, ModelError, ModelResponse, TextDelta
from .tools.registry import ToolSpec

log = logging.getLogger(__name__)

# 北京时间。用固定的 +08:00（中国没有夏令时），不依赖运行环境里有没有时区数据库
TZ = timezone(timedelta(hours=8), "Asia/Shanghai")

# 错误码（前端按码显示文案）
RATE_LIMITED = "rate_limited"
DAILY_QUOTA_EXCEEDED = "daily_quota_exceeded"
AGENT_UNAVAILABLE = "agent_unavailable"


@dataclass(frozen=True)
class QuotaConfig:
    daily_tokens_user: int = 200_000
    daily_tokens_admin: int = 1_000_000
    requests_per_minute: int = 10
    breaker_cooldown_s: float = 60.0


@dataclass(frozen=True)
class Rejection:
    code: str
    retry_after_s: int


class RateLimiter:
    """滑动窗口：任意 60 秒内最多 limit 次。"""

    def __init__(self, limit: int, window_s: float = 60.0, clock: Callable[[], float] = time.monotonic):
        self._limit = limit
        self._window = window_s
        self._clock = clock
        self._hits: dict[int, deque[float]] = {}
        self._last_sweep = clock()

    def acquire(self, user_id: int) -> Rejection | None:
        now = self._clock()
        # 每个窗口清理一次已经过期的用户，免得条目随用户数一直增长
        if now - self._last_sweep >= self._window:
            self._last_sweep = now
            for uid in [u for u, h in self._hits.items() if not h or now - h[-1] >= self._window]:
                del self._hits[uid]
        hits = self._hits.setdefault(user_id, deque())
        while hits and now - hits[0] >= self._window:
            hits.popleft()
        if len(hits) >= self._limit:
            return Rejection(RATE_LIMITED, max(1, int(self._window - (now - hits[0])) + 1))
        hits.append(now)
        return None


@dataclass(frozen=True)
class Reservation:
    """一次模型调用在日额度里预留的 token（调用前预留，调用后按实际用量结算）。"""

    user_id: int
    day: date
    tokens: int


class DailyQuotaExceeded(Exception):
    """日额度用完：在模型调用前预留失败时抛出，不是模型故障（不重试、不熔断）。任务以 daily_quota_exceeded 结束。"""

    code = DAILY_QUOTA_EXCEEDED

    def __init__(self, retry_after_s: int = 1):
        super().__init__(DAILY_QUOTA_EXCEEDED)
        self.retry_after_s = retry_after_s


class MemoryUsageStore:
    """进程内的日额度计数。只给没有持久库的测试应用用；正式服务用 JournalUsageStore（重启后不清零）。"""

    def __init__(self) -> None:
        self._tokens: dict[tuple[int, date], int] = {}
        self._reserved: dict[tuple[int, date], int] = {}

    async def used(self, user_id: int, day: date) -> int:
        key = (user_id, day)
        return self._tokens.get(key, 0) + self._reserved.get(key, 0)

    async def reserve(self, user_id: int, day: date, tokens: int, limit: int) -> bool:
        key = (user_id, day)
        # 没有 await：单线程事件循环里判断和累加之间不会被打断
        if self._tokens.get(key, 0) + self._reserved.get(key, 0) >= limit:
            return False
        self._reserved[key] = self._reserved.get(key, 0) + tokens
        return True

    async def settle(self, user_id: int, day: date, reserved: int, actual: int) -> None:
        key = (user_id, day)
        self._reserved[key] = max(self._reserved.get(key, 0) - reserved, 0)
        self._tokens[key] = self._tokens.get(key, 0) + max(actual, 0)
        for stale in [k for k in {*self._tokens, *self._reserved} if k[1] < day]:
            self._tokens.pop(stale, None)
            self._reserved.pop(stale, None)


class JournalUsageStore:
    """持久的日额度计数（agent_runtime.usage_daily，经 TurnJournal 的专用连接和线程访问）。"""

    def __init__(self, journal: Any):
        self._journal = journal

    async def used(self, user_id: int, day: date) -> int:
        return await self._journal.acall("usage_used", user_id, day)

    async def reserve(self, user_id: int, day: date, tokens: int, limit: int) -> bool:
        return await self._journal.acall("usage_reserve", user_id, day, tokens, limit)

    async def settle(self, user_id: int, day: date, reserved: int, actual: int) -> None:
        await self._journal.acall("usage_settle", user_id, day, reserved, actual)


class DailyTokenBudget:
    """每用户每日 token 额度（ADR 0029 第 4 条）。

    - 准入（check）读 已结算 + 已预留；
    - 每次模型调用前 reserve：这一天还有余量才把单次响应上限预留进去，没有就抛 DailyQuotaExceeded，
      并发的调用在存储层逐个判断，不会一起越过上限；
    - 调用后 settle：扣掉预留、加上实际用量。调用中途失败按 0 结算，被取消按预留上限结算（宁可多记）。

    「每日」按北京时间的自然日；预留和结算用同一个 Reservation.day，跨零点的调用记在它开始的那一天。
    """

    def __init__(self, user_limit: int, admin_limit: int, now: Callable[[], datetime] = lambda: datetime.now(TZ),
                 store: MemoryUsageStore | JournalUsageStore | None = None):
        self._limits = (user_limit, admin_limit)
        self._now = now
        self._store = store or MemoryUsageStore()

    def limit(self, admin: bool) -> int:
        return self._limits[1] if admin else self._limits[0]

    def _rejection(self, now: datetime) -> Rejection:
        midnight = datetime.combine(now.date() + timedelta(days=1), dtime.min, TZ)
        return Rejection(DAILY_QUOTA_EXCEEDED, max(1, int((midnight - now).total_seconds())))

    async def used(self, user_id: int) -> int:
        return await self._store.used(user_id, self._now().date())

    async def check(self, user_id: int, admin: bool) -> Rejection | None:
        now = self._now()
        if await self._store.used(user_id, now.date()) >= self.limit(admin):
            return self._rejection(now)
        return None

    async def reserve(self, user_id: int, admin: bool, tokens: int) -> Reservation:
        now = self._now()
        if not await self._store.reserve(user_id, now.date(), tokens, self.limit(admin)):
            raise DailyQuotaExceeded(self._rejection(now).retry_after_s)
        return Reservation(user_id, now.date(), tokens)

    async def settle(self, reservation: Reservation, actual_tokens: int) -> None:
        await self._store.settle(reservation.user_id, reservation.day, reservation.tokens, actual_tokens)


class ModelUnavailable(ModelError):
    """熔断中，没有调用模型。"""


class CircuitBreaker:
    def __init__(self, cooldown_s: float, clock: Callable[[], float] = time.monotonic):
        self._cooldown = cooldown_s
        self._clock = clock
        self._open_until = 0.0

    @property
    def is_open(self) -> bool:
        return self._clock() < self._open_until

    def retry_after_s(self) -> int:
        return max(1, int(self._open_until - self._clock()) + 1)

    def trip(self) -> None:
        self._open_until = self._clock() + self._cooldown

    def reset(self) -> None:
        self._open_until = 0.0


class ResilientModel:
    """给模型加上「暂时性故障重试一次，仍失败就熔断」。

    - 只有还没向用户输出任何文字时才重试；已经输出了一部分再失败，重试会让用户看到重复的内容，这一轮直接算失败，
      但不熔断（一次连接中断不代表模型服务不可用）；
    - 非暂时性错误（transient=False，例如请求本身导致的 4xx）不重试、不熔断，免得一个用户的请求让所有人都用不了。
    """

    def __init__(self, inner: ChatModel, breaker: CircuitBreaker):
        self._inner = inner
        self.breaker = breaker
        self.name = inner.name

    async def stream(self, messages: list[dict[str, Any]], tools: list[ToolSpec] | None,
                     max_tokens: int) -> AsyncIterator[TextDelta | ModelResponse]:
        if self.breaker.is_open:
            raise ModelUnavailable("熔断中")
        for attempt in range(2):
            emitted = False
            try:
                async for event in self._inner.stream(messages, tools, max_tokens):
                    emitted = emitted or isinstance(event, TextDelta)
                    yield event
                self.breaker.reset()
                return
            except ModelError as e:
                if not e.transient or emitted:
                    raise
                if attempt == 0:
                    continue
                self.breaker.trip()
                raise


class BreakerGroup:
    """多个供应商的熔断器。全部打开才算模型不可用：只要还有一家能用，请求就不该被 503 挡下。"""

    def __init__(self, breakers: Sequence[CircuitBreaker]):
        self._breakers = list(breakers)

    @property
    def is_open(self) -> bool:
        return all(b.is_open for b in self._breakers)

    def retry_after_s(self) -> int:
        return min(b.retry_after_s() for b in self._breakers)

    def trip(self) -> None:
        for b in self._breakers:
            b.trip()

    def reset(self) -> None:
        for b in self._breakers:
            b.reset()


class FailoverModel:
    """按顺序用供应商：前一家失败且值得换（ModelError.failover）时切到下一家。熔断按供应商分开。

    - 已经向用户输出了文字就不切：换一家会让用户看到重复或接不上的内容，和 ResilientModel 不重试的理由一样；
    - 请求本身的错误不切：换一家也一样，还会多花钱；
    - 401、403 是这一家的配置问题，所有请求都会失败，打开它的熔断，冷却期内不再白白多发一次请求。
      其他 4xx 只切不熔断：Go 把部分参数错误也标成 server_error（实测负数 max_tokens 是 422 + server_error），
      不能让一个请求把所有人都推到收费的兜底上。
    """

    def __init__(self, models: Sequence[ResilientModel], on_failover: Callable[[int | None], None] | None = None):
        self._models = list(models)
        self._on_failover = on_failover
        self.name = self._models[0].name

    async def stream(self, messages: list[dict[str, Any]], tools: list[ToolSpec] | None,
                     max_tokens: int) -> AsyncIterator[TextDelta | ModelResponse]:
        for index, model in enumerate(self._models):
            emitted = False
            try:
                async for event in model.stream(messages, tools, max_tokens):
                    emitted = emitted or isinstance(event, TextDelta)
                    if index > 0 and isinstance(event, ModelResponse):
                        # 主供应商失败的调用没有用量，只看用量分不出切换过，所以在这里标上
                        for entry in event.usage.providers.values():
                            entry["failovers"] = 1
                    yield event
                return
            except ModelError as e:
                if index == len(self._models) - 1 or emitted or not e.failover:
                    raise
                if e.status in (401, 403):
                    model.breaker.trip()
                # 熔断期间每个请求都会走到这里，只有真的失败才告警，免得刷屏
                level = logging.INFO if isinstance(e, ModelUnavailable) else logging.WARNING
                log.log(level, "模型 %s 失败（%s），切到下一个供应商", model.name, e)
                if self._on_failover is not None:
                    self._on_failover(e.status)
