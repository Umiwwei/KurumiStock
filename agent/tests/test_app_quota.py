from datetime import datetime, timedelta

import pytest

from app.model import ModelError, ModelResponse, TextDelta
from app.quota import (
    TZ,
    CircuitBreaker,
    DailyQuotaExceeded,
    DailyTokenBudget,
    ModelUnavailable,
    RateLimiter,
    ResilientModel,
)


class Clock:
    def __init__(self, now=0.0):
        self.now = now

    def __call__(self):
        return self.now


def test_rate_limiter_sliding_window():
    clock = Clock()
    limiter = RateLimiter(10, clock=clock)
    assert all(limiter.acquire(1) is None for _ in range(10))
    rejected = limiter.acquire(1)
    assert rejected.code == "rate_limited" and 1 <= rejected.retry_after_s <= 61
    assert limiter.acquire(2) is None
    clock.now = 60
    assert limiter.acquire(1) is None
    assert set(limiter._hits) == {1}  # 用户 2 的记录已过期，被清掉


async def charge(budget, user_id, tokens, admin=False):
    """预留 + 结算一次调用，等价于用掉 tokens。"""
    await budget.settle(await budget.reserve(user_id, admin, 10), tokens)


@pytest.mark.anyio
async def test_daily_budget_resets_at_beijing_midnight():
    now = [datetime(2026, 10, 31, 23, 59, tzinfo=TZ)]
    budget = DailyTokenBudget(200_000, 1_000_000, now=lambda: now[0])
    await charge(budget, 1, 200_000)
    rejected = await budget.check(1, admin=False)
    assert rejected.code == "daily_quota_exceeded" and rejected.retry_after_s == 60
    assert await budget.check(1, admin=True) is None  # 管理员额度 1M
    now[0] += timedelta(minutes=2)
    assert await budget.check(1, admin=False) is None and await budget.used(1) == 0


@pytest.mark.anyio
async def test_reservation_counts_until_settled_and_is_refused_at_the_limit():
    budget = DailyTokenBudget(1000, 5000)
    first = await budget.reserve(1, False, 600)
    assert await budget.used(1) == 600  # 准入读 已结算 + 已预留
    second = await budget.reserve(1, False, 600)  # 600 < 1000：还有余量，允许越过上限至多一个预留量
    assert await budget.used(1) == 1200
    with pytest.raises(DailyQuotaExceeded):
        await budget.reserve(1, False, 1)  # 已经没有余量
    assert (await budget.check(1, admin=False)).code == "daily_quota_exceeded"
    await budget.settle(first, 100)  # 实际只用了 100：释放多余的预留
    await budget.settle(second, 0)  # 失败的调用没有用量
    assert await budget.used(1) == 100
    assert await budget.check(1, admin=False) is None
    assert await budget.used(2) == 0  # 别的用户不受影响


@pytest.mark.anyio
async def test_reservation_settles_on_the_day_it_started():
    now = [datetime(2026, 10, 31, 23, 59, tzinfo=TZ)]
    budget = DailyTokenBudget(1000, 1000, now=lambda: now[0])
    reservation = await budget.reserve(1, False, 100)
    now[0] += timedelta(minutes=2)  # 调用跨过北京时间零点
    await budget.settle(reservation, 80)
    assert await budget.used(1) == 0  # 新的一天从 0 开始，跨零点的调用记在它开始的那一天
    now[0] -= timedelta(minutes=2)
    assert await budget.used(1) == 80


def test_breaker_opens_for_cooldown():
    clock = Clock()
    breaker = CircuitBreaker(60, clock=clock)
    breaker.trip()
    assert breaker.is_open and breaker.retry_after_s() == 61
    clock.now = 60
    assert not breaker.is_open


class Script:
    name = "m"

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    async def stream(self, messages, tools, max_tokens):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if outcome == "fail":
            raise ModelError("x")
        if outcome == "bad_request":
            raise ModelError("x status=400", transient=False)
        if outcome == "partial":
            yield TextDelta("半")
            raise ModelError("x")
        yield ModelResponse(text="ok")


async def drain(model):
    return [e async for e in model.stream([], None, 10)]


@pytest.mark.anyio
async def test_retries_once_then_trips():
    inner, breaker = Script("fail", "fail"), CircuitBreaker(60)
    with pytest.raises(ModelError):
        await drain(ResilientModel(inner, breaker))
    assert inner.calls == 2 and breaker.is_open
    with pytest.raises(ModelUnavailable):
        await drain(ResilientModel(inner, breaker))
    assert inner.calls == 2


@pytest.mark.anyio
async def test_no_retry_and_no_breaker_after_text_was_streamed():
    inner, breaker = Script("partial", "ok"), CircuitBreaker(60)
    with pytest.raises(ModelError):
        await drain(ResilientModel(inner, breaker))
    assert inner.calls == 1 and not breaker.is_open


@pytest.mark.anyio
async def test_request_errors_are_not_retried_and_do_not_trip():
    inner, breaker = Script("bad_request", "ok"), CircuitBreaker(60)
    with pytest.raises(ModelError):
        await drain(ResilientModel(inner, breaker))
    assert inner.calls == 1 and not breaker.is_open


@pytest.mark.anyio
async def test_success_after_retry_keeps_breaker_closed():
    inner, breaker = Script("fail", "ok"), CircuitBreaker(60)
    assert (await drain(ResilientModel(inner, breaker)))[-1].text == "ok"
    assert not breaker.is_open
