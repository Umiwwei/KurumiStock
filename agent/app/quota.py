"""配额与降级（docs/agent/design.md「配额与降级」）。

| 限制 | 初始值 | 超出时 |
|---|---|---|
| 每用户每日 token（输入 + 输出） | 普通用户 200k，管理员 1M | 429 daily_quota_exceeded |
| 每用户请求频率 | 10 次/分钟 | 429 rate_limited |
| 单轮上限 | 8 次工具调用、4k 输出 token | 见 app/graph/turn.py |
| 模型故障 | 重试一次后熔断 60 秒 | 503 / SSE error agent_unavailable |

P1 的计数存在进程内存里（单实例部署）；多实例时换成 Redis 等共享存储，接口不变。
「每日」按北京时间（Asia/Shanghai）的自然日计算。
"""

from __future__ import annotations

import logging
import time
from collections import deque
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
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


class DailyTokenBudget:
    """每用户每日 token 额度。开始一轮前检查是否已用完，结束后记账，不预占。

    所以额度只是软上限：同一用户同时进行的几轮都能通过检查，最多超出「并发轮数 × 单轮消耗」。
    并发轮数受频率限制（10 次/分钟）约束，单轮输出受 4k token 上限约束，超出量有界。
    """

    def __init__(self, user_limit: int, admin_limit: int, now: Callable[[], datetime] = lambda: datetime.now(TZ)):
        self._limits = (user_limit, admin_limit)
        self._now = now
        self._day = self._now().date()
        self._used: dict[int, int] = {}

    def _roll(self) -> datetime:
        now = self._now()
        if now.date() != self._day:
            self._day, self._used = now.date(), {}
        return now

    def limit(self, admin: bool) -> int:
        return self._limits[1] if admin else self._limits[0]

    def used(self, user_id: int) -> int:
        self._roll()
        return self._used.get(user_id, 0)

    def check(self, user_id: int, admin: bool) -> Rejection | None:
        now = self._roll()
        if self._used.get(user_id, 0) >= self.limit(admin):
            midnight = datetime.combine(now.date() + timedelta(days=1), dtime.min, TZ)
            return Rejection(DAILY_QUOTA_EXCEEDED, max(1, int((midnight - now).total_seconds())))
        return None

    def charge(self, user_id: int, tokens: int) -> None:
        self._roll()
        if tokens > 0:
            self._used[user_id] = self._used.get(user_id, 0) + tokens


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
