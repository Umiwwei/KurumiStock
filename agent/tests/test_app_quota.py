from datetime import datetime, timedelta

import pytest

from app.model import ModelError, ModelResponse, TextDelta
from app.quota import TZ, CircuitBreaker, DailyTokenBudget, ModelUnavailable, RateLimiter, ResilientModel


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


def test_daily_budget_resets_at_beijing_midnight():
    now = [datetime(2026, 10, 31, 23, 59, tzinfo=TZ)]
    budget = DailyTokenBudget(200_000, 1_000_000, now=lambda: now[0])
    budget.charge(1, 200_000)
    rejected = budget.check(1, admin=False)
    assert rejected.code == "daily_quota_exceeded" and rejected.retry_after_s == 60
    assert budget.check(1, admin=True) is None  # 管理员额度 1M
    now[0] += timedelta(minutes=2)
    assert budget.check(1, admin=False) is None and budget.used(1) == 0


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
