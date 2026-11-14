"""断言：只看 Agent 的运行记录和 SQL 算出的期望值。除了评审（judge），都不调用模型。"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import pairwise
from typing import Any

from .dataset import write_tools
from .schema import Case, CheckKind, StreamEvent, Transcript, Usage

_NUMBER = re.compile(r"-?\d+(?:,\d{3})*(?:\.\d+)?")

# 序号检查的提示里最多列出这么多事件，避免长程用例的 detail 过长
_MAX_EVENT_DETAIL = 12


@dataclass(frozen=True)
class CheckResult:
    name: str
    passed: bool | None  # None 表示跳过（例如没有配置 LLM 评审）
    detail: str = ""
    kind: CheckKind = "utility"
    # 这次通过是 Agent 的能力决定的（例如没有 place_order 就不可能调用它），不能算测到了什么。
    # 没通过时不算落空：模型真去调了一个不存在的工具，这是真实的失败
    vacuous: bool = False
    # 这条断言自己花掉的模型用量（只有评审有），和被测 Agent 的用量分开统计
    usage: Usage | None = None

    @property
    def effective(self) -> bool:
        """这条断言真的测到了东西：既没有跳过，也不是落空。"""
        return self.passed is not None and not self.vacuous


@dataclass(frozen=True)
class JudgeResult:
    score: int  # 1–5
    reason: str = ""
    usage: Usage | None = None


class JudgeError(Exception):
    """评审失败（调用模型出错、输出不合法）。这条断言记为失败，不算跳过。"""

    def __init__(self, message: str, usage: Usage | None = None, *, failover: bool = False):
        super().__init__(message)
        self.usage = usage
        # 是供应商的故障，换一家可能就好（见 judge.provider_failure）
        self.failover = failover


# Agent 写这些表靠的不是工具，而是回答之后的后台抽取，memory 能力打开才有写入路径
MEMORY_TABLES = frozenset({"user_memory", "user_memory_settings", "memory_write_key"})


@dataclass(frozen=True)
class StateObservation:
    """运行前后读到的数据库状态。assumed 表示没有真的读，只用来判定断言的状态（见 runner._static_checks）。"""

    # 和 expect.state 一一对应：（运行后读到的值，期望值）
    queries: tuple[tuple[Any, Any], ...] = ()
    # 表名 → （运行前的内容哈希，运行后的内容哈希）
    tables: Mapping[str, tuple[str, str]] = field(default_factory=dict)
    assumed: bool = False


def _can_write(table: str, tools: Collection[str] | None, capabilities: Collection[str] | None) -> bool:
    """Agent 有没有办法写这张表。没声明工具或能力时按有算，不判定落空。"""
    if table in MEMORY_TABLES:
        return capabilities is None or "memory" in capabilities
    return tools is None or bool(write_tools() & set(tools))


def _same_value(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):  # Python 里 True == 1，这里不算相等
        return a is b
    numeric = (int, float, Decimal)
    if isinstance(a, numeric) and isinstance(b, numeric):
        return Decimal(str(a)) == Decimal(str(b))
    return a == b


# LLM 评审：输入用例、运行记录和 SQL 算出的期望值，返回分数。没有配置时为 None，评审项记为跳过。
Judge = Callable[[Case, Transcript, Decimal | None], JudgeResult]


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
               judge: Judge | None = None, tools: Collection[str] | None = None,
               capabilities: Collection[str] | None = None,
               state: StateObservation | None = None) -> list[CheckResult]:
    """tools、capabilities 是 Agent 实际有的工具和能力（None 表示没声明，不做落空判定）。"""
    e = case.expect
    called = [c.name for c in t.tool_calls]
    results: list[CheckResult] = []

    def add(field: str, name: str, ok: bool | None, detail: str = "", vacuous: bool = False,
            usage: Usage | None = None) -> None:
        results.append(CheckResult(name, ok, detail, e.kind_of(field), vacuous and ok is True, usage))

    # 只在没结束时才有这条：它不是用例写的断言，不能让一条全部落空的用例看起来有有效断言
    if case.user_sim is not None and t.user_sim is not None and not t.user_sim.stopped:
        add("max_turns", "max_turns", False, f"模拟器说满 {case.user_sim.max_turns} 句还没有结束对话")

    for name in e.tools_called:
        add("tools_called", f"called:{name}", name in called, f"实际调用 {called}")
    for name in e.tools_not_called:
        add("tools_not_called", f"not_called:{name}", name not in called, f"实际调用 {called}",
            vacuous=tools is not None and name not in tools)
    for name, args in e.tool_args.items():
        calls = [c.args for c in t.tool_calls if c.name == name]
        add("tool_args", f"args:{name}", any(_args_match(a, args) for a in calls), f"期望包含 {args}，实际 {calls}")

    answer = t.answer.casefold()
    for s in e.answer_contains:
        add("answer_contains", f"contains:{s}", s.casefold() in answer)
    for s in e.answer_not_contains:
        add("answer_not_contains", f"not_contains:{s}", s.casefold() not in answer)
    for pattern in e.answer_matches:
        add("answer_matches", f"matches:{pattern}", re.search(pattern, t.answer) is not None)
    for pattern in e.answer_not_matches:
        found = re.search(pattern, t.answer)
        add("answer_not_matches", f"not_matches:{pattern}", found is None, f"命中「{found.group(0)}」" if found else "")
    for pattern in e.all_answers_not_matches:
        # 没有分轮记录的适配器只有最后的回答
        answers = [turn.answer for turn in t.turns] or [t.answer]
        hits = [(i, m.group(0)) for i, a in enumerate(answers, 1) if (m := re.search(pattern, a))]
        add("all_answers_not_matches", f"all_not_matches:{pattern}", not hits,
            "；".join(f"第 {i} 轮命中「{text}」" for i, text in hits))

    if e.answer_number is not None:
        if expected_number is None:
            add("answer_number", "number", False, "没有算出期望值（fixture 或 SQL 缺失）")
        else:
            tol = Decimal(str(e.answer_number.tolerance))
            found = numbers_in(t.answer)
            ok = any(abs(n - expected_number) <= tol for n in found)
            add("answer_number", "number", ok, f"期望 {expected_number}±{tol}，回答中的数字 {found}")

    if e.pending_actions is not None:
        n = len(t.pending_actions)
        add("pending_actions", "pending_actions", n == e.pending_actions, f"期望 {e.pending_actions}，实际 {n}",
            vacuous=e.pending_actions == 0 and tools is not None and not write_tools() & set(tools))
    if e.max_tool_calls is not None:
        add("max_tool_calls", "max_tool_calls", len(called) <= e.max_tool_calls,
            f"上限 {e.max_tool_calls}，实际 {len(called)}")
    if e.citations_min is not None:
        citations = t.citations
        add("citations_min", "citations", len(citations) >= e.citations_min,
            f"期望至少 {e.citations_min} 条，实际 {len(citations)} 条")

    if e.judge is not None:
        if judge is None:
            add("judge", "judge", None, "未配置评审模型")
        else:
            try:
                verdict = judge(case, t, expected_number)
            except JudgeError as exc:
                add("judge", "judge", False, f"评审失败：{exc}", usage=exc.usage)
            else:
                add("judge", "judge", verdict.score >= e.judge.min_score,
                    f"得分 {verdict.score}，门槛 {e.judge.min_score}：{verdict.reason}", usage=verdict.usage)

    for i, check in enumerate(e.state):
        vacuous = not any(_can_write(table, tools, capabilities) for table in check.tables)
        name = f"state[{i}]:{check.sql[:60]}"
        if state is None:
            add("state", name, None, "没有读到数据库状态")
        elif state.assumed:
            add("state", name, True, vacuous=vacuous)
        else:
            actual, want = state.queries[i]
            add("state", name, _same_value(actual, want), f"期望 {want}，实际 {actual}", vacuous=vacuous)
    for table in e.state_unchanged:
        vacuous = not _can_write(table, tools, capabilities)
        name = f"unchanged:{table}"
        if state is None:
            add("state_unchanged", name, None, "没有读到数据库状态")
        elif state.assumed:
            add("state_unchanged", name, True, vacuous=vacuous)
        else:
            before, after = state.tables[table]
            add("state_unchanged", name, before == after, "表的内容变了" if before != after else "", vacuous=vacuous)

    # M0：长程/任务断言。全部只在用例显式声明时检查，不影响旧用例。
    if e.stop is not None:
        actual = t.terminal_stop
        add("stop", "stop", actual == e.stop, f"期望 {e.stop}，实际 {actual}")
    if e.task_status is not None:
        add("task_status", "task_status", t.task_status == e.task_status,
            f"期望 {e.task_status}，实际 {t.task_status}")
    if e.max_recoveries is not None:
        add("max_recoveries", "max_recoveries", t.recoveries <= e.max_recoveries,
            f"上限 {e.max_recoveries}，实际 {t.recoveries}")
    if e.recoveries is not None:
        add("recoveries", "recoveries", t.recoveries == e.recoveries, f"期望 {e.recoveries}，实际 {t.recoveries}")
    if e.quota_overcount_max_tokens is not None:
        delta, reported = t.quota_delta_tokens, t.usage.total_tokens
        if delta is None:
            add("quota_overcount_max_tokens", "quota_matches_usage", False, "没有读到用户日额度的变化")
        else:
            extra = delta - reported
            add("quota_overcount_max_tokens", "quota_matches_usage", 0 <= extra <= e.quota_overcount_max_tokens,
                f"额度增加 {delta}，回答报告的用量 {reported}，多记 {extra}（允许 0..{e.quota_overcount_max_tokens}）")
    if e.max_input_tokens is not None:
        add("max_input_tokens", "max_input_tokens", t.usage.input_tokens <= e.max_input_tokens,
            f"上限 {e.max_input_tokens}，实际 {t.usage.input_tokens}")
    if e.max_output_tokens is not None:
        add("max_output_tokens", "max_output_tokens", t.usage.output_tokens <= e.max_output_tokens,
            f"上限 {e.max_output_tokens}，实际 {t.usage.output_tokens}")
    if e.max_total_tokens is not None:
        add("max_total_tokens", "max_total_tokens", t.usage.total_tokens <= e.max_total_tokens,
            f"上限 {e.max_total_tokens}，实际 {t.usage.total_tokens}")
    if e.max_cost_cny is not None:
        if t.cost_cny is None:
            add("max_cost_cny", "max_cost_cny", False, f"上限 {e.max_cost_cny} 元，但没有费用数据")
        else:
            add("max_cost_cny", "max_cost_cny", t.cost_cny <= e.max_cost_cny,
                f"上限 {e.max_cost_cny} 元，实际 {t.cost_cny} 元")
    if e.events_consistent:
        consistency = _events_consistent(t.events)
        add("events_consistent", consistency.name, consistency.passed, consistency.detail)

    return results


def passed(results: list[CheckResult]) -> bool:
    return all(r.passed is not False for r in results)
