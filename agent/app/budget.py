"""全站月度预算（docs/agent/design.md「已定事项 · 月度预算」）。

所有用户合计每月一个预算（默认 ¥100），和单用户配额（app/quota.py）相互独立。两道限制：

- 日限额 = 月预算 ÷ 当月天数，按北京时间自然日计；
- 月上限 = 月预算，按北京时间自然月计。

到达任一限制就进入「额度用尽」状态：只停用 AI 助手，不再调用任何收费模型（也不换备用模型），
错误码带原因（budget_daily_exhausted / budget_monthly_exhausted），和模型故障（agent_unavailable）区分开。

花费按模型返回的 token 用量和配置的单价估算（MODEL_PRICE_*），以 Langfuse 成本报表为准每周核对。
花费记在一个 JSON 文件里（AGENT_STATE_DIR），服务重启不清零；每次记账后原子地写回。
P1 单实例部署；多实例时换成共享存储，接口不变。
"""

from __future__ import annotations

import calendar
import json
import logging
import os
import tempfile
import threading
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from .model import ChatModel, ModelError, ModelResponse, ModelUsage, TextDelta
from .quota import TZ, Rejection
from .tools.registry import ToolSpec

log = logging.getLogger(__name__)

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
        # 记账写不进文件时置位：重启会丢掉这段花费，所以按已用完处理，直到修好并重启
        self._persist_failed = False
        self._load()
        self._probe()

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
        data = {"month": self._month, "day": self._day,
                "month_spent": str(self._month_spent), "day_spent": str(self._day_spent)}
        fd, tmp = tempfile.mkstemp(dir=self._file.parent, prefix=".budget-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, self._file)
        finally:
            # replace 成功后临时文件已经不在了；失败时（磁盘满等）把它删掉，免得残留
            Path(tmp).unlink(missing_ok=True)

    def _roll(self) -> datetime:
        now = self._now()
        month, day = now.strftime("%Y-%m"), now.strftime("%Y-%m-%d")
        if month != self._month:
            self._month, self._month_spent = month, Decimal(0)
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

    def charge(self, usage: ModelUsage) -> Decimal:
        cost = self.prices.cost(usage)
        if cost <= 0:
            return cost
        with self._lock:
            self._roll()
            self._month_spent += cost
            self._day_spent += cost
            # P1 单实例、量小：在锁里同步写文件（每次模型调用一次，文件很小）。并发多时再改成锁外异步落盘
            try:
                self._save()
            except OSError:
                self._persist_failed = True
                log.exception("预算记录写入失败，AI 助手按本月额度已用完停用，修好状态目录后重启")
        return cost

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            now = self._roll()
            return {"month": self._month, "monthSpent": float(self._month_spent), "monthLimit": float(self.monthly),
                    "daySpent": float(self._day_spent), "dayLimit": float(self.daily_limit(now))}


class BudgetedModel:
    """每次调用模型前检查额度，调用后按用量记账。额度用尽时直接抛 BudgetExhausted，不发出请求。"""

    def __init__(self, inner: ChatModel, budget: MonthlyBudget):
        self._inner = inner
        self.budget = budget
        self.name = inner.name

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
            if isinstance(event, ModelResponse):
                self.budget.charge(event.usage)
            yield event
