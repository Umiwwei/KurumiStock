from datetime import datetime
from decimal import Decimal

import pytest

from app.budget import (
    BUDGET_DAILY_EXHAUSTED,
    BUDGET_MONTHLY_EXHAUSTED,
    BudgetedModel,
    BudgetExhausted,
    MonthlyBudget,
    Prices,
)
from app.model import ModelResponse, ModelUsage
from app.quota import TZ

PRICES = Prices(input=Decimal(2), cached_input=Decimal("0.5"), output=Decimal(8))


class Clock:
    def __init__(self, *args):
        self.now = datetime(*args, tzinfo=TZ)

    def __call__(self):
        return self.now


def test_cost_counts_cached_input_separately():
    usage = ModelUsage(input_tokens=1_000_000, output_tokens=500_000, cached_tokens=400_000)
    assert PRICES.cost(usage) == Decimal("1.2") + Decimal("0.2") + Decimal(4)


def test_daily_limit_is_monthly_budget_over_days_in_month():
    budget = MonthlyBudget(Decimal(93), PRICES, None, now=Clock(2026, 10, 31, 12))
    assert budget.daily_limit() == Decimal(3)  # 10 月 31 天
    feb = MonthlyBudget(Decimal(28), PRICES, None, now=Clock(2026, 2, 10))
    assert feb.daily_limit() == Decimal(1)


def test_daily_cap_then_reset_next_day():
    clock = Clock(2026, 10, 30, 23, 0)
    budget = MonthlyBudget(Decimal(31), PRICES, None, now=clock)  # 日限额 ¥1
    budget.charge(ModelUsage(input_tokens=500_000))  # ¥1
    rejected = budget.check()
    assert rejected.code == BUDGET_DAILY_EXHAUSTED and rejected.retry_after_s == 3600
    clock.now = datetime(2026, 10, 31, 0, 1, tzinfo=TZ)
    assert budget.check() is None


def test_monthly_cap_until_first_of_next_month():
    clock = Clock(2026, 10, 31, 23, 0)
    budget = MonthlyBudget(Decimal(1), PRICES, None, now=clock)
    budget.charge(ModelUsage(output_tokens=125_000))  # ¥1，月上限
    rejected = budget.check()
    assert rejected.code == BUDGET_MONTHLY_EXHAUSTED and rejected.retry_after_s == 3600
    clock.now = datetime(2026, 11, 1, 0, 0, 1, tzinfo=TZ)
    assert budget.check() is None


def test_spend_survives_restart_and_corrupt_file_fails_closed(tmp_path):
    path = tmp_path / "state/budget.json"
    clock = Clock(2026, 10, 31, 12)
    MonthlyBudget(Decimal(100), PRICES, path, now=clock).charge(ModelUsage(input_tokens=1_000_000))
    again = MonthlyBudget(Decimal(100), PRICES, path, now=clock)
    assert again.snapshot()["monthSpent"] == 2.0
    path.write_text("{broken")
    assert MonthlyBudget(Decimal(100), PRICES, path, now=clock).check().code == BUDGET_MONTHLY_EXHAUSTED


class Counting:
    name = "m"

    def __init__(self):
        self.calls = 0

    async def stream(self, messages, tools, max_tokens):
        self.calls += 1
        yield ModelResponse(text="ok", usage=ModelUsage(input_tokens=500_000))


@pytest.mark.anyio
async def test_budgeted_model_charges_and_then_refuses_without_calling():
    inner = Counting()
    model = BudgetedModel(inner, MonthlyBudget(Decimal(31), PRICES, None, now=Clock(2026, 10, 31, 12)))
    [e async for e in model.stream([], None, 10)]
    with pytest.raises(BudgetExhausted) as e:
        [e async for e in model.stream([], None, 10)]
    assert e.value.code == BUDGET_DAILY_EXHAUSTED and not e.value.transient and inner.calls == 1


@pytest.mark.parametrize("content", [
    '{"month": "2026-10", "day": "2026-10-31", "month_spent": "n/a", "day_spent": "0"}',
    '{"month": "2026-10", "day": "2026-10-31", "month_spent": "NaN", "day_spent": "0"}',
    '{"month": "2026-10", "day": "2026-10-31", "month_spent": "-5", "day_spent": "0"}',
    '[]',
])
def test_bad_values_fail_closed_instead_of_crashing(tmp_path, content):
    path = tmp_path / "budget.json"
    path.write_text(content)
    budget = MonthlyBudget(Decimal(100), PRICES, path, now=Clock(2026, 10, 31, 12))
    assert budget.check().code == BUDGET_MONTHLY_EXHAUSTED


def test_unreadable_file_fails_closed(tmp_path, monkeypatch):
    from pathlib import Path

    path = tmp_path / "budget.json"
    path.write_text("{}")

    def boom(self, *a, **k):
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "read_text", boom)
    budget = MonthlyBudget(Decimal(100), PRICES, path, now=Clock(2026, 10, 31, 12))
    assert budget.check().code == BUDGET_MONTHLY_EXHAUSTED


def test_unwritable_state_dir_fails_at_startup(tmp_path):
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("")
    with pytest.raises(OSError):
        MonthlyBudget(Decimal(100), PRICES, blocker / "budget.json")


def test_save_failure_fails_closed_and_leaves_no_temp_files(tmp_path, monkeypatch):
    import json as json_module

    path = tmp_path / "budget.json"
    budget = MonthlyBudget(Decimal(100), PRICES, path, now=Clock(2026, 10, 31, 12))

    def disk_full(*a, **k):
        raise OSError("No space left on device")

    monkeypatch.setattr(json_module, "dump", disk_full)
    budget.charge(ModelUsage(input_tokens=1000))
    assert budget.check().code == BUDGET_MONTHLY_EXHAUSTED
    # 启动时已经落了一份空账本（启动对账的起点）；写失败不留临时文件
    assert [p.name for p in tmp_path.iterdir()] == ["budget.json"]


# ---- 按 attempt 记账与启动对账（ADR 0029 窗口 15） ----


def _attempt_budget(tmp_path, **kwargs):
    from decimal import Decimal

    from app.budget import MonthlyBudget, Prices

    return MonthlyBudget(Decimal(100), Prices(Decimal(2), Decimal("0.04"), Decimal(8)), tmp_path / "budget.json",
                         **kwargs)


def test_charge_by_attempt_is_idempotent_and_survives_restart(tmp_path):
    from app.model import ModelUsage

    budget = _attempt_budget(tmp_path)
    usage = ModelUsage(1000, 500)
    assert budget.charge(usage, "a1") > 0
    assert budget.charge(usage, "a1") == 0  # 同一个 attempt 只记一次
    spent = budget.snapshot()["monthSpent"]
    again = _attempt_budget(tmp_path)  # 重启：已记账的 attempt 随文件保留
    assert again.charge(usage, "a1") == 0 and again.snapshot()["monthSpent"] == spent
    assert again.saved_at is not None


def test_reconcile_only_charges_attempts_not_yet_in_the_file(tmp_path):
    from app.model import ModelUsage

    budget = _attempt_budget(tmp_path)
    budget.charge(ModelUsage(1000, 500), "a1")
    spent = budget.snapshot()["monthSpent"]
    assert budget.reconcile([("a1", ModelUsage(1000, 500)), ("a2", ModelUsage(1000, 500))]) == 1
    assert budget.snapshot()["monthSpent"] == pytest.approx(spent * 2)
    assert budget.reconcile([("a1", ModelUsage(1000, 500)), ("a2", ModelUsage(1000, 500))]) == 0


def test_settled_ledger_is_bounded(tmp_path):
    from app.budget import SETTLED_KEEP
    from app.model import ModelUsage

    budget = _attempt_budget(tmp_path)
    for index in range(SETTLED_KEEP + 10):
        budget.charge(ModelUsage(1, 1), f"a{index}")
    assert len(budget._settled) == SETTLED_KEEP
