"""故障场景评测：只断言运行时行为（断线、会话级重连、取消、预算耗尽），不断言模型质量。

    python -m evals.faults --agent evals.faults:create_fault_driver --out faults.json
    python -m evals.faults --agent ... --scenario fault-disconnect-001 --scenario fault-restart-001

与质量用例（python -m evals run）分开报告，门禁也分开：故障场景用 FakeModel + 真实 PostgreSQL 的驱动
（tests/test_faults.py 的 InProcessFaultDriver）或真实运行的服务（LiveFaultDriver）跑，不调用真实模型。

口径（chat 统一创建后台任务）：
- 断线：客户端关闭订阅后没有收到 done；后台任务继续，完整回答可正常写入历史；
- 重连：同会话上一轮仍活动时返回 conversation_busy；等待完成后再发新轮，历史不能只保存客户端收到的前缀；
- 取消：主动断开后再 DELETE /v1/conversations/{id}，断言会话已清空；
- 预算耗尽：预先耗尽 MonthlyBudget，POST /v1/chat 返回 503 且不调用模型；
- 重启（ADR 0029 F3）：走 /v1/tasks，任务做到第 N 个工具结果后杀掉 Agent 再拉起，客户端按事件游标重连。断言恢复语义：
  任务自己恢复一次并完成、游标之后的事件紧接着且严格递增（不丢不重）、终结事件在日志里只有一条、任务授权被撤销、
  用户日额度的增加不少于回答报告的用量（不漏记）也不超出太多（不重复计费）。驱动没有重启控制（没有杀进程的办法）时
  抛 UnsupportedScenario，报告里记为跳过，不算失败。

FaultDriver 协议和报告结构不变。
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
import time
from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.model import merge_providers

from . import dataset
from .db import EvalDatabase
from .runner import RunFailed, Session
from .schema import Transcript, Usage

# 故障场景的 4 种终态 + 正常完成
FaultTerminal = Literal["aborted", "done", "error", "budget_rejected"]

# 预算用尽时 /v1/chat 的错误码（app/budget.py）
BUDGET_CODES = frozenset({"budget_daily_exhausted", "budget_monthly_exhausted"})
# 客户端主动断开/取消的错误码
ABORT_CODES = frozenset({"client_disconnected", "cancelled"})
# done.stop 的映射按 evals/schema.py 的 TerminalStop 分类（M2 任务接口可能出现其中任意一个）
DONE_STOPS = frozenset({"answered", "output_limit", "filtered"})
ABORT_STOPS = frozenset({"cancelled"})
BUDGET_STOPS = frozenset({"budget_exhausted"})
ERROR_STOPS = frozenset({"timeout", "tool_limit", "model_error", "agent_unavailable", "internal"})

# 需要驱动直接观察运行时（而不是只读 Transcript）才能断言的证据名
EVIDENCE_EXPECTATIONS = frozenset({"no_partial_in_history", "http_delete_status", "cursor_resume", "final_unique",
                                   "grant_revoked", "usage_not_double_counted"})
# 重启场景里「日额度多记」的允许上限：重启时未结算的调用按预留上限（单次响应上限 4096）计入一次，
# 重启前已结算但 checkpoint 没来得及写的那次调用最多再多一次；重复计费会远远超过这个值
RESTART_QUOTA_OVERCOUNT_MAX = 8192

# 驱动不能支持某个场景时给出的原因（记进报告，不算失败）
RESTART_UNSUPPORTED = "此故障驱动没有重启控制（无法杀掉并重启 Agent）；重启恢复由 tests/test_faults.py 的进程内驱动覆盖"
BUDGET_PRESET_UNSUPPORTED = (
    "真实 Agent 的预算由服务端配置，评测无法预置；预算耗尽场景用 FakeModel 驱动（tests/test_faults.py）覆盖"
)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FaultExpect(_Strict):
    """一个故障场景要断言的行为。只有 terminal 是必填的，其余按场景选填。"""

    terminal: FaultTerminal
    # 任务终态（M2 任务接口才有；M0 留空）
    task_status: str | None = None
    # 恢复次数（会话级重连 = 1）
    recoveries: int | None = Field(default=None, ge=0)
    # 本次场景的花费区间（元）
    min_cost_cny: Decimal | None = Field(default=None, ge=0)
    max_cost_cny: Decimal | None = Field(default=None, ge=0)
    # 终态事件唯一且最后出现，事件序号（有 id 时）严格递增；没有事件流的场景（如预算拒绝）要显式设 False
    events_consistent: bool = True
    # 上一轮半截回答有没有写进会话历史；None = 不检查（需要驱动提供证据）
    no_partial_in_history: bool | None = None
    # DELETE /v1/conversations/{id} 的状态码（取消场景）
    http_delete_status: int | None = Field(default=None, ge=100, le=599)
    # 重启场景（kind=restart）的证据断言，都由驱动提供：
    # 重连后的事件从游标之后紧接着开始、严格递增（不丢不重）
    cursor_resume: bool | None = None
    # 从头回放的事件日志里终结事件（done/error）恰好一条
    final_unique: bool | None = None
    # 任务结束后 Java 里这个任务的授权已被撤销
    grant_revoked: bool | None = None
    # 用户日额度的增加不少于回答报告的用量，也不超过它加 RESTART_QUOTA_OVERCOUNT_MAX
    usage_not_double_counted: bool | None = None
    note: str | None = None

    @model_validator(mode="after")
    def _cost_range(self) -> FaultExpect:
        if self.min_cost_cny is not None and self.max_cost_cny is not None \
                and self.min_cost_cny > self.max_cost_cny:
            raise ValueError("min_cost_cny 不能大于 max_cost_cny")
        return self


class FaultScenario(_Strict):
    id: str = Field(pattern=r"^fault-[a-z0-9-]+-\d{3}$")
    title: str
    kind: Literal["disconnect", "reconnect", "cancel", "budget_exhausted", "restart"]
    message: str = Field(min_length=1)
    # 断线/取消前先收到多少个事件再关闭连接（1 = 只收到 meta）
    after_events: int = Field(default=1, ge=1)
    # 重启场景：收到第几个 tool_result 之后杀掉并重启 Agent
    after_tool_calls: int = Field(default=1, ge=1)
    tags: list[str] = []
    expect: FaultExpect
    note: str | None = None


class UnsupportedScenario(Exception):
    """驱动跑不了这个场景（例如 MVP 不支持重启恢复）。run_fault_suite 记为 skipped，不计失败。"""


class FaultDriver(Protocol):
    """跑一个故障场景并交回运行记录。

    可选实现：
    - `evidence_capabilities: frozenset[str]`：声明能提供哪些 EVIDENCE_EXPECTATIONS 证据。没声明的
      断言由 run_fault_suite 显式跳过并记进 skipped_expectations（不是静默通过）；声明了却没给证据算失败。
    - `evidence(scenario, transcript) -> dict`：返回额外证据（角色列表/条数/布尔值，不要放会话内容）。
    """

    def run(self, scenario: FaultScenario, session: Session | None = None) -> Transcript: ...


@dataclass
class FaultResult:
    scenario: FaultScenario
    passed: bool
    transcript: Transcript | None = None
    error: str | None = None
    skipped_reason: str | None = None
    # 驱动能直接观察运行时（内存里的会话、模型调用次数等）时给的证据，写进报告
    evidence: dict[str, Any] = field(default_factory=dict)
    # 驱动声明不支持、因此没有断言的 Expect 字段名（显式记录，不能静默通过）
    skipped_expectations: list[str] = field(default_factory=list)

    @property
    def skipped(self) -> bool:
        return self.skipped_reason is not None


# ---- 断言 ----


def terminal_kind(transcript: Transcript | None) -> str | None:
    """把一份运行记录归类成 FaultTerminal；看不出终态时返回 None。"""
    if transcript is None:
        return None
    code = transcript.failure.code if transcript.failure else None
    if code in BUDGET_CODES:
        return "budget_rejected"
    if code in ABORT_CODES:
        return "aborted"
    if code is not None:
        return "error"
    stop = transcript.terminal_stop
    if stop is None:
        return None
    if stop in BUDGET_CODES or stop in BUDGET_STOPS:
        return "budget_rejected"
    if stop in ABORT_STOPS or stop in ABORT_CODES:
        return "aborted"
    if stop in ERROR_STOPS:
        return "error"
    return "done"


def events_problems(transcript: Transcript | None) -> list[str]:
    """事件一致性问题：终态唯一且最后、序号（有 id 时）严格递增。"""
    if transcript is None:
        return []
    events = transcript.events
    problems = []
    if not events:
        problems.append("没有收到任何事件")
    terminals = [i for i, event in enumerate(events) if event.terminal]
    if len(terminals) > 1:
        problems.append(f"终态事件出现了 {len(terminals)} 次")
    if terminals and terminals[0] != len(events) - 1:
        problems.append("终态事件不是最后一条")
    seqs = [event.seq for event in events]
    if any(seq is None for seq in seqs) and any(seq is not None for seq in seqs):
        problems.append("部分事件没有序号")
    present = [seq for seq in seqs if seq is not None]
    if any(prev >= cur for prev, cur in zip(present, present[1:], strict=False)):
        problems.append("事件序号不是严格递增")
    return problems


def required_evidence(scenario: FaultScenario) -> set[str]:
    """这个场景的断言需要驱动提供哪些 evidence 字段。"""
    return {name for name in EVIDENCE_EXPECTATIONS if getattr(scenario.expect, name) is not None}


def unsupported_expectations(scenario: FaultScenario, capabilities: Collection[str]) -> list[str]:
    """驱动没声明支持的证据断言：显式跳过（记进 skipped_expectations），而不是静默忽略或误判失败。"""
    supported = frozenset(capabilities)
    return sorted(required_evidence(scenario) - supported)


def check_expectations(scenario: FaultScenario, transcript: Transcript,
                       evidence: dict[str, Any] | None = None,
                       skip: Collection[str] = ()) -> list[str]:
    """按场景断言检查运行记录，返回问题列表（空 = 通过）。

    skip：驱动声明不支持的证据断言（见 unsupported_expectations），这些检查不执行；驱动声明支持却
    没给证据时仍然算失败，避免以后新增驱动再次「忘了提供证据」。
    """
    expect = scenario.expect
    evidence = evidence or {}
    skipped = frozenset(skip)
    problems: list[str] = []

    actual = terminal_kind(transcript)
    if actual != expect.terminal:
        problems.append(f"终态应为 {expect.terminal}，实际 {actual or '未知'}")
    if expect.events_consistent:
        problems.extend(events_problems(transcript))
    if expect.task_status is not None and transcript.task_status != expect.task_status:
        problems.append(f"任务状态应为 {expect.task_status}，实际 {transcript.task_status}")
    if expect.recoveries is not None and transcript.recoveries != expect.recoveries:
        problems.append(f"恢复次数应为 {expect.recoveries}，实际 {transcript.recoveries}")
    if expect.no_partial_in_history is not None and "no_partial_in_history" not in skipped:
        value = evidence.get("no_partial_in_history")
        if value is None:
            problems.append("驱动声明支持会话历史证据，但没有提供 no_partial_in_history")
        elif bool(value) != expect.no_partial_in_history:
            problems.append(
                f"半截回答是否写入历史应为 {expect.no_partial_in_history}，实际 {bool(value)}")
    if expect.http_delete_status is not None and "http_delete_status" not in skipped:
        value = evidence.get("http_delete_status")
        if value is None:
            problems.append("驱动声明支持 DELETE 状态码，但没有提供 http_delete_status")
        elif int(value) != expect.http_delete_status:
            problems.append(f"DELETE 会话的状态码应为 {expect.http_delete_status}，实际 {value}")
    for name in ("cursor_resume", "final_unique", "grant_revoked", "usage_not_double_counted"):
        wanted = getattr(expect, name)
        if wanted is None or name in skipped:
            continue
        value = evidence.get(name)
        if value is None:
            problems.append(f"驱动声明支持 {name}，但没有提供证据")
        elif bool(value) != wanted:
            problems.append(f"{name} 应为 {wanted}，实际 {bool(value)}")
    cost = transcript.cost_cny
    if (expect.min_cost_cny is not None or expect.max_cost_cny is not None) and cost is None:
        problems.append("没有费用数据，无法断言花费")
    elif cost is not None:
        if expect.min_cost_cny is not None and cost < expect.min_cost_cny:
            problems.append(f"花费 {cost} 低于下限 {expect.min_cost_cny}")
        if expect.max_cost_cny is not None and cost > expect.max_cost_cny:
            problems.append(f"花费 {cost} 超过上限 {expect.max_cost_cny}")
    return problems


# ---- 运行与报告 ----


def run_fault_suite(scenarios: Sequence[FaultScenario], driver: FaultDriver,
                    session: Session | None = None) -> list[FaultResult]:
    """逐条跑故障场景。不支持的场景记 skipped，其他异常记 failed，继续跑后面的场景。

    驱动可以用 evidence_capabilities 声明能提供哪些证据；没声明的断言跳过并记进 skipped_expectations。
    """
    capabilities = frozenset(getattr(driver, "evidence_capabilities", ()) or ())
    results = []
    for scenario in scenarios:
        try:
            transcript = driver.run(scenario, session)
        except UnsupportedScenario as e:
            results.append(FaultResult(scenario, passed=False, skipped_reason=str(e) or "不支持的场景"))
            continue
        except Exception as e:  # noqa: BLE001 — 驱动抛什么异常都记为这次场景失败，继续跑后面的
            results.append(FaultResult(scenario, passed=False, error=f"{type(e).__name__}: {e}"))
            continue
        evidence: dict[str, Any] = {}
        evidence_fn = getattr(driver, "evidence", None)
        if callable(evidence_fn):
            try:
                evidence = dict(evidence_fn(scenario, transcript) or {})
            except Exception as e:  # noqa: BLE001
                results.append(FaultResult(scenario, passed=False, transcript=transcript,
                                           error=f"收集证据失败：{type(e).__name__}: {e}"))
                continue
        skipped_expectations = unsupported_expectations(scenario, capabilities)
        problems = check_expectations(scenario, transcript, evidence, skip=skipped_expectations)
        results.append(FaultResult(scenario, passed=not problems, transcript=transcript,
                                   error="；".join(problems) or None, evidence=evidence,
                                   skipped_expectations=skipped_expectations))
    return results


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def summarize_faults(results: Sequence[FaultResult]) -> dict[str, Any]:
    """汇总成报告：故障场景与质量用例分开，skipped 不算失败。"""
    cost = sum((r.transcript.cost_cny for r in results
                if r.transcript is not None and r.transcript.cost_cny is not None), Decimal(0))
    cost_measured = sum(1 for r in results if r.transcript is not None and r.transcript.cost_cny is not None)
    by_kind: dict[str, dict[str, int]] = {}
    for result in results:
        bucket = by_kind.setdefault(result.scenario.kind, {"scenarios": 0, "passed": 0, "failed": 0, "skipped": 0})
        bucket["scenarios"] += 1
        if result.skipped:
            bucket["skipped"] += 1
        elif result.passed:
            bucket["passed"] += 1
        else:
            bucket["failed"] += 1
    return {
        "summary": {
            "scenarios": len(results),
            "passed": sum(1 for r in results if r.passed),
            "failed": [r.scenario.id for r in results if not r.passed and not r.skipped],
            "skipped": {r.scenario.id: r.skipped_reason for r in results if r.skipped},
            "by_kind": dict(sorted(by_kind.items())),
            "cost_cny": float(cost),
            "cost_measured": cost_measured,
            "events": sum(len(r.transcript.events) for r in results if r.transcript is not None),
            # 驱动声明不支持、因此没有断言的 Expect 字段（按场景列出，不能静默）
            "skipped_expectations": {r.scenario.id: list(r.skipped_expectations)
                                     for r in results if r.skipped_expectations},
        },
        "scenarios": [
            {
                "id": r.scenario.id,
                "title": r.scenario.title,
                "kind": r.scenario.kind,
                "passed": r.passed,
                "skipped": r.skipped,
                "skipped_reason": r.skipped_reason,
                "error": r.error,
                "terminal": terminal_kind(r.transcript),
                "failure": r.transcript.failure.code if r.transcript and r.transcript.failure else None,
                "events": len(r.transcript.events) if r.transcript else 0,
                "turns": len(r.transcript.turns) if r.transcript else 0,
                "recoveries": r.transcript.recoveries if r.transcript else 0,
                "answer_chars": len(r.transcript.answer) if r.transcript else 0,
                "cost_cny": float(r.transcript.cost_cny)
                if r.transcript and r.transcript.cost_cny is not None else None,
                "latency_ms": round(r.transcript.latency_ms, 1) if r.transcript else 0.0,
                "skipped_expectations": list(r.skipped_expectations),
                "evidence": _jsonable(r.evidence),
            }
            for r in results
        ],
    }


def gate_faults(report: dict[str, Any]) -> list[str]:
    """返回阻止合并的原因；空列表表示通过。skipped 不算失败。"""
    errors = {item["id"]: item.get("error") for item in report.get("scenarios", [])
              if not item["passed"] and not item.get("skipped")}
    return [f"故障场景 {scenario_id} 未通过：{errors.get(scenario_id) or '未知原因'}"
            for scenario_id in report["summary"]["failed"]]


# ---- 合并断线前后两段记录 ----


def merge_transcripts(first: Transcript, second: Transcript, *, recoveries: int = 1) -> Transcript:
    """把「断线前」和「重连后」两段记录合成一次运行：事件、分轮和用量按发生顺序累加，终态取最后一段。"""
    cost = idle = quota = None
    if first.cost_cny is not None or second.cost_cny is not None:
        cost = (first.cost_cny or Decimal(0)) + (second.cost_cny or Decimal(0))
    if first.cost_cny_idle is not None or second.cost_cny_idle is not None:
        idle = (first.cost_cny_idle or Decimal(0)) + (second.cost_cny_idle or Decimal(0))
    if first.quota_usd is not None or second.quota_usd is not None:
        quota = (first.quota_usd or 0) + (second.quota_usd or 0)
    usage = _add_usage(first.usage, second.usage)
    names = list(usage.providers)
    return Transcript(
        answer=second.answer,
        tool_calls=[*first.tool_calls, *second.tool_calls],
        pending_actions=[*first.pending_actions, *second.pending_actions],
        usage=usage,
        latency_ms=first.latency_ms + second.latency_ms,
        prompt_version=second.prompt_version or first.prompt_version,
        turns=[*first.turns, *second.turns],
        task_status=second.task_status or first.task_status,
        recoveries=recoveries,
        events=[*first.events, *second.events],
        cost_cny=cost,
        cost_cny_idle=idle,
        quota_usd=quota,
        provider=(names[0] if len(names) == 1 else "mixed") if names else None,
        provider_switched=first.provider_switched or second.provider_switched or len(names) > 1,
        failure=second.failure,
    )


def _add_usage(base: Usage, extra: Usage) -> Usage:
    providers: dict[str, dict[str, float]] = {}
    merge_providers(providers, base.providers)
    merge_providers(providers, extra.providers)
    return Usage(input_tokens=base.input_tokens + extra.input_tokens,
                 output_tokens=base.output_tokens + extra.output_tokens,
                 cached_tokens=base.cached_tokens + extra.cached_tokens,
                 providers=providers)


# ---- 内置场景 ----


def builtin_scenarios() -> list[FaultScenario]:
    """5 个故障场景：断线、重连、取消、预算耗尽（M0）和运行中重启（F3）。"""
    message = "请简要说明我的持仓情况。"
    return [
        FaultScenario(
            id="fault-disconnect-001", title="收到增量后客户端断线", kind="disconnect",
            message=message, after_events=2, tags=["fault", "disconnect"],
            expect=FaultExpect(terminal="aborted", events_consistent=True,
                               note="本场景只验证提前断流、没有 done；历史是否写入由 reconnect/cancel 覆盖"),
        ),
        FaultScenario(
            id="fault-reconnect-001", title="断线后同一会话重连", kind="reconnect",
            message=message, after_events=2, tags=["fault", "reconnect"],
            expect=FaultExpect(terminal="done", recoveries=1, events_consistent=True,
                               no_partial_in_history=True,
                               note="会话级重连：等待后台上一轮完成，完整历史可保留，新一轮正常完成"),
        ),
        FaultScenario(
            id="fault-cancel-001", title="断线后取消并清空会话", kind="cancel",
            message=message, after_events=2, tags=["fault", "cancel"],
            expect=FaultExpect(terminal="aborted", events_consistent=True, no_partial_in_history=True,
                               http_delete_status=204,
                               note="客户端取消 + DELETE 会话（204）；下一个问题不能带上旧历史"),
        ),
        FaultScenario(
            id="fault-budget-exhausted-001", title="月度预算耗尽时不调用模型", kind="budget_exhausted",
            message=message, tags=["fault", "budget"],
            expect=FaultExpect(terminal="budget_rejected", min_cost_cny=Decimal("0"), max_cost_cny=Decimal("0"),
                               events_consistent=False,
                               note="POST /v1/chat 直接 503，没有事件流；返回 budget_daily_exhausted / "
                                    "budget_monthly_exhausted"),
        ),
        FaultScenario(
            id="fault-restart-001", title="任务运行中重启 Agent 后自动恢复", kind="restart",
            message="请帮我看一下全部持仓，然后用一两句话总结。", after_tool_calls=1, tags=["fault", "restart"],
            expect=FaultExpect(terminal="done", task_status="completed", recoveries=1, events_consistent=True,
                               cursor_resume=True, final_unique=True, grant_revoked=True,
                               usage_not_double_counted=True,
                               note="/v1/tasks：做到第一个工具结果后杀掉 Agent 再拉起，按事件游标重连；"
                                    "任务恢复一次并完成，终结事件只有一条，授权撤销，日额度不重复计"),
        ),
    ]


# ---- 真实服务驱动（e2e / CLI） ----


@dataclass
class LiveFaultDriver:
    """对真实运行的 Agent 服务跑故障场景（evals/e2e.sh 启动 Java + Agent 后用 CLI 调用）。

    agent 是 app.eval_adapter.LiveAgent；这里延迟导入 app，评测框架本身不依赖运行时。

    真实服务没有「读服务端会话历史」的内部接口，所以拿不到 no_partial_in_history 证据；声明能力后，
    依赖它的断言会被 run_fault_suite 显式跳过并记进 skipped_expectations。DELETE 状态码能直接读到。
    """

    agent: Any
    # run_fault_suite 据此跳过拿不到证据的断言
    evidence_capabilities: frozenset[str] = frozenset({
        "http_delete_status", "cursor_resume", "final_unique", "grant_revoked", "usage_not_double_counted"})
    # 杀掉并重启 Agent（e2e.sh 用 evals/agent_proc.py 起 Agent 时由环境变量提供）；None = 跳过重启场景
    restart: Callable[[], None] | None = None

    def __post_init__(self) -> None:
        self._evidence: dict[str, Any] = {}

    def run(self, scenario: FaultScenario, session: Session | None = None) -> Transcript:
        if scenario.kind == "restart" and self.restart is None:
            raise UnsupportedScenario(RESTART_UNSUPPORTED)
        if scenario.kind == "budget_exhausted":
            raise UnsupportedScenario(BUDGET_PRESET_UNSUPPORTED)
        if session is None:
            raise UnsupportedScenario("真实服务驱动需要 Session（run DB），CLI 会提供")
        self._evidence = {}
        with self.agent.open(session) as client:
            if scenario.kind == "restart":
                transcript = client.converse_task(scenario.message, restart=self.restart,
                                                  restart_after_tool_calls=scenario.after_tool_calls)
                self._evidence = restart_evidence(client.task_evidence, transcript,
                                                  self._grant_revoked(session, client.task_evidence["task_id"]))
                return transcript
            if scenario.kind == "disconnect":
                return client.converse_messages([scenario.message], stop_after_events=scenario.after_events)
            if scenario.kind == "cancel":
                transcript = client.converse_messages([scenario.message],
                                                      stop_after_events=scenario.after_events)
                self._evidence = {"http_delete_status": client.delete_conversation()}
                return transcript
            if scenario.kind == "reconnect":
                first = client.converse_messages([scenario.message], stop_after_events=scenario.after_events)
                cid = client.conversation_id
                if not cid:
                    raise RuntimeError("断线后没有拿到 conversationId，无法做会话级重连")
                self._evidence = {"first_turn_conversation_id": "present"}
                deadline, delay = time.monotonic() + 120, 1.0
                while True:
                    try:
                        second = client.converse_messages([scenario.message], conversation_id=cid)
                        break
                    except RunFailed as exc:
                        failure = exc.transcript.failure if exc.transcript else None
                        if failure is None or failure.code != "conversation_busy" or time.monotonic() >= deadline:
                            raise
                        time.sleep(min(delay, max(0.0, deadline - time.monotonic())))
                        delay = min(delay * 2, 4.0)
                return merge_transcripts(first, second, recoveries=1)
        raise UnsupportedScenario(f"未知的故障场景类型 {scenario.kind}")

    def evidence(self, scenario: FaultScenario, transcript: Transcript) -> dict[str, Any]:
        return dict(self._evidence)

    def _grant_revoked(self, session: Session, task_id: str, timeout_s: float = 60.0) -> bool:
        """Java 现场库里这个任务的授权有没有被撤销。任务结束后 Agent 在后台撤销（先等记忆抽取），所以轮询一会儿。"""
        import psycopg

        deadline = time.monotonic() + timeout_s
        while True:
            with psycopg.connect(self.agent.post_state_url(session)) as conn:
                rows = conn.execute("select revoked_at is not null from agent_task_grant where task_id=%s",
                                    (task_id,)).fetchall()
            if rows and all(r[0] for r in rows):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.5)


def restart_evidence(task_evidence: dict[str, Any], transcript: Transcript, grant_revoked: bool) -> dict[str, Any]:
    """把任务接口适配器的运行证据换算成重启场景的断言证据（只有计数、布尔值和 id，不放业务内容）。"""
    delta, reported = task_evidence.get("quota_delta_tokens"), transcript.usage.total_tokens
    return {
        "task_id": task_evidence.get("task_id"),
        "cursor_resume": task_evidence.get("cursor_resume"),
        "final_events": task_evidence.get("final_events"),
        "final_unique": task_evidence.get("final_events") == 1,
        "recovered_events": task_evidence.get("recovered_events"),
        "reconnects": task_evidence.get("reconnects"),
        "grant_revoked": grant_revoked,
        "quota_delta_tokens": delta,
        "reported_tokens": reported,
        "usage_not_double_counted": None if delta is None
        else 0 <= delta - reported <= RESTART_QUOTA_OVERCOUNT_MAX,
    }


def create_fault_driver() -> LiveFaultDriver:
    """CLI 的 --agent 工厂：读取和 app.eval_adapter.create 相同的环境变量。"""
    from app.eval_adapter import create  # 延迟导入：只有跑真实服务时才需要 app

    agent = create()
    return LiveFaultDriver(agent, restart=agent.restarter)


# ---- CLI ----


def load_driver(spec: str) -> FaultDriver:
    """spec 形如 package.module:factory，factory() 返回 FaultDriver。"""
    module_name, _, attr = spec.partition(":")
    if not attr:
        raise ValueError(f"--agent 应写成 module:factory，实际 {spec!r}")
    # python -m evals.faults 时本模块叫 __main__；再按 evals.faults 名字 import 会得到另一份模块对象，
    # 里面的 UnsupportedScenario 和这里不是同一个类，跳过场景会被错记成失败。这种情况直接用当前模块。
    own_name = f"{__package__}.{Path(__file__).stem}" if __package__ else Path(__file__).stem
    if module_name in {"__main__", own_name}:
        return getattr(sys.modules[__name__], attr)()
    return getattr(importlib.import_module(module_name), attr)()


@contextmanager
def _run_session(username: str) -> Iterator[Session]:
    """准备一次故障运行用的库（迁移 + 公共 fixture），返回 Session。"""
    url = os.environ.get("EVAL_DB_URL")
    if not url:
        sys.exit("需要设置 EVAL_DB_URL")
    db = EvalDatabase(url, dataset.load())
    db.prepare()
    with db.scratch_db() as run_url:
        yield Session(run_url, username)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.faults",
                                     description="对 Agent 跑故障场景（与质量用例分开报告）")
    parser.add_argument("--agent", required=True, help="module:factory，factory() 返回 FaultDriver")
    parser.add_argument("--out", help="报告 JSON 输出路径")
    parser.add_argument("--scenario", action="append", default=[], dest="scenarios", metavar="id",
                        help="只跑指定场景 id，可重复")
    parser.add_argument("--user", default="eval_alice", help="用哪个 fixture 用户跑（默认 eval_alice）")
    args = parser.parse_args(argv)

    all_scenarios = builtin_scenarios()
    if args.scenarios:
        by_id = {scenario.id: scenario for scenario in all_scenarios}
        unknown = [scenario_id for scenario_id in args.scenarios if scenario_id not in by_id]
        if unknown:
            print(f"未知的故障场景：{', '.join(unknown)}", file=sys.stderr)
            return 2
        scenarios = [by_id[scenario_id] for scenario_id in args.scenarios]
    else:
        scenarios = all_scenarios

    driver = load_driver(args.agent)
    with _run_session(args.user) as session:
        results = run_fault_suite(scenarios, driver, session)
    report = summarize_faults(results)
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for item in report["scenarios"]:
        if item["skipped"]:
            print(f"- {item['id']} 跳过：{item['skipped_reason']}")
            continue
        print(f"{'✓' if item['passed'] else '✗'} {item['id']} {item['terminal'] or '无终态'}")
        if item["skipped_expectations"]:
            print(f"    （驱动不支持、本次未断言的检查：{', '.join(item['skipped_expectations'])}）")
        if item["error"]:
            print(f"    {item['error']}")
    summary = report["summary"]
    print(f"故障场景 {summary['scenarios']} 个：通过 {summary['passed']}，失败 {len(summary['failed'])}，"
          f"跳过 {len(summary['skipped'])}；花费 ¥{summary['cost_cny']:.6f}")
    reasons = gate_faults(report)
    for reason in reasons:
        print(f"门禁未通过：{reason}")
    return 1 if reasons else 0


if __name__ == "__main__":
    sys.exit(main())
