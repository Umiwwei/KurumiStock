"""全站月度预算（docs/agent/design.md「已定事项 · 月度预算」）。

所有用户合计每月一个预算（默认 ¥100），和单用户配额（app/quota.py）相互独立。两道限制：

- 日限额 = 月预算 ÷ 当月天数，按北京时间自然日计；
- 月上限 = 月预算，按北京时间自然月计。

到达任一限制就进入「额度用尽」状态：只停用 AI 助手，不再调用任何收费模型（也不换备用模型），
错误码带原因（budget_daily_exhausted / budget_monthly_exhausted），和模型故障（agent_unavailable）区分开。

花费按模型返回的 token 用量和配置的单价估算（MODEL_PRICE_*），以 Langfuse 成本报表为准每周核对。
花费记在一个 JSON 文件里（AGENT_STATE_DIR），服务重启不清零；每次记账后原子地写回。
P1 单实例部署；多实例时换成共享存储，接口不变。

OpenCode Go 是包月订阅，没有按 token 的边际费用：它的调用不计入花费，只把额度消耗另记一笔。
切到兜底供应商的次数也记在这里，其中 429 单独统计（多半是 Go 额度用完），频繁出现时再定限流策略。
"""

from __future__ import annotations

import calendar
import json
import logging
import os
import tempfile
import threading
import time
from collections import deque
from collections.abc import AsyncIterator, Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from .attempts import current_attempt
from .model import ChatModel, ModelError, ModelResponse, ModelUsage, TextDelta
from .providers import OPENCODE
from .quota import TZ, Rejection
from .tools.registry import ToolSpec

log = logging.getLogger(__name__)

# 已记账的 attempt ID 保留这么多条（对账去重用）。对账只看 saved_at 前 RECONCILE_SKEW_S 秒以内写下的 attempt，
# 远小于这个数能装下的量
SETTLED_KEEP = 4096
RECONCILE_SKEW_S = 120.0

BUDGET_DAILY_EXHAUSTED = "budget_daily_exhausted"
BUDGET_MONTHLY_EXHAUSTED = "budget_monthly_exhausted"
_MILLION = Decimal(1_000_000)


@dataclass(frozen=True)
class Prices:
    """模型单价，元 / 百万 token。缓存命中的输入按 cached_input 计，其余输入按 input 计。"""

    input: Decimal
    cached_input: Decimal
    output: Decimal

    def cost(self, usage: ModelUsage) -> Decimal:
        cached = min(usage.cached_tokens, usage.input_tokens)
        return ((usage.input_tokens - cached) * self.input + cached * self.cached_input
                + usage.output_tokens * self.output) / _MILLION


# DeepSeek 官方 deepseek-flash 的价格（维护者提供，2026-11-04）。预算和报告的 cost_cny 按高峰价，宁可早停；
# 报告另给一份空闲价。改价格时 config.py 里 MODEL_PRICE_* 的默认值一起改（有测试对齐）
PEAK_PRICES = Prices(Decimal(2), Decimal("0.04"), Decimal(8))
IDLE_PRICES = Prices(Decimal(1), Decimal("0.02"), Decimal(4))


def provider_cost(providers: dict[str, dict[str, float]], prices: Prices) -> Decimal:
    """按供应商分开的用量折算花费，订阅的供应商不计。"""
    total = Decimal(0)
    for name, entry in providers.items():
        if name != OPENCODE:
            total += prices.cost(ModelUsage(int(entry.get("inputTokens", 0)), int(entry.get("outputTokens", 0)),
                                            int(entry.get("cachedTokens", 0))))
    return total


def usage_cost(usage: ModelUsage, prices: Prices) -> Decimal:
    """一次用量的花费。没有供应商信息（假模型、旧的原始记录）时按全部计费。"""
    return provider_cost(usage.providers, prices) if usage.providers else prices.cost(usage)


def priced_providers(providers: dict[str, dict[str, float]]) -> dict[str, dict[str, float]]:
    """给评测报告用：每个供应商的用量加上高峰价和空闲价的估算花费。"""
    return {name: {**entry, "costCny": float(provider_cost({name: entry}, PEAK_PRICES)),
                   "costCnyIdle": float(provider_cost({name: entry}, IDLE_PRICES))}
            for name, entry in providers.items()}


class BudgetExhausted(ModelError):
    """额度用尽，没有调用模型。不是模型故障：不重试、不熔断。"""

    def __init__(self, code: str):
        super().__init__(code, transient=False)
        self.code = code


class MonthlyBudget:
    def __init__(self, monthly_cny: Decimal, prices: Prices, state_file: Path | None,
                 now: Callable[[], datetime] = lambda: datetime.now(TZ)):
        self.monthly = monthly_cny
        self.prices = prices
        self._file = state_file
        self._now = now
        self._lock = threading.Lock()
        self._month, self._day = "", ""
        self._month_spent = self._day_spent = Decimal(0)
        # 本月 Go 额度消耗（美元）、切到下一个供应商的次数、其中因 429 切换的次数。只统计，不参与限额
        self._month_quota_usd = Decimal(0)
        self._month_failovers = self._month_quota_failovers = 0
        # 记账写不进文件时置位：重启会丢掉这段花费，所以按已用完处理，直到修好并重启
        self._persist_failed = False
        # 恢复协议（ADR 0029 窗口 3、15）：按 attempt 记账时，已记过的 attempt ID 一起落盘，对账和重复结算都不会重复记。
        # saved_at 是上一次成功写文件的时间（epoch 秒），启动对账只补这个时间之后写下的 attempt
        self._settled: deque[str] = deque(maxlen=SETTLED_KEEP)
        self.saved_at: float | None = None
        self._load()
        self._probe()
        if self._file is not None and not self._file.is_file():
            # 第一次启动就把空账本落盘：saved_at 是启动对账的起点，没有它就没法判断哪些用量事件还没记进来
            self._persist()

    # ---- 状态 ----

    def _load(self) -> None:
        if self._file is None or not self._file.is_file():
            return
        try:
            data = json.loads(self._file.read_text(encoding="utf-8"))
            month, day = str(data["month"]), str(data["day"])
            month_spent, day_spent = Decimal(data["month_spent"]), Decimal(data["day_spent"])
            if not (month_spent.is_finite() and day_spent.is_finite()) or month_spent < 0 or day_spent < 0:
                raise ValueError("花费不是有限的非负数")
            self._month, self._day, self._month_spent, self._day_spent = month, day, month_spent, day_spent
            try:
                self._settled.extend(str(x) for x in data.get("settled", []))
                saved_at = data.get("saved_at")
                self.saved_at = float(saved_at) if saved_at is not None else None
            except (ValueError, TypeError):
                self._settled.clear()
                self.saved_at = None
            # 这几项是后加的统计，旧文件没有；它们不影响限额，坏了也只是统计不准，不按额度用完处理
            try:
                self._month_quota_usd = Decimal(str(data.get("month_quota_usd", "0")))
                self._month_failovers = int(data.get("month_failovers", 0))
                self._month_quota_failovers = int(data.get("month_quota_failovers", 0))
            except (ValueError, TypeError, ArithmeticError):
                log.warning("预算记录 %s 里的额度统计无法解析，从 0 开始", self._file)
                self._month_quota_usd, self._month_failovers, self._month_quota_failovers = Decimal(0), 0, 0
        # ArithmeticError：Decimal 解析非数字字符串；OSError：读不了文件。都不能让服务起不来
        except (ValueError, KeyError, TypeError, ArithmeticError, OSError):
            # 文件坏了不能当成「没花过钱」悄悄放开：按本月已用完处理，等人检查
            log.error("预算记录 %s 无法解析，按本月额度已用完处理", self._file)
            now = self._now()
            self._month, self._day = now.strftime("%Y-%m"), now.strftime("%Y-%m-%d")
            self._month_spent = self._day_spent = self.monthly

    def _probe(self) -> None:
        """启动时确认状态目录可写：写不了就启动失败，不要等到第一次记账才发现、重启后花费「回血」。"""
        if self._file is None:
            return
        self._file.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self._file.parent, prefix=".probe-")
        os.close(fd)
        os.unlink(tmp)

    def _save(self) -> None:
        if self._file is None:
            return
        self._file.parent.mkdir(parents=True, exist_ok=True)
        now = time.time()
        data = {"month": self._month, "day": self._day, "settled": list(self._settled), "saved_at": now,
                "month_spent": str(self._month_spent), "day_spent": str(self._day_spent),
                "month_quota_usd": str(self._month_quota_usd), "month_failovers": self._month_failovers,
                "month_quota_failovers": self._month_quota_failovers}
        fd, tmp = tempfile.mkstemp(dir=self._file.parent, prefix=".budget-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, self._file)
            self.saved_at = now
        finally:
            # replace 成功后临时文件已经不在了；失败时（磁盘满等）把它删掉，免得残留
            Path(tmp).unlink(missing_ok=True)

    def _roll(self) -> datetime:
        now = self._now()
        month, day = now.strftime("%Y-%m"), now.strftime("%Y-%m-%d")
        if month != self._month:
            self._month, self._month_spent = month, Decimal(0)
            self._month_quota_usd, self._month_failovers, self._month_quota_failovers = Decimal(0), 0, 0
        if day != self._day:
            self._day, self._day_spent = day, Decimal(0)
        return now

    def daily_limit(self, now: datetime | None = None) -> Decimal:
        now = now or self._now()
        return self.monthly / calendar.monthrange(now.year, now.month)[1]

    # ---- 对外 ----

    def check(self) -> Rejection | None:
        """额度用尽时返回原因和距离恢复的秒数，否则返回 None。"""
        with self._lock:
            now = self._roll()
            if self._month_spent >= self.monthly or self._persist_failed:
                first = (now.replace(day=1) + timedelta(days=32)).replace(day=1, hour=0, minute=0, second=0,
                                                                           microsecond=0)
                return Rejection(BUDGET_MONTHLY_EXHAUSTED, max(1, int((first - now).total_seconds())))
            if self._day_spent >= self.daily_limit(now):
                tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
                return Rejection(BUDGET_DAILY_EXHAUSTED, max(1, int((tomorrow - now).total_seconds())))
            return None

    def _persist(self) -> None:
        # P1 单实例、量小：在锁里同步写文件（每次模型调用一次，文件很小）。并发多时再改成锁外异步落盘
        try:
            self._save()
        except OSError:
            self._persist_failed = True
            log.exception("预算记录写入失败，AI 助手按本月额度已用完停用，修好状态目录后重启")

    def charge(self, usage: ModelUsage, attempt_id: str | None = None) -> Decimal:
        """记账。带 attempt_id 时按 attempt 幂等：同一个 attempt 只记一次（结算、恢复、启动对账都可能碰到它）。"""
        cost = usage_cost(usage, self.prices)
        quota = Decimal(str(sum(e.get("quotaUsd", 0) for e in usage.providers.values())))
        with self._lock:
            if attempt_id is not None:
                if attempt_id in self._settled:
                    return Decimal(0)
                self._settled.append(attempt_id)
            elif cost <= 0 and quota <= 0:
                return cost
            self._roll()
            self._month_spent += cost
            self._day_spent += cost
            self._month_quota_usd += quota
            self._persist()
        return cost

    def reconcile(self, settled: Iterable[tuple[str, ModelUsage]]) -> int:
        """启动对账：事件日志里已落库、预算文件没来得及记的 attempt 补记（窗口 15）。返回补记了多少条。"""
        count = 0
        for attempt_id, usage in settled:
            if attempt_id not in self._settled:
                self.charge(usage, attempt_id)
                count += 1
        return count

    def record_failover(self, status: int | None) -> None:
        """切到下一个供应商时调用。429 单独统计：多半是 Go 额度（含 5 小时、一周的分段上限）用完。"""
        with self._lock:
            self._roll()
            self._month_failovers += 1
            if status == 429:
                self._month_quota_failovers += 1
            self._persist()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            now = self._roll()
            return {"month": self._month, "monthSpent": float(self._month_spent), "monthLimit": float(self.monthly),
                    "daySpent": float(self._day_spent), "dayLimit": float(self.daily_limit(now)),
                    "quotaUsd": float(self._month_quota_usd), "failovers": self._month_failovers,
                    "quotaFailovers": self._month_quota_failovers}


class BudgetedModel:
    """每次调用模型前检查额度，调用后按用量记账。额度用尽时直接抛 BudgetExhausted，不发出请求。"""

    def __init__(self, inner: ChatModel, budget: MonthlyBudget):
        self._inner = inner
        self.budget = budget
        self.name = inner.name

    def settle(self, attempt_id: str, usage: ModelUsage) -> None:
        """可恢复任务的用量在 attempt_close 落库之后才记账（见 app/graph/turn.py），按 attempt 幂等。"""
        self.budget.charge(usage, attempt_id)

    async def aclose(self) -> None:
        aclose = getattr(self._inner, "aclose", None)
        if aclose is not None:
            await aclose()

    async def stream(self, messages: list[dict[str, Any]], tools: list[ToolSpec] | None,
                     max_tokens: int) -> AsyncIterator[TextDelta | ModelResponse]:
        rejection = self.budget.check()
        if rejection:
            raise BudgetExhausted(rejection.code)
        async for event in self._inner.stream(messages, tools, max_tokens):
            if isinstance(event, ModelResponse) and current_attempt.get() is None:
                # 有 attempt 的调用由调用方在 attempt_close 之后 settle，这里不重复记
                self.budget.charge(event.usage)
            yield event
