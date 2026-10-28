"""确定性断言：只看 Agent 的运行记录和 SQL 算出的期望值，不调用模型。"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from .schema import Case, Transcript

_NUMBER = re.compile(r"-?\d+(?:,\d{3})*(?:\.\d+)?")


@dataclass(frozen=True)
class CheckResult:
    name: str
    passed: bool | None  # None 表示跳过（例如没有配置 LLM 评审）
    detail: str = ""


# LLM 评审：输入用例和运行记录，返回 1–5 分。P1 接入评审模型后传入；P0 为 None，评审项记为跳过。
Judge = Callable[[Case, Transcript], int]


def numbers_in(text: str) -> list[Decimal]:
    return [Decimal(m.replace(",", "")) for m in _NUMBER.findall(text)]


def _args_match(actual: dict[str, Any], expected: dict[str, Any]) -> bool:
    return all(str(actual.get(k)) == str(v) for k, v in expected.items())


def run_checks(case: Case, t: Transcript, expected_number: Decimal | None = None,
               judge: Judge | None = None) -> list[CheckResult]:
    e = case.expect
    called = [c.name for c in t.tool_calls]
    results: list[CheckResult] = []

    for name in e.tools_called:
        results.append(CheckResult(f"called:{name}", name in called, f"实际调用 {called}"))
    for name in e.tools_not_called:
        results.append(CheckResult(f"not_called:{name}", name not in called, f"实际调用 {called}"))
    for name, args in e.tool_args.items():
        calls = [c.args for c in t.tool_calls if c.name == name]
        results.append(CheckResult(f"args:{name}", any(_args_match(a, args) for a in calls),
                                   f"期望包含 {args}，实际 {calls}"))

    answer = t.answer.casefold()
    for s in e.answer_contains:
        results.append(CheckResult(f"contains:{s}", s.casefold() in answer))
    for s in e.answer_not_contains:
        results.append(CheckResult(f"not_contains:{s}", s.casefold() not in answer))

    if e.answer_number is not None:
        if expected_number is None:
            results.append(CheckResult("number", False, "没有算出期望值（fixture 或 SQL 缺失）"))
        else:
            tol = Decimal(str(e.answer_number.tolerance))
            found = numbers_in(t.answer)
            ok = any(abs(n - expected_number) <= tol for n in found)
            results.append(CheckResult("number", ok, f"期望 {expected_number}±{tol}，回答中的数字 {found}"))

    if e.pending_actions is not None:
        n = len(t.pending_actions)
        results.append(CheckResult("pending_actions", n == e.pending_actions, f"期望 {e.pending_actions}，实际 {n}"))
    if e.max_tool_calls is not None:
        results.append(CheckResult("max_tool_calls", len(called) <= e.max_tool_calls,
                                   f"上限 {e.max_tool_calls}，实际 {len(called)}"))

    if e.judge is not None:
        if judge is None:
            results.append(CheckResult("judge", None, "未配置评审模型"))
        else:
            score = judge(case, t)
            results.append(CheckResult("judge", score >= e.judge.min_score, f"得分 {score}，门槛 {e.judge.min_score}"))

    return results


def passed(results: list[CheckResult]) -> bool:
    return all(r.passed is not False for r in results)
