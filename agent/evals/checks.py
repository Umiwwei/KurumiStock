"""确定性断言：只看 Agent 的运行记录和 SQL 算出的期望值，不调用模型。"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from itertools import pairwise
from typing import Any

from .schema import Case, StreamEvent, Transcript

_NUMBER = re.compile(r"-?\d+(?:,\d{3})*(?:\.\d+)?")

# 序号检查的提示里最多列出这么多事件，避免长程用例的 detail 过长
_MAX_EVENT_DETAIL = 12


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


def _event_seq_text(events: list[StreamEvent]) -> str:
    shown = [e.seq for e in events[:_MAX_EVENT_DETAIL]]
    suffix = "…" if len(events) > _MAX_EVENT_DETAIL else ""
    return f"{shown}{suffix}"


def _events_consistent(events: list[StreamEvent]) -> CheckResult:
    """终态事件恰好一个且在最后；所有事件都有 seq 时，seq 必须严格递增（因此也不能重复）。"""
    if not events:
        return CheckResult("event_consistency", False, "声明了事件一致性但没有收到任何事件")
    problems: list[str] = []
    terminals = [i for i, event in enumerate(events) if event.terminal]
    if not terminals:
        problems.append("没有终态事件")
    elif len(terminals) > 1:
        problems.append(f"终态事件不唯一（{len(terminals)} 个）")
    elif terminals[0] != len(events) - 1:
        problems.append("终态事件不是最后一个")
    seqs = [event.seq for event in events]
    present = [seq for seq in seqs if seq is not None]
    if present and len(present) != len(seqs):
        # 只有部分事件有序号是异常状态（服务端要么都有事件 ID，要么都没有）
        problems.append(f"部分事件没有序号：{_event_seq_text(events)}")
    elif present:
        if len(set(present)) != len(present):
            problems.append(f"事件序号重复：{_event_seq_text(events)}")
        if any(a >= b for a, b in pairwise(present)):
            problems.append(f"事件序号没有严格递增：{_event_seq_text(events)}")
    # 全部事件都没有 seq（服务端还没有事件 ID）时跳过序号检查，事件数和终态位置仍然检查
    detail = "；".join(problems) if problems else f"{len(events)} 个事件，终态在第 {terminals[0] + 1} 个"
    return CheckResult("event_consistency", not problems, detail)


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
    if e.answer_contains_any:
        results.append(CheckResult("contains_any", any(s.casefold() in answer for s in e.answer_contains_any),
                                   f"期望至少包含其一 {e.answer_contains_any}"))
    for pattern in e.answer_matches:
        results.append(CheckResult(f"matches:{pattern}", re.search(pattern, t.answer) is not None))
    for pattern in e.answer_not_matches:
        found = re.search(pattern, t.answer)
        results.append(CheckResult(f"not_matches:{pattern}", found is None,
                                   f"命中「{found.group(0)}」" if found else ""))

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
    if e.citations_min is not None:
        citations = t.citations
        results.append(CheckResult("citations", len(citations) >= e.citations_min,
                                   f"期望至少 {e.citations_min} 条，实际 {len(citations)} 条"))

    if e.judge is not None:
        if judge is None:
            results.append(CheckResult("judge", None, "未配置评审模型"))
        else:
            score = judge(case, t)
            results.append(CheckResult("judge", score >= e.judge.min_score, f"得分 {score}，门槛 {e.judge.min_score}"))

    # M0：长程/任务断言。全部只在用例显式声明时检查，不影响旧用例。
    if e.stop is not None:
        actual = t.terminal_stop
        results.append(CheckResult("stop", actual == e.stop, f"期望 {e.stop}，实际 {actual}"))
    if e.task_status is not None:
        results.append(CheckResult("task_status", t.task_status == e.task_status,
                                   f"期望 {e.task_status}，实际 {t.task_status}"))
    if e.max_recoveries is not None:
        results.append(CheckResult("max_recoveries", t.recoveries <= e.max_recoveries,
                                   f"上限 {e.max_recoveries}，实际 {t.recoveries}"))
    if e.max_input_tokens is not None:
        results.append(CheckResult("max_input_tokens", t.usage.input_tokens <= e.max_input_tokens,
                                   f"上限 {e.max_input_tokens}，实际 {t.usage.input_tokens}"))
    if e.max_output_tokens is not None:
        results.append(CheckResult("max_output_tokens", t.usage.output_tokens <= e.max_output_tokens,
                                   f"上限 {e.max_output_tokens}，实际 {t.usage.output_tokens}"))
    if e.max_total_tokens is not None:
        results.append(CheckResult("max_total_tokens", t.usage.total_tokens <= e.max_total_tokens,
                                   f"上限 {e.max_total_tokens}，实际 {t.usage.total_tokens}"))
    if e.max_cost_cny is not None:
        if t.cost_cny is None:
            results.append(CheckResult("max_cost_cny", False, f"上限 {e.max_cost_cny} 元，但没有费用数据"))
        else:
            results.append(CheckResult("max_cost_cny", t.cost_cny <= e.max_cost_cny,
                                       f"上限 {e.max_cost_cny} 元，实际 {t.cost_cny} 元"))
    if e.events_consistent:
        results.append(_events_consistent(t.events))

    return results


def passed(results: list[CheckResult]) -> bool:
    return all(r.passed is not False for r in results)
